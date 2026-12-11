"""SQL safety guard. Defense in depth: (1) static analysis here, (2) DuckDB external access disabled and
configuration locked in sandbox.py, (3) row limit and timeout. Anything that is not one read-only query is rejected."""
from __future__ import annotations
import sqlglot
from sqlglot import exp


class SQLRejected(Exception):
    """The query was blocked before execution (message is safe to show to the agent)."""


_BLOCKED_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Merge, exp.Command,
                  exp.Copy, exp.Attach, exp.Detach, exp.Use, exp.Set, exp.Pragma, exp.Transaction, exp.Commit,
                  exp.Rollback, exp.TruncateTable, exp.Grant, exp.LoadData)
_BLOCKED_FUNCS_PREFIX = ("read_", "write_", "glob", "parquet_", "csv_", "json_scan", "sniff_csv", "duckdb_", "pragma_",
                         "iceberg_", "delta_scan", "http", "load_", "install_", "query_table", "current_setting")
_ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery, exp.With)


def validate(sql: str) -> str:
    """Return the cleaned single SELECT statement or raise SQLRejected."""
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        raise SQLRejected("Empty query.")
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except sqlglot.errors.ParseError as e:
        raise SQLRejected(f"SQL syntax error: {str(e).splitlines()[0]}") from None
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SQLRejected("Only a single SQL statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, _ALLOWED_ROOTS):
        raise SQLRejected(f"Only read-only SELECT queries are allowed (got {type(tree).__name__}).")
    for node in tree.walk():
        if isinstance(node, _BLOCKED_NODES):
            raise SQLRejected(f"Statement type {type(node).__name__} is not allowed: this database is read-only.")
        name = None
        if isinstance(node, exp.Anonymous):
            name = str(node.name).lower()
        elif isinstance(node, exp.Func) and hasattr(node, "sql_name"):
            name = str(node.sql_name()).lower()
        if name and name.startswith(_BLOCKED_FUNCS_PREFIX):
            raise SQLRejected(f"Function {name}() is not allowed (no file or system access).")
        if isinstance(node, exp.Table) and isinstance(node.this, (exp.Anonymous, exp.Func)):
            fname = str(getattr(node.this, "name", "")).lower()
            if fname.startswith(_BLOCKED_FUNCS_PREFIX):
                raise SQLRejected(f"Table function {fname}() is not allowed (no file or system access).")
        if isinstance(node, exp.Table) and (node.this and isinstance(node.this, exp.Identifier)) and node.name.startswith(("http", "s3:", "/")):
            raise SQLRejected("External files and URLs are not allowed.")
        if isinstance(node, exp.Literal) and node.is_string and any(node.name.startswith(p) for p in ("http://", "https://", "s3://", "/etc", "/proc", "file:")):
            raise SQLRejected("External files and URLs are not allowed.")
    return sql
