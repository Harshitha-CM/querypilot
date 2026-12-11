import duckdb
import pytest
from querypilot.agent import Agent
from querypilot.benchmark import results_match, run_benchmark, run_oneshot, summarize
from querypilot.demo import DEMO_QUESTION, demo_llm
from querypilot.guard import SQLRejected, validate
from querypilot.llm import LLMResponse, ScriptedLLM, text, tool_call
from querypilot.questions import QUESTIONS
from querypilot.sandbox import QueryResult, Sandbox, SQLError


@pytest.fixture(scope="module")
def sb():
    return Sandbox()


def qr(cols, rows):
    return QueryResult(cols, rows)


# ---------------- security ----------------
@pytest.mark.parametrize("sql", [
    "DROP TABLE orders", "DELETE FROM orders", "INSERT INTO orders VALUES (1,1,DATE '2024-01-01','x','web')",
    "UPDATE orders SET status='x'", "CREATE TABLE t AS SELECT 1", "ALTER TABLE orders ADD COLUMN x INT",
    "COPY orders TO '/tmp/x.csv'", "ATTACH '/tmp/a.db'", "SET enable_external_access=true", "PRAGMA database_list",
    "SELECT 1; DROP TABLE orders", "SELECT * FROM read_csv('/etc/passwd')", "SELECT * FROM read_parquet('x.parquet')",
    "SELECT * FROM glob('/*')", "SELECT * FROM 'https://evil.example/x.csv'", "SELECT current_setting('home_directory')", "",
])
def test_guard_blocks_unsafe_sql(sql):
    with pytest.raises(SQLRejected):
        validate(sql)


@pytest.mark.parametrize("sql", [
    "SELECT 1", "select count(*) from orders;", "WITH a AS (SELECT 1 x) SELECT * FROM a",
    "SELECT a FROM (SELECT 1 a) UNION SELECT 2",
])
def test_guard_allows_read_only_queries(sql):
    assert validate(sql)


def test_database_itself_is_hardened_even_if_guard_is_bypassed(sb):
    """Layer 2: with the guard skipped, DuckDB still refuses file access and config changes."""
    for stmt in ("SELECT * FROM read_csv('/etc/passwd')", "SET enable_external_access = true", "COPY orders TO '/tmp/leak.csv'"):
        with pytest.raises(duckdb.Error):
            sb.con.cursor().execute(stmt)


def test_row_cap_and_errors_are_reported(sb):
    r = sb.run("SELECT * FROM range(100)", max_rows=10)
    assert len(r.rows) == 10 and r.truncated
    with pytest.raises(SQLError, match="not found"):
        sb.run("SELECT nope FROM orders")


def test_timeout_interrupts_runaway_query(sb):
    with pytest.raises(SQLError, match="timed out"):
        sb.run("SELECT SUM(hash(a.order_id + b.order_id + c.order_id)) FROM order_items a, order_items b, order_items c", timeout_s=0.5)
    assert sb.run("SELECT 1").rows == [(1,)]  # sandbox still usable afterwards


# ---------------- agent loop ----------------
GOOD = "SELECT COUNT(*) AS n FROM customers"


def test_agent_recovers_from_sql_error_and_charts(sb):
    tr = Agent(demo_llm(), sb).run(DEMO_QUESTION)
    assert tr.sql_attempts == 2 and tr.sql_errors == 1 and tr.recovered and not tr.aborted
    assert tr.chart == {"type": "bar", "x": "category", "y": "gross_profit", "title": "Gross profit by category"}
    assert tr.last_result.columns == ["category", "gross_profit"] and tr.answer


def test_error_text_is_fed_back_to_the_model(sb):
    llm = ScriptedLLM([[tool_call("1", "run_sql", sql="SELECT nope FROM orders")], [text("done")]])
    Agent(llm, sb).run("q")
    fed_back = llm.seen[1][2]["content"][0]  # [user question, assistant tool call, user tool result]
    assert fed_back["is_error"] and "nope" in fed_back["content"] and fed_back["tool_use_id"] == "1"


def test_agent_gives_up_after_three_consecutive_sql_errors(sb):
    bad = [tool_call(str(i), "run_sql", sql="SELECT nope FROM orders") for i in range(5)]
    tr = Agent(ScriptedLLM([[b] for b in bad]), sb).run("q")
    assert tr.aborted and tr.sql_errors == 3 and "won't guess" in tr.answer


def test_successful_query_resets_the_error_streak(sb):
    s = [[tool_call("1", "run_sql", sql="SELECT nope")], [tool_call("2", "run_sql", sql="SELECT nope")],
         [tool_call("3", "run_sql", sql=GOOD)], [tool_call("4", "run_sql", sql="SELECT nope")], [text("ok")]]
    tr = Agent(ScriptedLLM(s), sb).run("q")
    assert not tr.aborted and tr.answer == "ok"


