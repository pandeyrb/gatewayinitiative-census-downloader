"""Offline tests for the chat page (chatbot/app.py), driven through Streamlit's AppTest.

Synthetic CSVs and a scripted fake model: no network or keys needed.
    python -m chatbot.test_app
"""
import os
import tempfile
from pathlib import Path

from streamlit.testing.v1 import AppTest

from chatbot import census_chat as cc
from chatbot.test_census_chat import AGE, MISS, POP, ability_table, make_outputs, scripted, titled_outputs

APP = str(Path(__file__).with_name("app.py"))


def run_app(outputs: Path, llm_factory, question: str | list | None = None, click_example: int | None = None):
    """Run the page with CENSUS_OUTPUTS and cc.gemini swapped for the test, then restore both."""
    old_env, old_gemini = os.environ.get("CENSUS_OUTPUTS"), cc.gemini
    os.environ["CENSUS_OUTPUTS"] = str(outputs)
    cc.gemini = llm_factory
    try:
        at = AppTest.from_file(APP, default_timeout=60).run()
        for q in [question] if isinstance(question, str) else question or []:
            at = at.chat_input[0].set_value(q).run()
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
    assert not at.get("plotly_chart")  # a chart only when the question asks for one


def test_a_figure_across_areas_shows_its_one_row():
    llm = scripted({"variable_codes": [POP], "geo_level": "tract", "across": "avg"},
                   "The average tract has 333.3 residents.")
    at = run_app(make_outputs(), lambda: llm, question="average tract population?")
    assert not at.exception and "The average tract has 333.3 residents." in markdown(at)
    row = at.dataframe[0].value.iloc[0]  # one row for the three tracts: Area says how many it covers
    assert (row["Area"], row["Census variable"], row["Value"]) == (
        "3 census tracts", "Average across areas of: Total population", 333.3)


def test_dollar_amounts_are_not_read_as_math():
    llm = scripted({"variable_codes": [POP]}, "Rent is $1,502 and income is $53,977.")
    at = run_app(make_outputs(), lambda: llm, question="rent and income?")
    assert r"Rent is \$1,502 and income is \$53,977." in markdown(at)


def test_example_button_asks_that_question():
    llm = scripted({"variable_codes": [POP]}, "ANSWER")
    at = run_app(make_outputs(), lambda: llm, click_example=0)
    assert not at.exception and "What is the total population of Lawrence?" in markdown(at)
    assert "ANSWER" in markdown(at) and "What is the total population of Lawrence?" in llm.seen[0]


def test_chart_question_draws_the_rows_and_redraws_on_the_next_question():
    tracts = {"variable_codes": [POP], "geo_level": "tract"}
    llm = scripted(tracts, "Tract 2 has the most people.", tracts, "Same as before.")
    at = run_app(make_outputs(), lambda: llm, question=["Plot the population of each tract"] * 2)
    assert not at.exception and len(at.get("plotly_chart")) == 2   # the first answer's chart is redrawn too
    assert cc.CHART_LINE.strip() in llm.seen[-1]                   # so the answer won't say it can't chart
    at = run_app(make_outputs(), lambda: scripted(tracts, "Tract 2."), question="Make a pie chart of tract populations")
    assert len(at.get("plotly_chart")) == 1
    assert any(c.value.startswith("This page draws bar charts only, so the pie") for c in at.caption)
    one = {"variable_codes": [POP], "geo_level": "place"}
    at = run_app(make_outputs(), lambda: scripted(one, "1,000."), question="Chart the total population")
    assert not at.get("plotly_chart") and any("There is only one number here" in c.value for c in at.caption)


def test_a_two_question_reply_draws_no_chart_and_says_why():
    pop, age = {"variable_codes": [POP], "geo_level": "place"}, {"variable_codes": [AGE], "geo_level": "place"}
    split = {"questions": ["Chart the total population", "Chart the median age"]}
    at = run_app(make_outputs(), lambda: scripted(MISS, "none", split, pop, "1,000 people.", age, "Age 30.5."),
                 question="Chart the total population and the median age")
    shown = " ".join(markdown(at))
    assert not at.exception and not at.get("plotly_chart") and "1,000 people." in shown and "Age 30.5." in shown
    assert any(c.value.startswith("This reply answers several questions, so no chart") for c in at.caption)


def test_chart_question_that_is_declined_shows_no_chart_note():
    at = run_app(make_outputs(), lambda: scripted({"unanswerable": True}, "none"),  # parse, then topic routing
                 question="Graph the weather")
    assert not at.exception and not at.get("plotly_chart")
    assert not any("nothing to chart" in c.value for c in at.caption)


def test_pasted_titles_are_listed_on_the_page_with_every_row_under_them():
    long, short = "Age by Language by Ability", "Income by Language"
    out = titled_outputs({long: ability_table(), short: {"Total:": 100, "Total:!!Less than $10,000": 100}})
    at = run_app(out, lambda: scripted(), question=f"{long}\n{short}")  # the page starts on demographics
    shown = " ".join(markdown(at))
    assert not at.exception and "    - Speak Spanish: 40 (23.5%)" in shown
    assert r"  - Less than \$10,000: 100 (100%)" in shown and "which has every downloaded row." in shown
    table = at.dataframe[0].value  # under "How this was answered"
    assert len(table) == 69 and 'Speak Spanish: Speak English "well"' in " ".join(table["Census variable"])


def test_markdown_images_and_links_in_text_are_not_rendered():
    one = {"variable_codes": [POP], "geo_level": "place"}
    echo = "![x](https://example.com/p.png) The population is 1,000. [click](https://example.com)"
    at = run_app(make_outputs(), lambda: scripted(one, echo), question="![x](https://example.com/p.png) population?")
    shown = " ".join(markdown(at))
    assert not at.exception and "](" not in shown and "![" not in shown and "1,000" in shown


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
