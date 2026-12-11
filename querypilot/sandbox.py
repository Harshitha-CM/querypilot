"""Read-only DuckDB sandbox: guard -> hardened connection -> row limit -> timeout."""
from __future__ import annotations
import threading
import time
from dataclasses import dataclass, field
import duckdb
from . import data
from .guard import SQLRejected, validate

MAX_ROWS = 10_000   # hard cap on rows materialized
TIMEOUT_S = 10.0


class SQLError(Exception):
    """The database rejected or failed the query (message is fed back to the agent so it can self-correct)."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False
    elapsed_ms: float = 0.0
    sql: str = ""

    def preview(self, n: int = 30) -> str:
        head = " | ".join(self.columns)
        body = "\n".join(" | ".join("NULL" if v is None else str(v) for v in r) for r in self.rows[:n])
        more = f"\n… {len(self.rows) - n} more rows not shown" if len(self.rows) > n else ""
        cut = f"\n(result capped at {MAX_ROWS} rows)" if self.truncated else ""
        return f"{head}\n{body}{more}{cut}\n({len(self.rows)} rows)"


class Sandbox:
    def __init__(self, seed: int = data.SEED) -> None:
        self.con = duckdb.connect(":memory:")
        data.load(self.con, seed)
        # Harden AFTER loading: no file/network access, and settings can no longer be changed by queries.
        self.con.execute("SET enable_external_access = false")
        self.con.execute("SET lock_configuration = true")

    def schema_text(self, sample_rows: int = 2) -> str:
        out = []
        for (t,) in self.con.execute("SELECT table_name FROM information_schema.tables ORDER BY 1").fetchall():
            cols = self.con.execute(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position", [t]).fetchall()
            n = self.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            sample = self.con.execute(f"SELECT * FROM {t} LIMIT {sample_rows}").fetchall()
            out.append(f"TABLE {t} ({n} rows)\n  " + ", ".join(f"{c} {ty}" for c, ty in cols) + f"\n  sample: {sample}")
        return "\n".join(out) + "\n\nBusiness definitions:\n" + data.BUSINESS_RULES

    def run(self, sql: str, max_rows: int = MAX_ROWS, timeout_s: float = TIMEOUT_S) -> QueryResult:
        clean = validate(sql)  # raises SQLRejected
        cur = self.con.cursor()
        box: dict = {}

        def work() -> None:
            try:
                t0 = time.perf_counter()
                res = cur.execute(f"SELECT * FROM ({clean}) AS _q LIMIT {max_rows + 1}")
                cols = [d[0] for d in res.description]
                rows = res.fetchall()
                box["r"] = (cols, rows, (time.perf_counter() - t0) * 1000)
            except Exception as e:  # noqa: BLE001
                box["e"] = e

        th = threading.Thread(target=work, daemon=True)
        th.start()
        th.join(timeout_s)
        if th.is_alive():
            self.con.interrupt()
            th.join(2)
            raise SQLError(f"Query timed out after {timeout_s:.0f}s. Simplify it or add filters.")
        if "e" in box:
            raise SQLError(str(box["e"]).split("\n\n")[0].strip())
        cols, rows, ms = box["r"]
        truncated = len(rows) > max_rows
        return QueryResult(cols, [tuple(r) for r in rows[:max_rows]], truncated, ms, clean)


__all__ = ["Sandbox", "QueryResult", "SQLError", "SQLRejected"]
