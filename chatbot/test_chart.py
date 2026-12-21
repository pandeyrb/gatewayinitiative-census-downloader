"""Offline tests for chatbot/chart.py: charts drawn from the rows ask() really returns.

Synthetic CSVs and a scripted fake model, no network or keys.
    python -m chatbot.test_chart
"""
from pathlib import Path

import pandas as pd

from chatbot import chart
from chatbot.census_chat import ask
from chatbot.test_census_chat import AGE, POP, make_outputs, scripted

MALE, FEMALE = "B01001_002E", "B01001_026E"
UNDER5, AGE5, AGE10 = "B01001_003E", "B01001_004E", "B01001_005E"


def outputs() -> Path:
    """The shared fixture plus sex and age-band columns of B01001."""
    out = make_outputs()
    extra = {MALE: ("Total: Male", 48, [140, 250, 100]), FEMALE: ("Total: Female", 50, [160, 250, 100]),
             UNDER5: ("Total: Male: Under 5 years", 9, [10, 20, 30]),
             AGE5: ("Total: Male: 5 to 9 years", 8, [11, 21, 31]),
             AGE10: ("Total: Male: 10 to 14 years", 7, [12, 22, 32])}
    cb = out / "codebooks" / "demographics_codebook.csv"
    book = pd.read_csv(cb)
    rows = [dict(book.iloc[0], variable_code=c, label=label) for c, (label, _, _) in extra.items()]
    pd.concat([book, pd.DataFrame(rows)]).to_csv(cb, index=False)
    d = out / "testcity" / "demographics" / "2022"
    for f, tract in (("place.csv", False), ("tract.csv", True)):
        t = pd.read_csv(d / f, dtype={"GEOID": str})
        for c, (_, place, tracts) in extra.items():
            t[c] = tracts if tract else [place]
        t.to_csv(d / f, index=False)
    return out


def answer(filters: dict, question: str = "chart it") -> dict:
    return ask(question, city="testcity", outputs=outputs(), llm=scripted(filters, "ANSWER"))


def bars(fig):
    return [(list(t.y), list(t.x)) for t in fig.data]


def test_ranked_tracts_follow_the_query_rows():
    r = answer({"variable_codes": [POP], "geo_level": "tract", "order": "desc", "top_n": 3})
    fig, note = chart.build(r["data"], r["filters"])
    assert bars(fig) == [(["Tract 2", "Tract 1", "Tract 3"], [500, 300, 200])] and note == ""
    assert list(fig.data[0].text) == ["500", "300", "200"]
    r = answer({"variable_codes": [POP], "geo_level": "tract", "order": "asc", "top_n": 2})
    assert bars(chart.build(r["data"], r["filters"])[0]) == [(["Tract 3", "Tract 1"], [200, 300])]


def test_unordered_areas_are_sorted_largest_first():
    r = answer({"variable_codes": [POP], "geo_level": "tract"})
    assert bars(chart.build(r["data"], r["filters"])[0]) == [(["Tract 2", "Tract 1", "Tract 3"], [500, 300, 200])]


def test_one_area_keeps_census_order_and_charts_shares_not_the_total():
    r = answer({"variable_codes": [FEMALE, MALE], "denominator": POP, "geo_level": "place"})
    assert POP in set(r["data"].variable_code)  # the total is in the rows, for the table view
    fig, note = chart.build(r["data"], r["filters"], universes={"B01001": "Total population"})
    assert bars(fig) == [(["Male", "Female"], [4.8, 5.0])]
    assert fig.layout.title.text == "Test city (share of total population)" and fig.layout.xaxis.ticksuffix == "%"
    assert "share of the table total" in chart.build(r["data"], r["filters"])[0].layout.title.text
    assert note == "The bars cover 9.8% of the total, since the answer used only these variables."


def test_other_table_rows_are_left_to_the_table_and_said_so():
    r = answer({"variable_codes": [MALE, FEMALE, AGE], "denominator": POP, "geo_level": "place"})
    fig, note = chart.build(r["data"], r["filters"])
    assert bars(fig)[0][1] == [4.8, 5.0] and note.startswith("1 variable(s) from other tables")


