"""Benchmark runner.   python -m querypilot.benchmark --mode agent|oneshot|gold [--limit N] [--model M]

Scoring = execution accuracy: the result of the LAST SUCCESSFUL query the system ran is compared with the gold result.
Column names, column order and extra columns are ignored; row count and every gold value must match (floats within 0.5%).
"""
from __future__ import annotations
import argparse
import datetime as dt
import json
import math
import re
import statistics
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from .agent import Agent, Trace
from .llm import AnthropicLLM, cost_usd
from .questions import QUESTIONS
from .sandbox import QueryResult, Sandbox, SQLError, SQLRejected


# ---------- scoring ----------
def _norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()[:10]
    return str(v).strip().lower()


def _key(v):
    return (0, 0.0, "") if v is None else (1, round(v, 2), "") if isinstance(v, float) else (2, 0.0, v)


def _eq(a, b) -> bool:
    if a is None or b is None:
        return a is b
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=0.005, abs_tol=0.01)
    return a == b


def results_match(gold: QueryResult, got: QueryResult | None) -> bool:
    if got is None or len(gold.rows) != len(got.rows):
        return False
    g = [[_norm(v) for v in col] for col in zip(*gold.rows)] if gold.rows else []
    h = [[_norm(v) for v in col] for col in zip(*got.rows)] if got.rows else []
    used: set[int] = set()
    mapping: list[int] = []
    for gc in g:  # map every gold column to a distinct agent column holding the same values
        gs = sorted(gc, key=_key)
        for j, hc in enumerate(h):
            if j in used:
                continue
            if all(_eq(a, b) for a, b in zip(gs, sorted(hc, key=_key))):
                used.add(j); mapping.append(j); break
        else:
            return False
    # columns match individually; now require the ROWS to line up (e.g. category <-> revenue pairing)
    grow = sorted(([_norm(v) for v in r] for r in gold.rows), key=lambda r: [_key(x) for x in r])
    hrow = sorted(([_norm(r[j]) for j in mapping] for r in got.rows), key=lambda r: [_key(x) for x in r])
    return all(all(_eq(a, b) for a, b in zip(x, y)) for x, y in zip(grow, hrow))


# ---------- systems under test ----------
ONESHOT_SYSTEM = ("You are a data analyst. Write ONE DuckDB SQL query that answers the question, using the schema below. "
                  "Reply with only the query in a ```sql fenced block.\n\n{schema}")


def run_oneshot(llm, sb: Sandbox, question: str) -> Trace:
    """Baseline: schema in the prompt, a single attempt, no tools, no retry."""
    tr, t0 = Trace(question), time.perf_counter()
    r = llm.complete(ONESHOT_SYSTEM.format(schema=sb.schema_text()), [{"role": "user", "content": question}], None, 800)
    tr.input_tokens, tr.output_tokens = r.input_tokens, r.output_tokens
    txt = "".join(b.get("text", "") for b in r.content)
    m = re.search(r"```(?:sql)?\s*(.*?)```", txt, re.S)
    sql = (m.group(1) if m else txt).strip()
    tr.sql_attempts = 1
    try:
        tr.last_result = sb.run(sql)
    except (SQLError, SQLRejected):
        tr.sql_errors = 1
    tr.latency_s = time.perf_counter() - t0
    return tr


def run_gold(sb: Sandbox, q: dict) -> Trace:
    tr = Trace(q["question"])
    tr.sql_attempts, tr.last_result = 1, sb.run(q["gold_sql"])
    return tr


# ---------- harness ----------
@dataclass
class Row:
    id: int
    level: str
    question: str
    correct: bool
    sql_attempts: int
    sql_errors: int
    recovered: bool
    aborted: bool
    steps: int
    input_tokens: int
    output_tokens: int
    latency_s: float
    cost_usd: float


