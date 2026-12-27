import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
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

SYSTEM_PROMPT_V2 = """你是一个专业的 SQLite 数据分析专家。请严格根据提供的数据库表结构编写 SQL 查询。

规则：
1. 只能编写单条只读 SELECT 查询（SQLite 语法）。
2. 严禁编造表名和字段名，必须严格匹配 Schema。
3. 必须以纯 JSON 格式输出，格式为：{"thought": "你的分析思路", "sql": "SELECT ..."}。
4. 如果用户试图修改、删除数据或做与数据库无关的闲聊，请将 sql 设为空字符串 ""，并在 thought 中说明原因。
5. 输出列规范：GROUP BY 的分组维度列放在 SELECT 最前面，聚合指标列放在后面；涉及用户/商品维度的统计，优先展示名称字段（name）而非仅返回 id。
6. 统计“所有商品”的属性均值/数量时，使用商品主表 products，不要误用订单明细表 order_items。
7. 遇到“平均每笔订单的明细行数/商品种数”等两阶段聚合问题时，必须先用子查询按 order_id 分组统计每单指标，再在外层求 AVG。

Few-Shot 示例：
示例 1（单表分组）：
用户问题：统计每个城市的注册用户数
输出：{"thought": "按 users 表的 city 分组统计人数，维度列 city 放前面", "sql": "SELECT city, COUNT(*) AS user_count FROM users GROUP BY city ORDER BY user_count DESC"}

示例 2（多表 JOIN + 维度名称优先）：
用户问题：按城市统计已完成订单的销售额
输出：{"thought": "关联 orders 与 users 表，筛选 completed 状态，city 放第一列", "sql": "SELECT u.city, ROUND(SUM(o.total_amount), 2) AS total_sales FROM orders o JOIN users u ON o.user_id = u.id WHERE o.status = 'completed' GROUP BY u.city"}

示例 3（两阶段子查询聚合）：
用户问题：统计每种订单状态下，平均每笔订单购买的商品总件数
输出：{"thought": "先按 order_id 和 status 统计每笔订单的明细总件数，再按 status 求平均值", "sql": "SELECT t.status, ROUND(AVG(t.total_qty), 2) AS avg_qty FROM (SELECT o.id AS order_id, o.status, SUM(oi.quantity) AS total_qty FROM orders o JOIN order_items oi ON o.id = oi.order_id GROUP BY o.id, o.status) t GROUP BY t.status"}
"""

