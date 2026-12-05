"""Chat page for the census chatbot: type a question, get an answer from the downloaded tables.

    streamlit run chatbot/app.py

Needs Gemini access in .env (Vertex AI or GEMINI_API_KEY) and at least one downloaded topic (README, Step 5).
Set CENSUS_OUTPUTS to read data from another folder (the tests do this).
"""
import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # `streamlit run` puts only chatbot/ on the path
from chatbot import census_chat as cc  # noqa: E402
from chatbot import chart  # noqa: E402

OUTPUTS = Path(os.getenv("CENSUS_OUTPUTS", cc.ROOT / "outputs"))
EXAMPLES = [
    "What is the total population of Lawrence?",
    "Which 3 census tracts have the highest percentage of non-citizens?",
    "How many Spanish speakers aged 65 and over speak English less than very well?",
    "What is the unemployment rate?",
    "Chart the 5 census tracts with the highest poverty rate",
]
TABLE_COLS = {"NAME": "Area", "label": "Census variable", "value": "Value", "pct": "%"}

st.set_page_config(page_title="Ask the Census", page_icon="💬", layout="centered")
st.title("Ask the Census")
st.caption("Plain-English questions about American Community Survey 5-year estimates. "
           "Every number comes from an exact query over the downloaded Census tables.")

cities = sorted(d.name for d in OUTPUTS.iterdir()
                if d.is_dir() and d.name not in ("cache", "codebooks")) if OUTPUTS.is_dir() else []
if not cities:
    st.info("No Census data has been downloaded yet. From the project folder, run for example:\n\n"
            "```\npython main.py --city lawrence --topic demographics --year 2022 --geo all\n```")
    st.stop()

with st.sidebar:
    city = st.selectbox("City", cities, index=cities.index("lawrence") if "lawrence" in cities else 0)
    years = sorted({y.name for t in (OUTPUTS / city).iterdir() if t.is_dir()
                    for y in t.iterdir() if y.is_dir() and y.name.isdigit()}, reverse=True)
    year = int(st.selectbox("Year", years)) if years else 2022
    topics = sorted(cc.downloaded_topics(city, year, OUTPUTS))
    if not topics:
        st.warning(f"No finished downloads for {city} {year}.")
        st.stop()
    topic = st.selectbox("Start with topic", topics,
                         index=topics.index("demographics") if "demographics" in topics else 0,
                         help="A question outside this topic is answered from another downloaded topic "
                              "when one covers it.")
    st.caption("Downloaded: " + ", ".join(topics))
    if st.button("Clear conversation"):
        st.session_state.messages = []


def dark_theme() -> bool:
    try:
        return st.context.theme.type == "dark"
    except Exception:  # no browser session (tests) or an older Streamlit: draw the light version
        return False


@st.cache_data
def universes(topic: str, year: int) -> dict:
    """table -> universe, so a chart of shares can say what they are shares of."""
    dataset = pd.read_csv(OUTPUTS / "codebooks" / f"{topic}_codebook.csv", nrows=1)["dataset"].iloc[0]
    return cc.table_universes(OUTPUTS, dataset, year)


def show(msg: dict, i: int) -> None:
    # Escape $ so "$53,977 and $1,502" isn't read as a math formula, and break image/link syntax so a
    # question can't make the page fetch an outside image (the model may echo "![x](https://...)").
    st.markdown(msg["content"].replace("$", r"\$").replace("![", r"!\[").replace("](", r"]\("))
    r = msg.get("details")
    if r and msg.get("chart") and r.get("data") is not None:  # a declined answer has no rows to draw
        fig, note = chart.build(r.get("data"), r["filters"], dark=dark_theme(),
                                universes=universes(r["topic"], msg.get("year", 2022)))
        if fig is not None:
            st.plotly_chart(fig, key=f"chart{i}", theme=None, config={"displayModeBar": False})
        note = " ".join(n for n in (msg.get("form_note", ""), note) if n)
        if note:
            st.caption(note)
    if r:
        with st.expander("How this was answered"):
            st.caption(f"Topic: {r['topic']} · {r['rows']} row(s)")
            data = r.get("data")
            if data is not None and len(data):
                st.dataframe(data[[c for c in TABLE_COLS if c in data]].rename(columns=TABLE_COLS),
                             hide_index=True, width="stretch")
            st.json(r["filters"], expanded=False)


messages = st.session_state.setdefault("messages", [])
for i, m in enumerate(messages):
    with st.chat_message(m["role"]):
        show(m, i)

question = st.chat_input("Ask about population, language, income, housing…")
if not messages and not question:
    st.write("Try one of these:")
    for i, ex in enumerate(EXAMPLES):
        if st.button(ex, key=f"example{i}"):
            question = ex

if question:
    messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        show(messages[-1], len(messages) - 1)
    with st.chat_message("assistant"):
        with st.spinner("Looking it up…"):
            try:
                if "llm" not in st.session_state:
                    st.session_state.llm = cc.gemini()
                wants = chart.wants_chart(question)
                r = cc.ask(question, city=city, topic=topic, year=year,
                           llm=st.session_state.llm, outputs=OUTPUTS, charted=wants)
                reply = {"role": "assistant", "content": r["answer"], "details": r,
                         "chart": wants, "form_note": chart.form_note(question),
                         "year": year}
            except cc.GeminiUnavailable as e:
                reply = {"role": "assistant", "content": f"Sorry, no answer: {e}"}
        show(reply, len(messages))
    messages.append(reply)
