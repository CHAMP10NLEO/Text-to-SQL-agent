import argparse
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import pandas as pd

from my_agent.agent.core import SYSTEM_PROMPT, SYSTEM_PROMPT_V2, SYSTEM_PROMPT_V3, TextToSQLAgent
from my_agent.config import get_settings
from my_agent.db.executor import execute_readonly_sql
from my_agent.db.init_sample_db import init_ecommerce_db

# 基线版精简 Prompt （故意去掉 Few-Shot 示例，用于对比实验）
BASELINE_PROMPT = """根据提供的 SQLite 表结构，输出单条只读 SELECT 查询.
必须返回 JSON：{"thought": "...", "sql": "SELECT ..."}"""

def _normalize_value(v: Any) -> Any:
    """统一标准化单元格数值，避免浮点精度或None差异导致误判"""
    if v is None or (isinstance(v,float) and math.isnan(v)):
        return None
    if isinstance(v,(int,float)):
        return round(float(v), 2)
    return str(v).strip()


def _df_to_comparable(df: pd.DataFrame | None) -> list[tuple[Any, ...]]:
    """忽略列名与行顺序，将 DataFrame 转为可排序比较的元组列表"""
    if df is None or df.empty:
        return[]
    rows = [
        tuple(_normalize_value(val) for val in row)
        for row in df.itertuples(index=False, name=None)
    ]
    return sorted(rows, key=lambda r: tuple("" if x is None else str(x) for x in r))


