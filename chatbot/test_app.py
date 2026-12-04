"""Offline tests for the chat page (chatbot/app.py), driven through Streamlit's AppTest.

Synthetic CSVs and a scripted fake model: no network or keys needed.
    python -m chatbot.test_app
"""
import os
import tempfile
from pathlib import Path

from streamlit.testing.v1 import AppTest

from chatbot import census_chat as cc
from chatbot.test_census_chat import POP, make_outputs, scripted

APP = str(Path(__file__).with_name("app.py"))


def run_app(outputs: Path, llm_factory, question: str | None = None, click_example: int | None = None):
    """Run the page with CENSUS_OUTPUTS and cc.gemini swapped for the test, then restore both."""
    old_env, old_gemini = os.environ.get("CENSUS_OUTPUTS"), cc.gemini
    os.environ["CENSUS_OUTPUTS"] = str(outputs)
    cc.gemini = llm_factory
    try:
        at = AppTest.from_file(APP, default_timeout=60).run()
        if question is not None:
            at = at.chat_input[0].set_value(question).run()
        if click_example is not None:
            at = at.button(key=f"example{click_example}").click().run()
        return at
    finally:
        cc.gemini = old_gemini
        if old_env is None:
            os.environ.pop("CENSUS_OUTPUTS", None)
        else:
            os.environ["CENSUS_OUTPUTS"] = old_env


def markdown(at) -> list[str]:
    return [m.value for m in at.markdown]


def test_question_gets_answer_and_shows_the_rows():
    llm = scripted({"variable_codes": [POP]}, "The total population of Testcity is 1,000.")
    at = run_app(make_outputs(), lambda: llm, question="How many people live here?")
    assert not at.exception
    assert "How many people live here?" in markdown(at)
    assert "The total population of Testcity is 1,000." in markdown(at)
    assert [e.label for e in at.expander] == ["How this was answered"]
    assert list(at.dataframe[0].value.columns) == ["Area", "Census variable", "Value", "%"]
    assert at.dataframe[0].value["Value"].tolist() == [1000.0]


def test_dollar_amounts_are_not_read_as_math():
    llm = scripted({"variable_codes": [POP]}, "Rent is $1,502 and income is $53,977.")
    at = run_app(make_outputs(), lambda: llm, question="rent and income?")
    assert r"Rent is \$1,502 and income is \$53,977." in markdown(at)


def test_example_button_asks_that_question():
    llm = scripted({"variable_codes": [POP]}, "ANSWER")
    at = run_app(make_outputs(), lambda: llm, click_example=0)
    assert not at.exception and "What is the total population of Lawrence?" in markdown(at)
    assert "ANSWER" in markdown(at) and "What is the total population of Lawrence?" in llm.seen[0]


def test_gemini_unavailable_is_a_message_not_a_crash():
    def no_key():
        raise cc.GeminiUnavailable("GEMINI_API_KEY is not set (add it to .env).")
    at = run_app(make_outputs(), no_key, question="anything")
    assert not at.exception
    assert "Sorry, no answer: GEMINI_API_KEY is not set (add it to .env)." in markdown(at)


def test_no_downloads_shows_the_download_command():
    at = run_app(Path(tempfile.mkdtemp()), lambda: scripted())
    assert not at.exception and "python main.py --city lawrence" in at.info[0].value
    assert not at.chat_input


def test_only_finished_downloads_are_offered():
    out = make_outputs()
    (out / "testcity" / "economic" / "2022").mkdir(parents=True)
    (out / "testcity" / "economic" / "2022" / "place.csv").write_text("GEOID\n1\n")  # no codebook yet
    at = run_app(out, lambda: scripted())
    topic_box = [s for s in at.sidebar.selectbox if s.label == "Start with topic"][0]
    assert topic_box.options == ["demographics"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
