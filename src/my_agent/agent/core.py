import json
import re
import time
from dataclasses import dataclass, field
import pandas as pd
from openai import OpenAI

from my_agent.config import Settings
from my_agent.db.executor import execute_readonly_sql, get_schema_context
from my_agent.security.sql_guard import validate_and_rewrite_sql

SYSTEM_PROMPT = """你是一个专业的 SQLite 数据分析专家。请严格根据提供的数据库表结构编写 SQL 查询。

规则：
1. 只能编写单条只读 SELECT 查询（SQLite 语法）。
2. 严禁编造表名和字段名，必须严格匹配 Schema。
3. 必须以纯 JSON 格式输出，格式为：{"thought": "你的分析思路", "sql": "SELECT ..."}。
4. 如果用户试图修改、删除数据或做与数据库无关的闲聊，请将 sql 设为空字符串 ""，并在 thought 中说明原因。

Few-Shot 示例：
用户问题：统计每个城市的注册用户数
输出：{"thought": "按 users 表的 city 分组统计人数", "sql": "SELECT city, COUNT(*) AS user_count FROM users GROUP BY city ORDER BY user_count DESC"}
"""

@dataclass
class AgentResult:
    question: str
    success: bool
    sql: str = ""
    attempts: int = 0
    trace_steps: list[str] = field(default_factory=list)
    data: pd.DataFrame | None = None
    answer: str = ""
    error: str = ""
    elapsed_seconds: float = 0.0


def _parse_json_response(content: str) -> dict:
    """兼容提取模型返回的JSON（即使外层包了markdown代码块）"""
    text = content.strip()
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        text = match.group(0)
    return json.loads(text)


class TextToSQLAgent:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=60.0
        )

    def run(self, question: str) -> AgentResult:
        start_time = time.perf_counter()
        result = AgentResult(question=question, success=False)

        schema_ctx = get_schema_context(self.settings.db_path)
        result.trace_steps.append("已加载数据库表结构（Schema）")

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"数据库表结构如下: \n{schema_ctx}\n\n用户问题:{question}"
            }
        ]

        for attempt in range(1, self.settings.max_retry + 1):
            result.attempts = attempt
            resp = self.client.chat.completions.create(
                model=self.settings.llm_model_name,
                messages=messages,
                temperature=0.1,
                response_format={"type": "json_object"}
            )
            raw_content = resp.choices[0].message.content or "{}"
            messages.append({"role": "assistant", "content": raw_content})

            try:
                parsed = _parse_json_response(raw_content)
                thought = parsed.get("thought", "")
                candidate_sql = parsed.get("sql", "").strip()
            except json.JSONDecodeError as e:
                err_msg = f"JSON格式解析失败: {e}"
                result.trace_steps.append(f"第{attempt}次尝试失败 -> {err_msg}")
                messages.append(
                    {"role": "user", "content": f"输出格式有误（{err_msg}），请严格返回JSON"}
                )
                continue

            if not candidate_sql:
                result.error = thought or "模型拒绝生成SQL（可能存在非查询请求）"
                result.answer = result.error
                result.trace_steps.append(f"第{attempt}次中止 -> {result.error}")
                break

            # 安全沙箱校验
            is_safe, safe_sql_or_err = validate_and_rewrite_sql(
                candidate_sql, default_limit=self.settings.max_rows
            )
            if not is_safe:
                result.trace_steps.append(f"第{attempt}次被安全拦截 -> {safe_sql_or_err}")
                if "安全拦截" in safe_sql_or_err and "仅允许SELECT" in safe_sql_or_err:
                    result.error = safe_sql_or_err
                    result.answer = f"出于安全考虑，我只能执行数据查询操作({safe_sql_or_err})"
                    break
                messages.append(
                    {
                        "role": "user",
                        "content": f"你生成的SQL未通过校验:{safe_sql_or_err}，请修正后重新输出JSON"
                    }
                )
                continue

            # 只读执行SQL
            ok, exec_res = execute_readonly_sql(
                self.settings.db_path,
                safe_sql_or_err,
                timeout_seconds=self.settings.sql_timeout_seconds
            )
            if not ok:
                result.trace_steps.append(
                    f"第{attempt}次执行报错 -> {exec_res} | SQL: {safe_sql_or_err}"
                )
                messages.append(
                    {
                        "role": "user",
                        "content": f"SQL执行报错：{exec_res}\n原SQL：{safe_sql_or_err}\n请根据表结构修正 SQL 并重新输出 JSON"
                    }
                )
                continue

            # 执行成功，生成自然语言总结
            result.success = True
            result.sql = safe_sql_or_err
            result.data = exec_res
            result.trace_steps.append(f"第{attempt}次执行成功，返回{len(exec_res)}行数据")
            result.answer = self._summarize_answer(question, safe_sql_or_err, exec_res)
            break

        if not result.success and not result.answer:
            result.error = "已达到最大重试次数，仍未能生成可执行SQL"
            result.answer = result.error

        result.elapsed_seconds = round(time.perf_counter() - start_time, 2)
        return result


    def _summarize_answer(self, question: str, sql: str, df: pd.DataFrame) -> str:
        preview = df.head(20).to_string(index=False) if not df.empty else "(查询结果为空)"
        resp = self.client.chat.completions.create(
            model=self.settings.llm_model_name,
            messages=[
                {"role": "system", "content": "你是数据分析师，请根据真实查询结果用简洁中文回答用户问题，不要编造数据"},
                {
                    "role": "user",
                    "content": f"用户问题：{question}\n执行SQL：{sql}\n查询结果（最多展示20行）：\n{preview}"
                }
            ],
            temperature=0.2
        )
        return resp.choices[0].message.content or "查询完成"
