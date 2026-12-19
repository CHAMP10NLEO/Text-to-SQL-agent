from fastapi.testclient import TestClient
from my_agent.api import app as api_module
from dataclasses import replace


def test_health_and_tables(tmp_path, monkeypatch):
    # 使用独立临时数据库，避免污染正式数据
    db_file = tmp_path / "test.db"
    monkeypatch.setattr(api_module, "settings", replace(api_module.settings, db_path = str(db_file)))
    api_module.init_ecommerce_db(str(db_file))

    client = TestClient(api_module.app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["db_ready"] is True

    tables = client.get("/api/tables")
    assert tables.status_code == 200
    names = {t["table_name"] for t in tables.json()["tables"]}
    assert {"users", "products", "orders", "order_items"} <= names


def test_chat_stream_mocked(monkeypatch):
    def fake_stream(question: str):
        yield {"event": "schema_loaded", "data": {"message": "ok"}}
        yield {
            "event": "final_answer",
            "data": {
                "result": api_module.AgentResult(
                    question=question,
                    success=True,
                    sql="SELECT COUNT (*) AS cnt FROM users LIMIT 100",
                    attempts=1,
                    answer="共30名用户",
                    elapsed_seconds=0.1,
                )
            }
        }

    api_module.query_cache.clear()
    monkeypatch.setattr(api_module.agent, "run_stream", fake_stream)
    client = TestClient(api_module.app)

    with client.stream(
        "POST", "/api/chat/stream", json={"question": "有多少用户？", "use_cache": False}
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "event: schema_loaded" in body
        assert "event: final_answer" in body
        assert "共30名用户" in body
    