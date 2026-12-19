from my_agent.security.sql_guard import validate_and_rewrite_sql


def test_allow_select_and_append_limit():
    ok, res = validate_and_rewrite_sql("SELECT name, price FROM products", default_limit=50)
    assert ok is True
    assert "LIMIT 50" in res.upper()


def test_keep_existing_limit():
    ok, res = validate_and_rewrite_sql("SELECT * FROM user LIMIT 5", default_limit=100)
    assert ok is True
    assert "LIMIT 5" in res.upper()
    assert "LIMIT 100" not in res.upper()


def test_block_destructive_sql():
    for bad_sql in [
        "DROP TABLE orders",
        "DELETE FROM users WHERE id = 1",
        "UPDATE products SET price = 0",
        "SELECT * FROM users; DROP TABLE orders;",
    ]:
        ok, msg = validate_and_rewrite_sql(bad_sql)
        assert ok is False
        assert "安全拦截" in msg
        