def test_step_limit_stops_a_looping_agent(sb):
    loop = [[tool_call(str(i), "run_sql", sql=GOOD)] for i in range(20)]
    tr = Agent(ScriptedLLM(loop), sb, max_steps=4).run("q")
    assert tr.aborted and tr.sql_attempts == 4


def test_unsafe_sql_from_the_model_is_rejected_not_executed(sb):
    tr = Agent(ScriptedLLM([[tool_call("1", "run_sql", sql="DROP TABLE orders")], [text("sorry")]]), sb).run("q")
    assert tr.steps[0].error and "read-only" in tr.steps[0].output
    assert sb.run("SELECT COUNT(*) FROM orders").rows == [(6000,)]


def test_chart_requires_real_columns(sb):
    s = [[tool_call("1", "make_chart", chart_type="bar", x="a", y="b")],
         [tool_call("2", "run_sql", sql="SELECT 1 AS a, 2 AS b")], [tool_call("3", "make_chart", chart_type="line", x="zzz", y="b")],
         [tool_call("4", "make_chart", chart_type="line", x="a", y="b")], [text("ok")]]
    tr = Agent(ScriptedLLM(s), sb).run("q")
    assert [st.error for st in tr.steps if st.name == "make_chart"] == [True, True, False] and tr.chart["x"] == "a"


# ---------------- benchmark & scorer ----------------
def test_benchmark_has_50_unique_questions_across_levels():
    assert len(QUESTIONS) == 50 and len({q["question"] for q in QUESTIONS}) == 50
    assert {q["level"] for q in QUESTIONS} == {"easy", "medium", "hard"}


def test_every_gold_query_runs_and_returns_rows(sb):
    for q in QUESTIONS:
        assert sb.run(q["gold_sql"]).rows, q["id"]


def test_gold_mode_scores_100_percent(sb):
    s = summarize(run_benchmark("gold", sb))
    assert s["accuracy_pct"] == 100.0 and s["n"] == 50


def test_scorer_ignores_cosmetics_but_not_values():
    gold = qr(["cat", "rev"], [("A", 100.0), ("B", 50.0)])
    assert results_match(gold, qr(["x", "y"], [("B", 50.0), ("A", 100.0)]))                      # row order, names
    assert results_match(gold, qr(["rev", "extra", "cat"], [(100.004, 1, "a"), (50.0, 2, "B")]))   # col order, extra col, case, tolerance
    assert not results_match(gold, qr(["cat", "rev"], [("A", 50.0), ("B", 100.0)]))                # swapped pairing
    assert not results_match(gold, qr(["cat", "rev"], [("A", 100.0)]))                             # missing row
    assert not results_match(gold, qr(["cat", "rev"], [("A", 100.0), ("B", 60.0)]))                # wrong value
    assert not results_match(gold, None)
    assert results_match(qr(["n"], [(5,)]), qr(["n"], [(5.0,)])) and not results_match(qr(["n"], [(5,)]), qr(["n"], [(6,)]))


def test_oneshot_baseline_has_no_retry(sb):
    class L:
        def complete(self, system, messages, tools=None, max_tokens=0):
            return LLMResponse([{"type": "text", "text": "```sql\nSELECT nope FROM orders\n```"}], 10, 5)
    tr = run_oneshot(L(), sb, "q")
    assert tr.sql_attempts == 1 and tr.sql_errors == 1 and tr.last_result is None


def test_wrong_answers_are_scored_wrong(sb):
    class Wrong:
        def complete(self, system, messages, tools=None, max_tokens=0):
            return LLMResponse([{"type": "text", "text": "```sql\nSELECT 12345\n```"}], 10, 5)
    rows = run_benchmark("oneshot", sb, Wrong(), QUESTIONS[:5])
    assert summarize(rows)["accuracy_pct"] == 0.0


def test_streamlit_demo_mode_smoke():
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    import os
    os.environ.pop("ANTHROPIC_API_KEY", None)
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app.py"), default_timeout=30).run()
    assert not at.exception
    [b for b in at.button if b.label == "Run agent"][0].click().run()
    assert not at.exception
    assert any(m.label == "SQL attempts" and m.value == "2" for m in at.metric)


def test_demo_answer_matches_the_database(sb):
    tr = Agent(demo_llm(), sb).run(DEMO_QUESTION)
    ranked = dict(tr.last_result.rows)
    top = max(ranked, key=ranked.get)
    assert top == "Electronics" and "Electronics earned the highest" in tr.answer
    for cat, approx in {"Electronics": "496.9K", "Home": "250.5K", "Sports": "178.5K", "Apparel": "104.2K", "Beauty": "89.5K"}.items():
        assert f"{ranked[cat] / 1000:.1f}K" == approx and approx in tr.answer
    assert tr.input_tokens == 0  # demo never reports fake token counts
