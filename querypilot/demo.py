"""Offline demo: the REAL agent loop and sandbox, driven by a scripted LLM. Shows self-correction without any API key.
The SQL here is written by hand (not by a model); the UI labels it as a recorded demo."""
from __future__ import annotations
from .llm import ScriptedLLM, text, tool_call

DEMO_QUESTION = "Which product category earned the highest gross profit, and how do the categories compare?"

_BAD = "SELECT p.categroy, SUM(oi.quantity * (p.unit_price * (1 - oi.discount) - p.unit_cost)) AS gross_profit FROM orders o JOIN order_items oi USING (order_id) JOIN products p USING (product_id) WHERE o.status = 'completed' GROUP BY 1 ORDER BY 2 DESC"
_GOOD = _BAD.replace("categroy", "category")


def demo_llm() -> ScriptedLLM:
    return ScriptedLLM([
        [text("I'll compute gross profit per category using completed orders only."), tool_call("t1", "run_sql", sql=_BAD)],
        [text("Typo in the column name; fixing it."), tool_call("t2", "run_sql", sql=_GOOD)],
        [tool_call("t3", "make_chart", chart_type="bar", x="category", y="gross_profit", title="Gross profit by category")],
        [text("Electronics earned the highest gross profit at about $496.9K, roughly double Home (about $250.5K), followed by Sports "
              "(about $178.5K), Apparel (about $104.2K) and Beauty (about $89.5K). Gross profit is computed over completed orders only: "
              "quantity × (discounted price − unit cost). My first query failed on a misspelled column; the corrected query ran cleanly.")],
    ])
