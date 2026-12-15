from my_agent.agent.core import TextToSQLAgent
from my_agent.config import get_settings
from my_agent.db.init_sample_db import init_ecommerce_db

def main() -> None:
    settings = get_settings()
    init_ecommerce_db(settings.db_path)
    agent = TextToSQLAgent(settings)

    print("=" * 50)
    print(f"Text-To-SQL Agent已启动 | 模型：{settings.llm_model_name}")
    print(f"数据库：{settings.db_path} | 输入'exit'推出")
    print("=" * 50)

    while True:
        question = input("\n请输入分析问题：").strip()
        if not question:
            continue
        if question.lower() in {"exit", "quit", "q"}:
            break

        res = agent.run(question)
        print("\n--- 运行轨迹 ---")
        for step in res.trace_steps:
            print(f"  • {step}")

        if res.success:
            print(f"\n[最终SQL] {res.sql}")
            if res.data is not None and not res.data.empty:
                print("\n[查询结果预览]")
                print(res.data.head(10).to_string(index=False))
        print(f"\n[分析结论] ({res.elapsed_seconds}s, 尝试{res.attempts}次)\n{res.answer}")
        