def test_mixed_units_are_not_drawn_on_one_axis():
    r = answer({"variable_codes": [POP, AGE], "geo_level": "tract"})
    fig, note = chart.build(r["data"], r["filters"])
    assert fig is None and "different Census tables" in note


def test_suppressed_values_are_left_out_and_counted():
    r = answer({"variable_codes": [AGE], "geo_level": "tract"})
    fig, note = chart.build(r["data"], r["filters"])
    assert bars(fig) == [(["Tract 3", "Tract 2"], [41.0, 29.0])]
    assert note == "1 suppressed or unavailable value(s) left out."


def test_one_number_is_not_a_chart():
    r = answer({"variable_codes": [POP], "geo_level": "place"})
    fig, note = chart.build(r["data"], r["filters"])
    assert fig is None and "only one number" in note


def test_an_across_areas_chart_says_which_figure_it_draws():
    r = answer({"variable_codes": [MALE, FEMALE], "geo_level": "tract", "across": "avg"})
    fig, _ = chart.build(r["data"], r["filters"])  # tracts: 140, 250, 100 men and 160, 250, 100 women
    assert bars(fig) == [(["Male", "Female"], [163.3, 170])]
    assert fig.layout.title.text == "Average across 3 census tracts"  # not "3 census tracts", which reads as totals
    r = answer({"variable_codes": [POP], "geo_level": "tract", "across": "sum"})
    assert chart.build(r["data"], r["filters"])[0] is None  # one figure is not a chart


def test_grouped_bars_one_hue_per_variable_and_a_legend():
    r = answer({"variable_codes": [MALE, FEMALE], "geo_level": "tract"})
    fig, _ = chart.build(r["data"], r["filters"])
    assert [t.name for t in fig.data] == ["Male", "Female"] and fig.layout.showlegend
    assert [t.marker.color for t in fig.data] == chart.LIGHT["series"][:2]
    assert bars(fig)[0] == (["Tract 2", "Tract 1", "Tract 3"], [250, 140, 100])


def test_series_keep_census_order_when_the_first_tract_is_suppressed():
    r = answer({"variable_codes": [MALE, FEMALE], "geo_level": "tract"})
    data = r["data"].copy()
    data.loc[(data.variable_code == MALE).idxmax(), "value"] = None  # first row: tract 1, male
    fig, note = chart.build(data, r["filters"])
    assert [t.name for t in fig.data] == ["Male", "Female"] and note.startswith("1 suppressed")


def test_too_many_series_is_a_table_not_a_chart():
    r = answer({"variable_codes": [MALE, FEMALE, UNDER5, AGE5, AGE10], "geo_level": "tract"})
    fig, note = chart.build(r["data"], r["filters"])
    assert fig is None and note.startswith("5 variables across 3 areas")
    r = answer({"variable_codes": [UNDER5, AGE5, AGE10, MALE, FEMALE], "geo_level": "place"})
    fig, _ = chart.build(r["data"], r["filters"])  # one area: any number of bars, in Census order
    assert bars(fig)[0][0] == ["Male", "Male: Under 5 years", "Male: 5 to 9 years", "Male: 10 to 14 years",
                               "Female"]


def test_sum_per_tract_is_one_series():
    r = answer({"variable_codes": [MALE, FEMALE], "aggregate": "sum", "geo_level": "tract"})
    fig, _ = chart.build(r["data"], r["filters"])
    assert bars(fig) == [(["Tract 2", "Tract 1", "Tract 3"], [500, 300, 200])]
    assert fig.layout.title.text == "Total of 2 Census variables"


def test_titles_name_the_universe_not_just_total():
    uni = {"B01001": "Total population"}
    r = answer({"variable_codes": [POP], "geo_level": "tract"})
    data = r["data"].assign(label="Total")  # the Census shell labels every _001E just "Total"
    assert chart.build(data, r["filters"], universes=uni)[0].layout.title.text == "Total population"
    assert chart.build(data, r["filters"])[0].layout.title.text == "Total"
    r = answer({"variable_codes": [MALE, FEMALE], "geo_level": "place"})
    assert chart.build(r["data"], r["filters"], universes=uni)[0].layout.title.text == "Test city: total population"