def run_benchmark(mode: str, sb: Sandbox, llm=None, questions=None, progress=None) -> list[Row]:
    rows: list[Row] = []
    for q in questions or QUESTIONS:
        gold = sb.run(q["gold_sql"])
        if mode == "gold":
            tr = run_gold(sb, q)
        elif mode == "oneshot":
            tr = run_oneshot(llm, sb, q["question"])
        else:
            tr = Agent(llm, sb).run(q["question"])
        ok = results_match(gold, tr.last_result)
        rows.append(Row(q["id"], q["level"], q["question"], ok, tr.sql_attempts, tr.sql_errors, tr.recovered, tr.aborted,
                        sum(1 for s in tr.steps if s.kind == "tool"), tr.input_tokens, tr.output_tokens, round(tr.latency_s, 2),
                        cost_usd(tr.input_tokens, tr.output_tokens)))
        if progress:
            progress(rows[-1])
    return rows


def summarize(rows: list[Row]) -> dict:
    def acc(rs): return round(100 * sum(r.correct for r in rs) / len(rs), 1) if rs else None
    had_err = [r for r in rows if r.sql_errors > 0]
    return {
        "n": len(rows), "accuracy_pct": acc(rows),
        "accuracy_by_level": {lv: acc([r for r in rows if r.level == lv]) for lv in ("easy", "medium", "hard")},
        "questions_with_sql_error": len(had_err),
        "recovery_rate_pct": acc(had_err) if had_err else None,   # of questions that hit an error, % still answered correctly
        "avg_sql_attempts": round(statistics.mean(r.sql_attempts for r in rows), 2) if rows else None,
        "avg_tool_steps": round(statistics.mean(r.steps for r in rows), 2) if rows else None,
        "median_latency_s": round(statistics.median(r.latency_s for r in rows), 2) if rows else None,
        "total_tokens": sum(r.input_tokens + r.output_tokens for r in rows),
        "cost_usd_per_question": round(sum(r.cost_usd for r in rows) / len(rows), 5) if rows and any(r.cost_usd for r in rows) else None,
    }


def report_md(mode: str, model: str, s: dict) -> str:
    bl = s["accuracy_by_level"]
    return (f"| mode | model | n | accuracy | easy | medium | hard | recovery after SQL error | avg SQL attempts | median latency | $/question |\n|---|---|---|---|---|---|---|---|---|---|---|\n"
            f"| {mode} | {model} | {s['n']} | **{s['accuracy_pct']}%** | {bl['easy']}% | {bl['medium']}% | {bl['hard']}% | "
            f"{s['recovery_rate_pct'] if s['recovery_rate_pct'] is not None else 'n/a'}{'%' if s['recovery_rate_pct'] is not None else ''} "
            f"({s['questions_with_sql_error']} q) | {s['avg_sql_attempts']} | {s['median_latency_s']}s | {s['cost_usd_per_question'] if s['cost_usd_per_question'] is not None else 'n/a'} |\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["agent", "oneshot", "gold"], default="agent")
    ap.add_argument("--model", default=None); ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    sb, llm = Sandbox(), (None if a.mode == "gold" else AnthropicLLM(a.model))
    model = "-" if llm is None else llm.model
    qs = QUESTIONS[: a.limit] if a.limit else QUESTIONS
    rows = run_benchmark(a.mode, sb, llm, qs, lambda r: print(f"{'✓' if r.correct else '✗'} #{r.id:<2} [{r.level}] {r.question[:70]}  (attempts={r.sql_attempts}, errors={r.sql_errors})"))
    s = summarize(rows)
    out = Path(a.out); out.mkdir(exist_ok=True)
    (out / f"{a.mode}.json").write_text(json.dumps({"model": model, "summary": s, "rows": [asdict(r) for r in rows]}, indent=2))
    (out / f"{a.mode}.md").write_text(report_md(a.mode, model, s))
    print("\n" + report_md(a.mode, model, s))


if __name__ == "__main__":
    main()
