"""The agent loop: explore schema -> write SQL -> run in sandbox -> read errors -> self-correct -> answer (+ chart)."""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Callable
from .sandbox import QueryResult, Sandbox, SQLError, SQLRejected

SYSTEM = """You are QueryPilot, a careful data analyst agent with read-only access to a DuckDB database.

Workflow: call get_schema first if you are unsure about tables or columns, write ONE focused query at a time with
run_sql, inspect the result, and then answer. If run_sql returns an ERROR, read it, fix the query and try again.

Rules:
- Use the business definitions from get_schema (e.g. revenue counts only completed orders).
- Base every number in your answer on query results you actually received. Never guess or invent data.
- If the question cannot be answered from this database, say so plainly instead of making something up.
- Use make_chart only when a chart genuinely helps (comparisons or trends over several rows).
- Finish with a short plain-language answer that states the key figures and any assumption you made."""

TOOLS = [
    {"name": "get_schema", "description": "Return all tables, columns, types, row counts, sample rows and the business definitions.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "run_sql", "description": "Run ONE read-only DuckDB SQL query. Returns up to 30 rows (full result is kept for charting) or an ERROR message to learn from.",
     "input_schema": {"type": "object", "properties": {"sql": {"type": "string", "description": "A single SELECT/WITH query"}}, "required": ["sql"]}},
    {"name": "make_chart", "description": "Chart the result of the most recent successful run_sql. x and y must be column names of that result.",
     "input_schema": {"type": "object", "properties": {"chart_type": {"type": "string", "enum": ["bar", "line"]},
                      "x": {"type": "string"}, "y": {"type": "string"}, "title": {"type": "string"}},
                      "required": ["chart_type", "x", "y"]}},
]


@dataclass
class Step:
    kind: str            # "tool" | "text"
    name: str = ""
    input: dict = field(default_factory=dict)
    output: str = ""
    error: bool = False
    ms: float = 0.0


@dataclass
class Trace:
    question: str
    answer: str = ""
    steps: list[Step] = field(default_factory=list)
    last_result: QueryResult | None = None
    chart: dict | None = None
    sql_attempts: int = 0
    sql_errors: int = 0
    aborted: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0

    @property
    def recovered(self) -> bool:
        """True when at least one SQL error happened and a later query still succeeded."""
        errs, ok_after = 0, False
        for s in self.steps:
            if s.kind == "tool" and s.name == "run_sql":
                if s.error:
                    errs += 1
                elif errs:
                    ok_after = True
        return ok_after


class Agent:
    def __init__(self, llm, sandbox: Sandbox, max_steps: int = 8, max_sql_errors: int = 3) -> None:
        self.llm, self.sb, self.max_steps, self.max_sql_errors = llm, sandbox, max_steps, max_sql_errors

    def run(self, question: str, on_step: Callable[[Step], None] | None = None) -> Trace:
        tr = Trace(question)
        t0 = time.perf_counter()
        messages: list[dict] = [{"role": "user", "content": question}]
        emit = lambda s: (tr.steps.append(s), on_step(s) if on_step else None)  # noqa: E731
        consecutive_errors = 0
        for _ in range(self.max_steps):
            resp = self.llm.complete(SYSTEM, messages, TOOLS)
            tr.input_tokens += resp.input_tokens
            tr.output_tokens += resp.output_tokens
            messages.append({"role": "assistant", "content": resp.content})
            calls = [b for b in resp.content if b["type"] == "tool_use"]
            texts = "\n".join(b["text"] for b in resp.content if b["type"] == "text").strip()
            if not calls:
                tr.answer = texts
                break
            if texts:
                emit(Step("text", output=texts))
            results = []
            for c in calls:
                step = self._exec(c, tr)
                emit(step)
                if c["name"] == "run_sql":
                    consecutive_errors = consecutive_errors + 1 if step.error else 0
                results.append({"type": "tool_result", "tool_use_id": c["id"], "content": step.output, "is_error": step.error})
            messages.append({"role": "user", "content": results})
            if consecutive_errors >= self.max_sql_errors:
                tr.aborted = True
                tr.answer = f"I couldn't produce a working query after {self.max_sql_errors} attempts, so I won't guess an answer."
                break
        else:
            tr.aborted = True
            tr.answer = tr.answer or "I ran out of steps before reaching an answer, so I won't guess."
        tr.latency_s = time.perf_counter() - t0
        return tr

    def _exec(self, call: dict, tr: Trace) -> Step:
        name, inp, t0 = call["name"], call.get("input", {}), time.perf_counter()
        err, out = False, ""
        try:
            if name == "get_schema":
                out = self.sb.schema_text()
            elif name == "run_sql":
                tr.sql_attempts += 1
                res = self.sb.run(inp.get("sql", ""))
                tr.last_result, out = res, res.preview()
            elif name == "make_chart":
                res = tr.last_result
                if res is None:
                    raise SQLError("No query result to chart yet. Run a query first.")
                for col in (inp.get("x"), inp.get("y")):
                    if col not in res.columns:
                        raise SQLError(f"Column {col!r} is not in the last result. Available: {res.columns}")
                tr.chart = {"type": inp.get("chart_type", "bar"), "x": inp["x"], "y": inp["y"], "title": inp.get("title", "")}
                out = "Chart created."
            else:
                raise SQLError(f"Unknown tool {name!r}.")
        except (SQLError, SQLRejected) as e:
            err, out = True, f"ERROR: {e}"
            if name == "run_sql":
                tr.sql_errors += 1
        return Step("tool", name, inp, out, err, (time.perf_counter() - t0) * 1000)