def test_several_variables_are_titled_by_what_they_count():
    uni = {"B01001": "Total population"}
    r = answer({"variable_codes": [MALE, FEMALE], "geo_level": "tract"})
    assert chart.build(r["data"], r["filters"], universes=uni)[0].layout.title.text == "Total population"
    r = answer({"variable_codes": [MALE, FEMALE], "denominator": POP, "geo_level": "tract"})
    assert chart.build(r["data"], r["filters"], universes=uni)[0].layout.title.text == "Share of total population"


def test_dollars_and_crowded_charts():
    data = pd.DataFrame({"GEOID": [f"g{i}" for i in range(26)], "NAME": [f"Census Tract {i}" for i in range(26)],
                         "variable_code": "B19013_001E", "value": [40000.0 + i for i in range(26)], "pct": None,
                         "label": "Median household income in the past 12 months (in 2022 inflation-adjusted dollars)"})
    fig, _ = chart.build(data, {"variable_codes": ["B19013_001E"]})
    assert fig.data[0].text[0] == "$40,025" and fig.layout.xaxis.tickprefix == "$"
    assert fig.data[0].texttemplate == " "            # 26 bars: values move to the hover and the table
    fig, _ = chart.build(data.head(24), {"variable_codes": ["B19013_001E"]})
    assert fig.data[0].texttemplate is None          # 24 bars or fewer keep their value labels


def test_census_percent_columns_are_labelled_as_percents():
    data = pd.DataFrame({"GEOID": ["g1", "g2"], "NAME": ["Census Tract 1", "Census Tract 2"],
                         "variable_code": "S1810_C03_001E", "value": [7.2, 28.3], "pct": None,
                         "label": "Percent with a disability: Total civilian noninstitutionalized population"})
    fig, _ = chart.build(data, {"variable_codes": ["S1810_C03_001E"]})
    assert list(fig.data[0].text) == ["28.3%", "7.2%"] and fig.layout.xaxis.ticksuffix == "%"


def test_counts_and_percents_are_not_drawn_on_one_axis():
    data = pd.DataFrame({"GEOID": ["g1", "g1", "g2", "g2"], "NAME": ["Census Tract 1"] * 2 + ["Census Tract 2"] * 2,
                         "variable_code": ["S1810_C02_001E", "S1810_C03_001E"] * 2, "value": [500, 7.2, 900, 28.3],
                         "pct": None, "label": ["With a disability: Total", "Percent with a disability: Total"] * 2})
    fig, note = chart.build(data, {"variable_codes": ["S1810_C02_001E", "S1810_C03_001E"]})
    assert fig is None and "mix counts and percents" in note


def test_dark_mode_uses_the_dark_steps():
    r = answer({"variable_codes": [POP], "geo_level": "tract"})
    fig, _ = chart.build(r["data"], r["filters"], dark=True)
    assert fig.data[0].marker.color == chart.DARK["series"][0]


def test_no_rows_is_a_reason_not_a_crash():
    assert chart.build(None, {})[0] is None


def test_chart_words():
    for q in ["Make a bar chart of renters by tract", "graph the poverty rate", "Plot income by tract",
              "Can you visualize this?", "Haz un gráfico de la población", "show me charts",
              "Make a graphic of renters by tract", "Histogram of tract populations", "Draw the poverty rate",
              "Show it visually", "Can I see this as bars?", "Map the poverty rate by tract"]:
        assert chart.wants_chart(q), q
    for q in ["How many charter schools are there?", "What is the total population?", "plotting land use",
              "How many paragraphs long is the answer?", "How many people are below the poverty line?",
              "What is the population figure?"]:
        assert not chart.wants_chart(q), q


def test_forms_the_page_cannot_draw_say_so():
    assert chart.form_note("Make a pie chart of commute modes").startswith("This page draws bar charts only, so the pie")
    assert "so the map you asked for" in chart.form_note("Map the poverty rate by tract")
    assert "no change over time" in chart.form_note("Graph the population trend")
    for q in ["Chart the poverty rate by tract", "Chart people below the poverty line", "Bar chart of renters"]:
        assert chart.form_note(q) == "", q


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
