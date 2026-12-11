"""Streamlit UI:  streamlit run app.py"""
import os
import pandas as pd
import streamlit as st
from querypilot.agent import Agent, Step
from querypilot.demo import DEMO_QUESTION, demo_llm
from querypilot.llm import AnthropicLLM, cost_usd
from querypilot.questions import QUESTIONS
from querypilot.sandbox import Sandbox

st.set_page_config(page_title="QueryPilot", page_icon="🧭", layout="wide")
MAX_Q_PER_SESSION = 12


@st.cache_resource
def get_sandbox() -> Sandbox:
    return Sandbox()


def _secret_names() -> list[str]:
    try:
        return [str(k) for k in st.secrets.keys()]  # names only, never values
    except Exception:  # no secrets configured
        return []


def api_key() -> str | None:
    """Look in the environment, then top-level secrets, then one level of [sections] (a common paste mistake)."""
    if os.getenv("ANTHROPIC_API_KEY"):
        return os.getenv("ANTHROPIC_API_KEY")
    try:
        for k in st.secrets.keys():
            v = st.secrets[k]
            if str(k).upper() == "ANTHROPIC_API_KEY" and isinstance(v, str) and v.strip():
                return v.strip()
            if hasattr(v, "keys"):
                for k2 in v.keys():
                    if str(k2).upper() == "ANTHROPIC_API_KEY" and str(v[k2]).strip():
                        return str(v[k2]).strip()
    except Exception:
        pass
    return None


sb = get_sandbox()
st.title("🧭 QueryPilot")
st.caption("A self-correcting data-analyst agent. It writes SQL, runs it in a read-only sandbox, reads its own errors, retries, and answers with evidence.")

key = api_key()
with st.sidebar:
    mode = st.radio("Mode", ["Live agent", "Recorded demo"] if key else ["Recorded demo"],
                    help="Recorded demo replays a scripted model through the real agent loop and sandbox: no API call, no key.")
    if not key:
        st.info("No API key found, so only the recorded demo is available. Add ANTHROPIC_API_KEY in the app's Secrets (or as an environment variable) to enable the live agent.")
        names = _secret_names()
        st.caption("Secret names this app can see: " + (", ".join(names) if names else "none") + " (values are never shown).")
    with st.expander("Database schema"):
        st.code(sb.schema_text(), language="text")
    st.caption("Synthetic e-commerce data (400 customers, 6,000 orders). Not real customer data.")

samples = [q["question"] for q in QUESTIONS if q["id"] in (16, 17, 25, 36, 38, 41)]
if "asked" not in st.session_state:
    st.session_state.asked = 0
if mode == "Recorded demo":
    question = st.text_input("Question (fixed in demo mode)", DEMO_QUESTION, disabled=True)
else:
    st.write("Try one:")
    cols = st.columns(3)
    for i, s in enumerate(samples):
        if cols[i % 3].button(s, key=f"s{i}", use_container_width=True):
            st.session_state.q = s
    question = st.text_input("Ask a question about the data", key="q")

go = st.button("Run agent", type="primary", disabled=not question.strip())
if go and mode == "Live agent" and st.session_state.asked >= MAX_Q_PER_SESSION:
    st.warning("Session question limit reached. This keeps the public demo affordable; please reload or run it locally.")
elif go:
    llm = demo_llm() if mode == "Recorded demo" else AnthropicLLM(client=__import__("anthropic").Anthropic(api_key=key))
    st.session_state.asked += mode == "Live agent"
    if mode == "Recorded demo":
        st.caption("🎬 Recorded demo: the SQL below was scripted by hand, but it runs through the real agent loop, guard and database.")

    def show(step: Step) -> None:
        if step.kind == "text":
            st.markdown(f"💭 {step.output}")
        elif step.name == "run_sql":
            st.markdown("**`run_sql`**" + (" ❌" if step.error else " ✅"))
            st.code(step.input.get("sql", ""), language="sql")
            (st.error if step.error else st.text)(step.output[:600])
        else:
            st.markdown(f"**`{step.name}`** {'❌' if step.error else '✅'} {step.input if step.input else ''}")

    with st.status("Agent working…", expanded=True) as status:
        tr = Agent(llm, sb).run(question, on_step=show)
        status.update(label=f"Done in {tr.latency_s:.1f}s · {tr.sql_attempts} SQL attempt(s) · {tr.sql_errors} error(s) self-corrected" if tr.recovered
                      else f"Done in {tr.latency_s:.1f}s · {tr.sql_attempts} SQL attempt(s)", state="error" if tr.aborted else "complete", expanded=True)

    st.subheader("Answer")
    (st.warning if tr.aborted else st.success)(tr.answer)
    if tr.last_result and tr.last_result.rows:
        df = pd.DataFrame(tr.last_result.rows, columns=tr.last_result.columns).round(2)
        if tr.chart:
            st.caption(tr.chart.get("title", ""))
            plot = df.set_index(tr.chart["x"])[tr.chart["y"]]
            (st.line_chart if tr.chart["type"] == "line" else st.bar_chart)(plot)
        st.dataframe(df, use_container_width=True, hide_index=True)
    m = st.columns(4)
    m[0].metric("SQL attempts", tr.sql_attempts); m[1].metric("Errors self-corrected", tr.sql_errors if tr.recovered else 0)
    live = mode == "Live agent"
    m[2].metric("Tokens", tr.input_tokens + tr.output_tokens if live else "n/a (demo)")
    m[3].metric("Latency", f"{tr.latency_s:.1f}s" if live else "n/a (demo)")
