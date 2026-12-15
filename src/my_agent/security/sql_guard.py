import re
import sqlglot
from sqlglot import exp

#禁止出现的危险AST节点类型
FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Command
)

def strip_markdown_sql(raw_sql: str) -> str:
    """去掉模型可能附带的```sql ...```代码块标记"""
    cleaned = raw_sql.strip()
    cleaned = re.sub(r"^```(?:sql)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()

def validate_and_rewrite_sql(raw_sql: str, default_limit: int = 100) -> tuple[bool, str]:
    """
    校验SQL安全性并在缺失LIMIT时自动追加
    返回：（是否安全，安全改写后的SQL或错误提示）
    """
    sql = strip_markdown_sql(raw_sql)
    if not sql:
        return False,"生成的SQL为空"

    try:
        statements = sqlglot.parse(sql, read="sqlite")
    except sqlglot.errors.ParseError as e:
        return False,f"SQL语法解析失败：{e}"

    #禁止分号拼接多条语句（防注入）
    if len(statements) != 1 or statements[0] is None:
        return False,"安全拦截: 仅允许执行单条SQL查询语句"

    ast = statements[0]

    #顶层必须是只读查询（SELECT或UNION）
    if not isinstance(ast, (exp.Select, exp.Union)):
        return False,f"安全拦截:仅允许SELECT查询，禁止{type(ast).__name__}操作"

    #递归遍历AST，防止子查询或CTE中夹带危险操作
    for node in ast.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return False,f"安全拦截:检测到高危操作节点{type(node).__name__}"

    #自动追加LIMIT防止全表扫描撑爆内存
    if isinstance(ast, exp.Select) and ast.args.get("limit") is None:
        ast = ast.limit(default_limit)

    return True, ast.sql(dialect="sqlite")