import sqlite3
import time
from pathlib import Path
import pandas as pd

def _connect_readonly(db_path: str) -> sqlite3.Connection:
    abs_path = Path(db_path).resolve()
    if not abs_path.exists():
        raise FileNotFoundError(f"数据库文件不存在：{abs_path}")
    return sqlite3.Connection(f"file:{abs_path.as_posix()}?mode=ro", uri=True)


def get_schema_context(db_path: str) -> str:
    """提取所有表的DDL字段，外键及前2行样例数据，用于提示词上下文"""
    conn = _connect_readonly(db_path)
    cur = conn.cursor()

    tables = [
        row[0] for row in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]

    sections: list[str] = []
    for table in tables:
        cols = cur.execute(f"PRAGMA table_info('{table}')").fetchall()  # 每行返回6列：序号、字段名、类型、非空约束、默认值、是否主键
        col_desc = ", ".join(f"{c[1]} {c[2]}" + (" PRIMARY KEY" if c[5] else "") for c in cols)

        fks = cur.execute(f"PRAGMA foreign_key_list('{table}')").fetchall() # fk[2]=被引用的表、fk[3]=本表字段、fk[4]=对方表的字段
        fk_desc = "; ".join(f"{fk[3]} -> {fk[2]}({fk[4]})" for fk in fks)

        sample_df = pd.read_sql_query(f"SELECT * FROM '{table}' LIMIT 2", conn)
        section = f"表名: {table}\n字段: {col_desc}"
        if fk_desc:
            section += f"\n外键: {fk_desc}"
        section += f"\n样例数据:\n{sample_df.to_string(index=False)}"
        sections.append(section)

    conn.close()  
    return "\n\n---\n\n".join(sections)


def execute_readonly_sql(
        db_path: str, sql: str, timeout_seconds: int = 5
) -> tuple[bool, pd.DataFrame | str]:
    """在只读+超时保护下执行SQL，返回（成功与否，DataFrame或错误信息）"""
    conn = _connect_readonly(db_path)
    deadline =time.monotonic() + timeout_seconds

    def _timeout_handler() -> int:
        #返回非0值将中断SQlite查询
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_timeout_handler, 1000)
    try:
        df = pd.read_sql_query(sql, conn)
        return True, df
    except Exception as e:
        if "interrupted" in str(e):
            return False, f"查询执行超过{timeout_seconds}秒，已被终止"
        return False, str(e)
    finally:
        conn.close()

        
def get_tables_info(db_path: str) -> list[dict]:
    """返回所有表的字段列表与数据行数，供后端接口和前端侧边栏展示"""
    conn = _connect_readonly(db_path)
    cur = conn.cursor()
    try:
        table_names = [
            row[0] for row in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'" 
            ).fetchall()
        ]
        tables: list[dict] = []
        for table in table_names:
            cols = cur.execute(f"PRAGMA table_info('{table}')").fetchall()
            row_count = cur.execute(f"SELECT COUNT (*) FROM '{table}'").fetchall()[0]
            tables.append(
                {
                    "table_name": table,
                    "row_count": row_count,
                    "columns": [
                        {
                            "name": c[1],
                            "type": c[2],
                            "primary_key": bool(c[5]),
                        }
                        for c in cols
                    ]
                }
            )
        return tables
    finally:
        conn.close()
