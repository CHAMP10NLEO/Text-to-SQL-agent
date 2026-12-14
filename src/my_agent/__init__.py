import os
from dotenv import load_dotenv
from openai import OpenAI

def main() -> None:
    #加载.env文件的环境变量
    load_dotenv()

    base_url = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
    api_key = os.getenv("LLM_API_KEY", "ollama")
    model_name = os.getenv("LLM_MODEL_NAME", "qwen2.5-coder:7b")

    #初始化客户端
    client = OpenAI(base_url=base_url, api_key=api_key)

    print(f"正在连接模型：{model_name}({base_url}) ...")

    #发送一条最简单的测试对话
    response = client.chat.completions.create(
        model=model_name,
        messages=[
            {"role":"system","content":"你是一个简洁的技术助手"},
            {"role":"user","content":"用一句话告诉我：什么是Text-to-SQL？"}
        ],
        temperature=0.1
    )

    print("\n模型回复：")
    print(response.choices[0].message.content)
    