import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
import httpx
import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from my_agent.agent.core import AgentResult, TextToSQLAgent
from my_agent.cache.query_cache import QueryCache
from my_agent.config import get_settings
from my_agent.db.executor import get_tables_info
from my_agent.db.init_sample_db import import_csv_to_db, init_ecommerce_db
from my_agent.observability.logger import generate_trace_id, write_trace_log

settings = get_settings()
agent = TextToSQLAgent(settings)
query_cache = QueryCache(maxsize=256, ttl_seconds=300)
TRACE_LOG_PATH = "logs/traces.jsonl"

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_ecommerce_db(settings.db_path)
    yield


app = FastAPI(
    title="Text-to-SQL Agent API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500, description="用户自然语言提问")
    use_cache: bool = Field(default=True, description="是否启用查询缓存")


def _format_sse(event: str, data: dict[str, Any]) -> str:
    """按SSE标准格式打包单帧数据"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _serialize_result(result: AgentResult, trace_id: str, cache_hit: bool) -> dict[str, Any]:
    """将AgentResult转为可JSON序列化的字典（处理DataFrame与NaN）"""
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    if result.data is not None and not result.data.empty:
        columns = list(result.data.columns)
        clean_df = result.data.where(pd.notnull(result.data), None)
        rows = clean_df.to_dict(orient="records")

    return {
        "trace_id": trace_id,
        "question": result.question,
        "success": result.success,
        "sql": result.sql,
        "attempts": result.attempts,
        "trace_steps": result.trace_steps,
        "columns": columns,
        "rows": rows,
        "answer": result.answer,
        "error": result.error,
        "elapsed_seconds": result.elapsed_seconds,
        "cache_hit": cache_hit,
    }


# 健康检查
@app.get("/health")
def health_check() -> dict[str, Any]:
    db_ready = Path(settings.db_path).exists()
    llm_reachable = False
    base_url = settings.llm_base_url.rstrip("/")
    try:
        headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
        resp = httpx.get(f"{base_url}/models", headers=headers, timeout=3.0)
        llm_reachable = resp.status_code == 200
    except Exception:
        llm_reachable = False

    return {
        "status": "ok" if db_ready else "degraded",
        "db_ready": db_ready,
        "llm_reachable": llm_reachable,
        "model": settings.llm_model_name,
    }

   
# 表结构查询
@app.get("/api/tables")
def list_tables() -> dict[str, Any]:
    if not Path(settings.db_path).exists():
        raise HTTPException(status_code=404, detail="数据库尚未初始化")
    return {"tables": get_tables_info(settings.db_path)}


# CSV上传建表
@app.post("/api/upload-csv")
async def upload_csv(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="仅支持上传.csv格式文件")

    # 防止路径穿越，并清理表名为安全标识符
    safe_filename = Path(file.filename).name
    raw_stem = Path(safe_filename).stem
    table_name = re.sub(r"[^a-zA-Z0-9_]", "_", raw_stem).strip("_").lower()
    if not table_name or table_name[0].isdigit():
        table_name = f"tbl_{table_name or 'uploaded'}"

    upload_dir = Path("data/uploads")
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_path = upload_dir / safe_filename

    content = await file.read()
    saved_path.write_bytes(content)

    try:
        row_count = import_csv_to_db(str(saved_path), table_name, settings.db_path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"CSV解析或入库失败: {e}")

    # 数据库结构变化后清空查询缓存，防止返回旧缓存
    query_cache.clear()
    return {
        "message": "CSV导入成功",
        "table_name": table_name,
        "row_count": row_count,
    }


# SSE流式问答
@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest) -> StreamingResponse:
    trace_id = generate_trace_id()

    def event_generator():
        # 先检查缓存
        if req.use_cache:
            cached = query_cache.get(req.question)
            # 命中缓存
            if cached is not None:
                payload = {**cached, "trace_id": trace_id, "cache_hit": True}
                write_trace_log(
                    TRACE_LOG_PATH,
                    trace_id=trace_id,
                    question=req.question,
                    success=payload["success"],
                    sql=payload["sql"],
                    attempts=0,
                    cache_hit=True,
                    elapsed_seconds=0.0,
                )                       
                yield _format_sse("cache_hit", {"trace_id": trace_id, "message": "命中查询缓存"})
                yield _format_sse("final_answer", payload)
                return 

        # 未命中缓存，流式执行Agent
        try:
            for item in agent.run_stream(req.question):
                event_name = item["event"]
                data = item["data"]
                if event_name == "final_answer":             
                    result: AgentResult = data["result"]
                    payload = _serialize_result(result, trace_id=trace_id, cache_hit=False)
                    if result.success and req.use_cache:
                        query_cache.set(req.question, payload)
                    write_trace_log(
                        TRACE_LOG_PATH,
                        trace_id=trace_id,
                        question=req.question,
                        success=result.success,
                        sql=result.sql,
                        attempts=result.attempts,
                        cache_hit=False,
                        prompt_tokens=result.prompt_tokens,
                        completion_tokens=result.completion_tokens,
                        elapsed_seconds=result.elapsed_seconds,
                        error=result.error,
                    )
                    yield _format_sse("final_answer", payload)
                else:
                    yield _format_sse(event_name, {"trace_id": trace_id, **data})
        except Exception as e:
            write_trace_log(
                TRACE_LOG_PATH,
                trace_id=trace_id,
                question=req.question,
                success=False,
                error=str(e),
            )    
            yield _format_sse("error", {"trace_id": trace_id, "detail": str(e)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )
