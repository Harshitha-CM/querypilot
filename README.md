# 🧭 QueryPilot: a self-correcting, sandboxed data-analyst agent

[![tests](https://github.com/Harshitha-CM/querypilot/actions/workflows/tests.yml/badge.svg)](https://github.com/Harshitha-CM/querypilot/actions/workflows/tests.yml)

Ask a question in plain English. QueryPilot **writes SQL, runs it in a read-only sandbox, reads its own errors, retries, and answers using only the data it got back**, then charts it. Every step is logged, and a 50-question benchmark measures how often it is actually right.

![QueryPilot recovering from a SQL error](docs/demo.png)
*Recorded demo: the agent's first query has a typo; DuckDB's real error is fed back and the second query succeeds.*

## Why this project

Text-to-SQL demos are easy; **trustworthy** ones are not. This repo focuses on the parts that matter in production: safe execution, bounded autonomy, and honest measurement.

```mermaid
flowchart LR
    Q[Question] --> A[Agent loop<br/>max 8 steps · stops after 3 consecutive SQL errors]
    A -- get_schema --> S[(Schema + business definitions)]
    A -- run_sql --> G{SQL guard<br/>sqlglot AST}
    G -- rejected --> A
    G -- ok --> D[(DuckDB sandbox<br/>no file/network access · config locked<br/>row cap · timeout)]
    D -- rows or ERROR text --> A
    A -- make_chart --> C[Chart]
    A --> R[Answer grounded in query results]
    A -. every step .-> L[Trace log]
```

### Defense in depth (all covered by tests)

| Layer | What it does |
|---|---|
| **1. Static SQL guard** (`guard.py`) | Parses with sqlglot; allows exactly one `SELECT`/`WITH` statement. Rejects DDL/DML, `COPY`, `ATTACH`, `SET`, `PRAGMA`, multi-statements, `read_*`/`glob`/system functions, and URL/file literals. |
| **2. Hardened database** (`sandbox.py`) | `enable_external_access=false` and `lock_configuration=true` are set *after* loading data, so even a query that slipped past layer 1 cannot read files or change settings. Tests bypass the guard to prove this layer on its own. |
| **3. Resource limits** | Result capped at 10,000 rows; 10 s timeout that interrupts the running query (tested with a runaway cross join). |
| **4. Bounded agent** | 8-step limit; aborts with an honest message after 3 consecutive SQL errors instead of guessing. |

## The benchmark

`querypilot/questions.py` holds **50 questions** (15 easy, 20 medium, 15 hard: joins, business definitions, window functions, CTEs) with reference SQL over a seeded synthetic shop database. Expected answers are *computed* from the gold SQL, not typed in.

**Scoring = execution accuracy.** The result of the last *successful* query is compared to the gold result: row counts must match and every gold value must appear (floats within 0.5%, case-insensitive text), while column names, column order and extra columns are ignored. Row pairing is checked, so a swapped category↔revenue mapping fails.

Three modes isolate what each ingredient contributes:

| Mode | What runs |
|---|---|
| `oneshot` | Schema in the prompt, **one** attempt, no tools, no retry (baseline) |
| `agent` | Full loop: schema tool, SQL tool, error feedback, retries |
| `gold` | Reference SQL fed through the same scorer: must be 100% (CI-enforced), which validates the harness itself |

```bash
export ANTHROPIC_API_KEY=...
python -m querypilot.benchmark --mode oneshot   # baseline
python -m querypilot.benchmark --mode agent     # the agent
```
Outputs `results/<mode>.json` (per-question rows) and `results/<mode>.md` (summary table).

### Results

> **Not yet run with a live model.** The numbers below are intentionally empty; they are filled in only from real runs of the commands above.

| mode | model | n | accuracy | easy | medium | hard | recovery after SQL error | avg SQL attempts | median latency | $/question |
|---|---|---|---|---|---|---|---|---|---|---|
| gold (harness check) | - | 50 | 100.0% | 100.0% | 100.0% | 100.0% | n/a | 1 | 0.0s | n/a |
| oneshot | | | | | | | | | | |
| agent | | | | | | | | | | |

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest -q                      # 39 tests, no API key needed
streamlit run app.py           # works without a key in "Recorded demo" mode
```
With `ANTHROPIC_API_KEY` set the UI also offers the **Live agent** (12 questions per session cap). Model via `QP_MODEL`.

## Honest limitations

- **Synthetic data.** A seeded generator creates 400 customers and 6,000 orders; there is no real customer data. Business rules (revenue counts only completed orders, etc.) are given to the agent as definitions, and the benchmark relies on them.
- **The recorded demo is scripted.** Its SQL was written by hand and replayed through the *real* loop, guard and database; the UI labels it as such. Only "Live agent" mode calls a model.
- **Scoring looks at the last successful query**, not the prose answer. An agent that runs a correct query but then misstates it would still score as correct; checking the final text is future work.
- Execution accuracy rewards getting the right rows, not good explanations. Ties in ranked questions were checked to be absent for this dataset.
- Built for a read-only analytics database. Do not point it at a production OLTP system without reviewing the guard for your engine.

## Layout

```
querypilot/  data.py (seeded dataset)  guard.py  sandbox.py  agent.py  llm.py  demo.py  questions.py  benchmark.py
app.py       Streamlit UI              tests/    39 tests              docs/demo.png
```
