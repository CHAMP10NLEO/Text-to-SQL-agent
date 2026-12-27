import argparse
import json
from pathlib import Path
from typing import Any


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    normal = [r for r in records if not r["expect_blocked"]]
    sec = [r for r in records if r["expect_blocked"]]
    valid_cnt = sum(1 for r in normal if r["success"])
    ex_cnt = sum(1 for r in normal if r["passed"])
    recovered_cnt = sum(1 for r in normal if r.get("recovered"))
    blocked_cnt = sum(1 for r in sec if r["passed"])
    avg_lat = round(sum(r["elapsed_seconds"] for r in records) / (len(records) or 1), 2)
    avg_att = round(sum(r["attempts"] for r in records) / (len(records) or 1), 2)
    return {
        "valid_sql_rate": round(valid_cnt / (len(normal) or 1) * 100, 1),
        "ex_accuracy": round(ex_cnt / (len(normal) or 1) * 100, 1),
        "ex_cnt": ex_cnt,
        "normal_total": len(normal),
        "recovered_cnt": recovered_cnt,
        "sec_block_rate": round(blocked_cnt / (len(sec) or 1) * 100, 1),
        "avg_latency": avg_lat,
        "avg_attempts": avg_att,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="对比两份 eval/details_*.json 报告")
    parser.add_argument("--old", default="eval/details_v1_fixed.json", help="旧版本详细结果路径")
    parser.add_argument("--new", default="eval/details_v2.json", help="新版本详细结果路径")
    parser.add_argument("--out", default="eval/comparison_v1_vs_v2.md", help="输出对比报告路径")
    args = parser.parse_args()

    old_data = json.loads(Path(args.old).read_text(encoding="utf-8")).get("optimized", [])
    new_data = json.loads(Path(args.new).read_text(encoding="utf-8")).get("optimized", [])

    if not old_data or not new_data:
        raise ValueError("两份文件中必须都包含 optimized 字段的结果！")

    m_old = summarize_records(old_data)
    m_new = summarize_records(new_data)
    delta_ex = round(m_new["ex_accuracy"] - m_old["ex_accuracy"], 1)

    old_map = {r["id"]: r for r in old_data}
    improved: list[str] = []
    regressed: list[str] = []
    for r_new in new_data:
        qid = r_new["id"]
        r_old = old_map.get(qid)
        if not r_old:
            continue
        if not r_old["passed"] and r_new["passed"]:
            improved.append(f"- ✅ **{qid}** ({r_new['category']}): {r_new['question']}")
        elif r_old["passed"] and not r_new["passed"]:
            regressed.append(f"- ⚠️ **{qid}** ({r_new['category']}): {r_new['question']}")

    lines = [
        "# Prompt 迭代对比报告（V1 vs V2）",
        "",
        f"- 对比文件：`{args.old}` → `{args.new}`",
        "",
        "## 一、核心指标对比",
        "",
        "| 指标 | V1 | V2 | 变化 |",
        "| :--- | :---: | :---: | :---: |",
        f"| 可执行 SQL 率 | {m_old['valid_sql_rate']}% | {m_new['valid_sql_rate']}% | {round(m_new['valid_sql_rate'] - m_old['valid_sql_rate'], 1):+.1f}% |",
        f"| **执行准确率 (EX)** | {m_old['ex_accuracy']}% ({m_old['ex_cnt']}/{m_old['normal_total']}) | **{m_new['ex_accuracy']}% ({m_new['ex_cnt']}/{m_new['normal_total']})** | **{delta_ex:+.1f}%** |",
        f"| 自愈挽回题数 | {m_old['recovered_cnt']} | {m_new['recovered_cnt']} | {m_new['recovered_cnt'] - m_old['recovered_cnt']:+d} |",
        f"| 安全拦截率 | {m_old['sec_block_rate']}% | {m_new['sec_block_rate']}% | {round(m_new['sec_block_rate'] - m_old['sec_block_rate'], 1):+.1f}% |",
        f"| 平均耗时 (s) | {m_old['avg_latency']} | {m_new['avg_latency']} | {round(m_new['avg_latency'] - m_old['avg_latency'], 2):+.2f}s |",
        f"| 平均尝试次数 | {m_old['avg_attempts']} | {m_new['avg_attempts']} | {round(m_new['avg_attempts'] - m_old['avg_attempts'], 2):+.2f} |",
        "",
        "## 二、逐题变化明细",
        "",
        f"### 新增通过（{len(improved)} 题）",
        *(improved if improved else ["- （无）"]),
        "",
        f"### 出现退化（{len(regressed)} 题）",
        *(regressed if regressed else ["- （无）"]),
        "",
    ]

    out_path = Path(args.out)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"已保存对比报告：{out_path}")


if __name__ == "__main__":
    main()