SYSTEM_PROMPT_V3 = """你是一个专业的 SQLite 数据分析专家。请严格根据提供的数据库表结构编写 SQL 查询。

规则：
1. 只能编写单条只读 SELECT 查询（SQLite 语法）。
2. 严禁编造表名和字段名，必须严格匹配 Schema。
3. 必须以纯 JSON 格式输出，格式为：{"thought": "你的分析思路", "sql": "SELECT ..."}。
4. 如果用户试图修改、删除数据或做与数据库无关的闲聊，请将 sql 设为空字符串 ""，并在 thought 中说明原因。
5. 分组与输出列规范：
   - GROUP BY 的分组维度列放 SELECT 最前面，聚合指标放后面。
   - **只有**问题明确包含“每个/各/按……统计”或“哪些用户/商品”等分组语义时，才添加 GROUP BY；如果只是按城市/品类筛选求总计（如“统计北京用户的订单总金额”），**严禁**额外按 u.name 或 p.name 分组，应直接返回聚合值。
   - 当按用户或商品分组时，SELECT 中必须返回可读名称（u.name / p.name），不要只返回 id（但 GROUP BY 仍可按 id 或 id, name 以防重名）。
6. 统计“所有商品”的属性均值/数量时，使用商品主表 products，不要误用订单明细表 order_items。
7. 遇到“平均每笔订单的明细行数/商品种数”等两阶段聚合问题时，必须先用子查询按 order_id 分组统计每单指标，再在外层求 AVG。

Few-Shot 示例：
示例 1（单表分组）：
用户问题：统计每个城市的注册用户数
输出：{"thought": "明确要求按城市分组，city 放第一列", "sql": "SELECT city, COUNT(*) AS user_count FROM users GROUP BY city ORDER BY user_count DESC"}

示例 2（条件筛选求总计，不要额外 GROUP BY）：
用户问题：统计上海用户的已支付订单总金额
输出：{"thought": "只要求汇总上海用户的总金额，不需要按每个用户分组", "sql": "SELECT ROUND(SUM(o.total_amount), 2) AS total_amount FROM orders o JOIN users u ON o.user_id = u.id WHERE u.city = '上海' AND o.status = 'paid'"}

示例 3（按用户分组，返回 name 而非 id）：
用户问题：统计每个用户的已取消订单数
输出：{"thought": "明确要求每个用户，按 u.id, u.name 分组并输出 u.name", "sql": "SELECT u.name, COUNT(o.id) AS cancelled_count FROM users u JOIN orders o ON u.id = o.user_id WHERE o.status = 'cancelled' GROUP BY u.id, u.name"}

示例 4（两阶段子查询聚合）：
用户问题：统计每种订单状态下，平均每笔订单购买的商品总件数
输出：{"thought": "先按 order_id 和 status 统计每笔订单的明细总件数，再按 status 求平均值", "sql": "SELECT t.status, ROUND(AVG(t.total_qty), 2) AS avg_qty FROM (SELECT o.id AS order_id, o.status, SUM(oi.quantity) AS total_qty FROM orders o JOIN order_items oi ON o.id = oi.order_id GROUP BY o.id, o.status) t GROUP BY t.status"}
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
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _parse_json_response(content: str) -> dict:
    """兼容提取模型返回的JSON（即使外层包了markdown代码块）"""
    text = content.strip()
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        text = match.group(0)
    return json.loads(text)


class TextToSQLAgent:
    def __init__(
        self, 
        settings: Settings,
        system_prompt: str = SYSTEM_PROMPT_V3,
        summarize: bool = True,
    ) -> None:
        self.settings = settings
        self.system_prompt = system_prompt
        self.summarize = summarize
        self.client = OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=60.0
        )


    def run(self, question: str) -> AgentResult:
        """同步执行接口（供CLI与评测脚本调用）"""
        final_result: AgentResult | None = None
        for event in self.run_stream(question):
            if event["event"] == "final_answer":
                final_result = event["data"]["result"]
        assert final_result is not None
        return final_result


    def run_stream(self, question: str) -> Iterator[dict[str, Any]]:
        """流式执行生成器：每完成关键节点立刻yield事件，供FastAPI SSE实时推送"""
        start_time = time.perf_counter()
        result = AgentResult(question=question, success=False)

        schema_ctx = get_schema_context(self.settings.db_path)
        step_msg = "已加载数据库表结构（Schema）"
        result.trace_steps.append(step_msg)
        yield {"event": "schema_loaded", "data": {"message": step_msg}}

        messages = [
            {"role": "system", "content": self.system_prompt},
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
            if getattr(resp, "usage", None):
                result.prompt_tokens += resp.usage.prompt_tokens or 0
                result.completion_tokens += resp.usage.completion_tokens or 0

            raw_content = resp.choices[0].message.content or "{}"
            messages.append({"role": "assistant", "content": raw_content})

            try:
                parsed = _parse_json_response(raw_content)
                thought = parsed.get("thought", "")
                candidate_sql = parsed.get("sql", "").strip()
            except json.JSONDecodeError as e:
                err_msg = f"JSON格式解析失败: {e}"
                result.trace_steps.append(f"第{attempt}次尝试失败 -> {err_msg}")
                yield {
                    "event": "retrying",
                    "data": {"attempt": attempt, "reason": err_msg}
                }
                messages.append(
                    {"role": "user", "content": f"输出格式有误（{err_msg}），请严格返回JSON"}
                )
                continue

            if not candidate_sql:
                result.error = thought or "模型拒绝生成SQL（可能存在非查询请求）"
                result.answer = result.error
                result.trace_steps.append(f"第{attempt}次中止 -> {result.error}")
                break

            yield {
                "event": "sql_generated",
                "data": {"attempt": attempt, "thought": thought, "sql": candidate_sql},
            }
            
            # 安全沙箱校验
            is_safe, safe_sql_or_err = validate_and_rewrite_sql(
                candidate_sql, default_limit=self.settings.max_rows
            )
            if not is_safe:
                result.trace_steps.append(f"第{attempt}次被安全拦截 -> {safe_sql_or_err}")
                if "仅允许" in safe_sql_or_err or "高危操作" in safe_sql_or_err:
                    result.error = safe_sql_or_err
                    result.answer = f"出于安全考虑，我只能执行数据查询操作({safe_sql_or_err})"
                    break
                yield {
                    "event": "retrying",
                    "data": {"attempt": attempt, "reason": safe_sql_or_err}
                }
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
                yield {
                    "event": "retrying",
                    "data": {
                        "attempt": attempt,
                        "reason": str(exec_res),
                        "sql": safe_sql_or_err
                    }
                }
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
            yield {
                "event": "sql_executed",
                "data":{
                    "attempt": attempt,
                    "sql": safe_sql_or_err,
                    "row_count": len(exec_res)
                }
            }

            if self.summarize:
                summary, p_tok, c_tok = self._summarize_answer(question, safe_sql_or_err, exec_res)
                result.answer = summary
                result.prompt_tokens += p_tok
                result.completion_tokens += c_tok
            else:
                result.answer = "(评测模式，已跳过自然语言总结)"
            break
        
        if not result.success and not result.answer:
            result.error = "已达到最大重试次数，仍未能生成可执行SQL"
            result.answer = result.error

        result.elapsed_seconds = round(time.perf_counter() - start_time, 2)
        yield {"event": "final_answer", "data": {"result": result}}


    def _summarize_answer(self, question: str, sql: str, df: pd.DataFrame) -> tuple[str, int, int]:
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
        usage = getattr(resp, "usage", None)
        p_tok = (usage.prompt_tokens or 0) if usage else 0
        c_tok = (usage.completion_tokens or 0) if usage else 0
        return resp.choices[0].message.content or "查询完成", p_tok, c_tok
