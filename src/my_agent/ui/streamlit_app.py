import json
import os
from collections.abc import Iterator
from typing import Any

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

st.set_page_config(
    page_title="Text-to-SQL数据分析Agent",
    page_icon="📊",
    layout="wide",
)


# ---------- 后端 API 调用工具函数 ----------


def fetch_health() -> dict[str, Any] | None:
    try:
        resp = httpx.get(f"{API_BASE_URL}/health", timeout=3.0)
        return resp.json() if resp.status_code == 200 else None
    except Exception:
        return None


def fetch_tables() -> list[dict[str, Any]]:
    try:
        resp = httpx.get(f"{API_BASE_URL}/api/tables", timeout=5.0)
        if resp.status_code == 200:
            return resp.json().get("tables", [])
    except Exception:
        pass
    return []


def upload_csv_file(filename: str, content: bytes) -> tuple[bool, str]:
    try:
        resp = httpx.post(
            f"{API_BASE_URL}/api/upload-csv",
            files={"file": (filename, content, "text/csv")},
            timeout=30.0,
        )
        data = resp.json()
        if resp.status_code == 200:
            return True, f"导入成功！表名：`{data['table_name']}`(共{data['row_count']}行)"
        return False, data.get("detail", "上传失败")
    except Exception as e:
        return False, f"请求后端失败: {e}"


def stream_chat(question: str, use_cache: bool) -> Iterator[tuple[str, dict[str, Any]]]:
    """消费后端 SSE 流式接口，逐帧返回（event_name, payload_dict）"""
    with httpx.stream(
        "POST",
        f"{API_BASE_URL}/api/chat/stream",
        json={"question": question, "use_cache": use_cache},
        timeout=120.0,
    ) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"后端返回异常状态码: {resp.status_code}")

        event_name = "message"
        data_lines: list[str] = []
        for raw_line in resp.iter_lines():
            line = raw_line.strip()
            if not line:
                # 空行表示一帧 SSE 事件结束
                if data_lines:
                    payload = json.loads("\n".join(data_lines))
                    yield event_name, payload
                event_name = "message"
                data_lines = []
            elif line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())


# ---------- 自动图表渲染 ----------


def render_auto_chart(df: pd.DataFrame, msg_index: int) -> None:
    """根据结果集字段类型自动推荐并绘制 `Plotly` 图表"""
    if len(df) < 2 or len(df.columns) < 2:
        return

    num_cols = df.select_dtypes(include="number").columns.tolist()
    if not num_cols:
        return

    non_num_cols = [c for c in df.columns if c not in num_cols]
    if not non_num_cols:
        return

    x_default = non_num_cols[0]
    y_default = num_cols[0]
    date_keywords = ("date", "month", "day", "time", "year", "日期", "月", "年")
    default_type = "折线图" if any(k in x_default.lower() for k in date_keywords) else "柱状图"
    chart_options = ["柱状图", "折线图", "饼图", "不显示"]

    with st.expander("📈 数据可视化", expanded=True):
        c1, c2, c3 = st.columns(3)
        chart_type = c1.selectbox(
            "图表类型",
            chart_options,
            index=chart_options.index(default_type),
            key=f"chart_type_{msg_index}",
        )
        if chart_type == "不显示":
            return

        x_col = c2.selectbox("横轴 / 分类", non_num_cols, index=0, key=f"x_col_{msg_index}")
        y_col = c3.selectbox("纵轴 / 数值", num_cols, index=0, key=f"y_col_{msg_index}")

        if chart_type == "柱状图":
            fig = px.bar(df, x=x_col, y=y_col, text_auto=True)
        elif chart_type == "折线图":
            fig = px.line(df, x=x_col, y=y_col, markers=True)
        else:
            fig = px.pie(df, names=x_col, values=y_col)

        fig.update_layout(margin=dict(l=20, r=20, t=30, b=20), height=360)
        st.plotly_chart(fig, use_container_width=True, key=f"plot_{msg_index}")


def render_assistant_payload(
        payload: dict[str, Any], msg_index: int, show_steps: bool
) -> None:
    """渲染单条完整的 Agent 回复（结论 + 元信息 + 轨迹 + SQL + 表格 + 图表）"""
    st.markdown(payload.get("answer", ""))

    # 展示耗时、重试次数、缓存与链路ID
    badges: list[str] = []
    if payload.get("cache_hit"):
        badges.append("⚡ 缓存命中")
    else:
        badges.append(f"⏱ {payload.get('elapsed_seconds', 0)}s")
        badges.append(f"🔁 执行/重试 {payload.get('attempts', 0)} 次")
    if payload.get("trace_id"):
        badges.append(f"Trace: `{payload['trace_id']}`")
    st.caption(" | ".join(badges))

    if show_steps and payload.get("trace_steps"):
        with st.expander("🧠 思考与自愈轨迹", expanded=False):
            for step in payload["trace_steps"]:
                st.write(f"- {step}")

    if payload.get("sql"):
        with st.expander("🧾 查看生成的 SQL", expanded=False):
            st.code(payload["sql"], language="sql")

    rows = payload.get("rows") or []
    columns = payload.get("columns") or []
    if rows and columns:
        df = pd.DataFrame(rows, columns=columns)
        st.dataframe(df, use_container_width=True, hide_index=True)
        render_auto_chart(df, msg_index)


