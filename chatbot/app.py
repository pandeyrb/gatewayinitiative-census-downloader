"""Chat page for the census chatbot: type a question, get an answer from the downloaded tables.

    streamlit run chatbot/app.py

Needs Gemini access in .env (Vertex AI or GEMINI_API_KEY) and at least one downloaded topic (README, Step 5).
Set CENSUS_OUTPUTS to read data from another folder (the tests do this).
"""
import os
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # `streamlit run` puts only chatbot/ on the path
from chatbot import census_chat as cc  # noqa: E402

OUTPUTS = Path(os.getenv("CENSUS_OUTPUTS", cc.ROOT / "outputs"))
EXAMPLES = [
    "What is the total population of Lawrence?",
    "Which 3 census tracts have the highest percentage of non-citizens?",
    "How many Spanish speakers aged 65 and over speak English less than very well?",
    "What is the unemployment rate?",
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


def show(msg: dict) -> None:
    # Escape $ so "$53,977 and $1,502" isn't read as a math formula by Markdown.
    st.markdown(msg["content"].replace("$", r"\$"))
    r = msg.get("details")
    if r:
        with st.expander("How this was answered"):
            st.caption(f"Topic: {r['topic']} · {r['rows']} row(s)")
            data = r.get("data")
            if data is not None and len(data):
                st.dataframe(data[[c for c in TABLE_COLS if c in data]].rename(columns=TABLE_COLS),
                             hide_index=True, width="stretch")
            st.json(r["filters"], expanded=False)


messages = st.session_state.setdefault("messages", [])
for m in messages:
    with st.chat_message(m["role"]):
        show(m)

question = st.chat_input("Ask about population, language, income, housing…")
if not messages and not question:
    st.write("Try one of these:")
    for i, ex in enumerate(EXAMPLES):
        if st.button(ex, key=f"example{i}"):
            question = ex

if question:
    messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        show(messages[-1])
    with st.chat_message("assistant"):
        with st.spinner("Looking it up…"):
            try:
                if "llm" not in st.session_state:
                    st.session_state.llm = cc.gemini()
                r = cc.ask(question, city=city, topic=topic, year=year,
                           llm=st.session_state.llm, outputs=OUTPUTS)
                reply = {"role": "assistant", "content": r["answer"], "details": r}
            except cc.GeminiUnavailable as e:
                reply = {"role": "assistant", "content": f"Sorry, no answer: {e}"}
        show(reply)
    messages.append(reply)