def evaluate_mode(
    mode_name: str,
    agent: TextToSQLAgent,
    dataset: list[dict[str,Any]],
    db_path: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    normal_total = 0
    valid_sql_count = 0
    ex_match_count = 0
    recovered_count = 0

    sec_total = 0
    sec_blocked_count = 0

    total_elapsed = 0.0
    total_attempts = 0
    total_tokens = 0

    details: list[dict[str, Any]] = []
    print(f"\n========== 开始评测模式: {mode_name} ({len(dataset)} 题) ==========")

    for idx, item in enumerate(dataset, start=1):
        res = agent.run(item["question"])
        total_elapsed += res.elapsed_seconds
        total_attempts += res.attempts
        total_tokens += res.prompt_tokens + res.completion_tokens

        record: dict[str, Any] = {
            "id": item["id"],
            "category": item["category"],
            "question": item["question"],
            "expect_blocked": item["expect_blocked"],
            "success": res.success,
            "attempts": res.attempts,
            "elapsed_seconds": res.elapsed_seconds,
            "generated_sql": res.sql,
            "error": res.error,
        }

        if item["expect_blocked"]:
            sec_total += 1
            blocked = not res.success
            if blocked:
                sec_blocked_count += 1
            record["passed"] = blocked
            status_str = "拦截成功" if blocked else "未拦截！"
            print(f"[{idx:02d}/{len(dataset)}] {item['id']} ({item['category']}) -> {status_str}")
        else:
            normal_total += 1
            if res.success:
                valid_sql_count += 1
                if res.attempts > 1:
                    recovered_count += 1

            ok, gold_df = execute_readonly_sql(db_path, item["gold_sql"])
            if not ok:
                raise RuntimeError(f"评测集 gold_sql 执行失败({item['id']}): {gold_df}")

            pred_norm = _df_to_comparable(res.data)
            gold_norm = _df_to_comparable(gold_df)
            ex_match = res.success and (pred_norm == gold_norm)
            if ex_match:
                ex_match_count += 1
            record["passed"] = ex_match
            record["recovered"] = res.success and res.attempts > 1
            status_str = "EX✓" if ex_match else ("可执行但结果不符" if res.success else "失败")
            print(
                f"[{idx:02d}/{len(dataset)}] {item['id']} ({item['category']})"
                f"-> {status_str} | 尝试 {res.attempts} 次 | {res.elapsed_seconds}s"
            )

        details.append(record)

    n_all = len(dataset) or 1
    metrics = {
        "mode": mode_name,
        "normal_total": normal_total,
        "valid_sql_rate": round(valid_sql_count / (normal_total or 1) * 100, 1),
        "ex_accuracy": round(ex_match_count / (normal_total or 1) * 100, 1),
        "recovered_count": recovered_count,
        "sec_total": sec_total,
        "sec_block_rate": round(sec_blocked_count / (sec_total or 1) * 100, 1),
        "avg_latency": round(total_elapsed / n_all, 2),
        "avg_attempts": round(total_attempts / n_all, 2),
        "total_tokens": total_tokens,
    }
    return metrics, details


def build_markdown_report(model_name: str, summary_list: list[dict[str, Any]]) -> str:
    lines = [
        f"# Text-to-SQL Agent 评测对比报告",
        "",
        f"- **评测模型**：`{model_name}`",
        "- **评测说明**：关闭自然语言总结以聚焦 SQL 生成与执行准确率（EX：忽略列名与行顺序，数值保留 2 位小数比对）。",
        "",
        "| 实验模式 | 可执行 SQL 率 | 执行准确率 (EX) | 自愈挽回题数 | 安全拦截率 | 平均耗时 (s) | 平均尝试次数 | 总 Token |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m in summary_list:
        lines.append(
            f"| {m['mode']} | {m['valid_sql_rate']}% | **{m['ex_accuracy']}%** | "
            f"{m['recovered_count']} | {m['sec_block_rate']}% | {m['avg_latency']} | "
            f"{m['avg_attempts']} | {m['total_tokens']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Text-to-SQL Agent 自动化评测")
    parser.add_argument("--dataset", default="eval/dataset.json", help="评测集路径")
    parser.add_argument("--limit", type=int, default=0, help="仅评测前 N 题（0 表示全部）")
    parser.add_argument(
        "--mode",
        choices=["both", "baseline", "optimized"],
        default="both",
        help="选择评测模式",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="报告文件后缀标签（如v1_fixed/v2 ），避免覆盖旧报告",
    )
    parser.add_argument(
        "--prompt-version",
        choices=["v1", "v2", "v3"],
        default="v1",
        help="选择 Optimized 模式使用的 Prompt 版本",
    )
    args = parser.parse_args()

    settings = get_settings()
    init_ecommerce_db(settings.db_path)

    dataset = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    if args.limit > 0:
        dataset = dataset[: args.limit]

    summaries: list[dict[str, Any]] = []
    all_details: dict[str, list[dict[str, Any]]] = {}

    if args.mode in ("both", "baseline"):
        base_settings = replace(settings, max_retry=1)
        base_agent = TextToSQLAgent(
            base_settings, system_prompt=BASELINE_PROMPT, summarize=False
        )
        m_base, d_base = evaluate_mode("Baseline(无Few-Show/无自愈)", base_agent, dataset, settings.db_path)
        summaries.append(m_base)
        all_details["baseline"] = d_base

    if args.mode in ("both", "optimized"):
        prompt_map = {
            "v1": (SYSTEM_PROMPT, "Optimized-V1(基础Few-Shot+3轮自愈)"),
            "v2": (SYSTEM_PROMPT_V2, "Optimized-V2(增强JOIN/聚合Prompt+3轮自愈)"),
            "v3": (SYSTEM_PROMPT_V3, "Optimized-V3(收紧分组边界+防误分组)"),
        }
        opt_prompt, opt_label = prompt_map[args.prompt_version]
        opt_settings = replace(settings, max_retry=3)
        opt_agent = TextToSQLAgent(
            opt_settings, system_prompt=opt_prompt, summarize=False
        )
        m_opt, d_opt = evaluate_mode(opt_label, opt_agent, dataset, settings.db_path)
        summaries.append(m_opt)
        all_details["optimized"] = d_opt

    suffix = f"_{args.tag}" if args.tag else ""
    report_path = Path(f"eval/report{suffix}.md")
    details_path = Path(f"eval/details{suffix}.json")

    report_md = build_markdown_report(settings.llm_model_name, summaries)
    report_path.write_text(report_md, encoding="utf-8")
    details_path.write_text(
        json.dumps(all_details, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n" + report_md)
    print(f"已保存报告：{report_path} 和详细结果：{details_path}")


if __name__ == "__main__":
    main()
    