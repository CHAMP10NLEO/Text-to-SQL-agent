import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

def generate_trace_id() -> str:
    """生成12位短链路追踪ID"""
    return uuid.uuid4().hex[:12]


def write_trace_log(
        log_path: str | Path,
        *,
        trace_id: str,
        question: str,
        success: bool,
        sql: str = "",
        attempts: int = 0,
        cache_hit: bool = False,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        elapsed_seconds: float = 0.0,
        error: str = ""
) -> None:
    """将单次请求执行轨迹追加写入JSONL日志文件"""
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "trace_id": trace_id,
        "question": question,
        "success": success,
        "sql": sql,
        "attempts": attempts,
        "cache_hit": cache_hit,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "elapsed_seconds": elapsed_seconds,
        "error": error
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        