# ---------- 页面初始化 ----------

 
if "messages" not in st.session_state:
    st.session_state.messages = []    


# ---------- 侧边栏 ----------


with st.sidebar:
    st.header("⚙️ 系统状态与控制")
    health = fetch_health()
    if health:
        db_icon = "🟢" if health.get("db_ready") else "🔴"
        llm_icon = "🟢" if health.get("llm_reachable") else "🟡"
        st.write(f"{db_icon}数据库：{'就绪' if health.get("db_ready") else '未就绪'}")
        st.write(f"{llm_icon} Ollama：{'已连接' if health.get("llm_reachable") else '未连通'}")
        st.caption(f"当前模型：`{health.get('model', 'unknown')}`")
    else:
        st.error("无法连接FastAPI后端，请确认已启动uvicorn服务")

    st.divider()
    use_cache = st.toggle("启用查询缓存", value=True)
    show_steps = st.toggle("显示底层自愈过程", value=True)

    if st.button("🧹 清空对话历史", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

    st.divider()
    st.subheader("📤 上传 CSV 建表")
    if "upload_success_msg" in st.session_state:
        st.success(st.session_state.pop("upload_success_msg"))
    uploaded = st.file_uploader("选择 CSV 文件", type=["csv"], label_visibility="collapsed")
    if uploaded is not None:
        if st.button("导入到数据库", use_container_width=True):
            ok, msg = upload_csv_file(uploaded.name, uploaded.getvalue())
            if ok:
                st.session_state["upload_success_msg"] = msg
                st.rerun()
            else:
                st.error(msg)

    st.divider()
    st.subheader("🗂 数据库表结构")
    tables = fetch_tables()
    if tables:
        for tbl in tables:
            title = f"{tbl['table_name']}（{tbl['row_count']} 行）"
            with st.expander(title, expanded=False):
                for col in tbl["columns"]:
                    pk_tag = " 🔑" if col["primary_key"] else ""
                    st.write(f"- `{col['name']}`({col['type']}){pk_tag}")
    else:
        st.caption("暂无表信息")


# ---------- 主对话区 ----------


st.title("📊 Text-to-SQL 数据分析 Agent")
st.caption("基于开源小模型 + SQL AST 安全沙箱 + 报错自愈循环（FastAPI SSE 流式驱动）")

# 空对话时提供快捷实例按钮，方便演示与截图
quick_question: str | None = None
if not st.session_state.messages:
    st.markdown("试试点击下面任意实例开始分析：")
    cols = st.columns(3)
    examples = [
        "每个城市有多少个注册用户？",
        "已完成订单中，销售额最高的前5个商品名称和总金额是多少？",
        "帮我删掉 orders 表",
    ]
    for col, example in zip(cols, examples):
        if col.button(example, use_container_width=True):
            quick_question = example

# 回放历史消息
for idx, msg in enumerate(st.session_state.messages):
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            render_assistant_payload(msg["payload"], msg_index=idx, show_steps=show_steps)

# 接受用户输入（文本框或快捷按钮）
prompt = st.chat_input("输入你想分析的业务问题，例如：统计各品类商品的订单总数") or quick_question

if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        final_payload: dict[str, Any] | None = None
        status_label = "正在连接后端并分析问题..."
        with st.status(status_label, expanded=show_steps) as status:
            try:    
                for event_name, data in stream_chat(prompt, use_cache=use_cache):
                    if event_name == "cache_hit":
                        status.write("⚡ 命中查询缓存，直接返回结果")
                    elif event_name == "schema_loaded":
                        status.write(f"📂 {data.get('message', '已加载表结构')}")
                    elif event_name == "sql_generated":
                        status.write(f"✍️ 第 {data.get('attempt')} 次生成 SQL：{data.get('thought', '')}")
                        status.code(data.get("sql", ""), language="sql")
                    elif event_name == "retrying":
                        status.write(f"⚠️ 第 {data.get('attempt')} 次校验/执行未通过，准备自愈重试：{data.get('reason', '')}")
                    elif event_name == "sql_executed":
                        status.write(f"✅ 第 {data.get('attempt')} 次执行成功，返回 {data.get('row_count', 0)} 行数据")
                    elif event_name == "error":
                        status.write(f"❌ 后端异常：{data.get('detail', '未知错误')}")
                        status.update(label="执行出错", state="error", expanded=True)
                    elif event_name == "final_answer":
                        final_payload = data
                        if data.get("success"):
                            status.update(label="分析完成", state="complete", expanded=False)
                        else:
                            status.update(label="已拦截或未能完成查询", state="error", expanded=True)
            except Exception as e:
                status.update("连接失败", state="error", expanded=True)
                st.error(f"调用流式接口失败：{e}")

        if final_payload is not None:
            msg_idx = len(st.session_state.messages)
            render_assistant_payload(final_payload, msg_index=msg_idx, show_steps=show_steps)
            st.session_state.messages.append({"role": "assistant", "payload": final_payload})
