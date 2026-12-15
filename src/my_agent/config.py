import os
from dataclasses import dataclass
from dotenv import load_dotenv

@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_api_key: str
    llm_model_name: str
    db_path: str
    max_retry: int
    sql_timeout_seconds: int
    max_rows: int = 100

def get_settings() -> Settings:
    load_dotenv()
    return Settings(
        llm_base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"),
        llm_api_key=os.getenv("LLM_API_KEY", "ollama"),
        llm_model_name=os.getenv("LLM_MODEL_NAME", "qwen2.5-coder:7b"),
        db_path=os.getenv("DB_PATH", "data/ecommerce.db"),
        max_retry=int(os.getenv("MAX_RETRY", "3")),
        sql_timeout_seconds=int(os.getenv("SQL_TIMEOUT_SECONDS", "5")),
    )
    