"""Offline tests: synthetic CSVs (made-up numbers) and a scripted fake LLM."""

import json
import tempfile
from pathlib import Path

import pandas as pd

from chatbot.census_chat import ask, load_db, run_query, validate_filters

POP, AGE = "B01001_001E", "B01002_001E"


def make_outputs() -> Path:
    out = Path(tempfile.mkdtemp())
    (out / "codebooks").mkdir()
    pd.DataFrame({
        "topic": "demographics", "dataset": "acs/acs5", "year": 2022,
        "group_key": "population_age", "sub_theme": "Population & Age",
        "variable_code": [POP, AGE], "label": ["Total population", "Median age (both sexes)"],
    }).to_csv(out / "codebooks" / "demographics_codebook.csv", index=False)
    d = out / "testcity" / "demographics" / "2022"
    d.mkdir(parents=True)
    pd.DataFrame({"GEOID": ["2500001"], "NAME": ["Test city"], POP: [1000], AGE: [30.5]}
                 ).to_csv(d / "place.csv", index=False)
    pd.DataFrame({"GEOID": ["25009000100", "25009000200", "25009000300"],
                  "NAME": ["Census Tract 1", "Census Tract 2", "Census Tract 3"],
                  POP: [300, 500, 200], AGE: [None, 29.0, 41.0]}
                 ).to_csv(d / "tract.csv", index=False)
    return out


def fake_llm(filters: dict, seen: list):
    def llm(prompt):
        seen.append(prompt)
        return "```json\n" + json.dumps(filters) + "\n```" if len(seen) == 1 else "ANSWER"
    return llm


def test_place_lookup_end_to_end():
    out, seen = make_outputs(), []
    r = ask("median age?", city="testcity", outputs=out,
            llm=fake_llm({"variable_codes": [AGE], "geo_level": "place"}, seen))
    assert r["answer"] == "ANSWER" and r["rows"] == 1
    assert "30.5" in seen[1] and "Test city" in seen[1]  # answer prompt is grounded in the row


def test_rank_top_tracts():
    con, cb = load_db("testcity", "demographics", 2022, make_outputs())
    f = validate_filters({"variable_codes": [POP], "geo_level": "tract", "order": "desc", "top_n": 2}, cb)
    assert sorted(run_query(con, f)["GEOID"]) == ["25009000100", "25009000200"]
    f["order"] = "asc"
    assert sorted(run_query(con, f)["GEOID"]) == ["25009000100", "25009000300"]


def test_named_tract_filter():
    con, cb = load_db("testcity", "demographics", 2022, make_outputs())
    f = validate_filters({"variable_codes": [POP, AGE], "geo_level": "tract", "geoids": ["Tract 3"]}, cb)
    rows = run_query(con, f)
    assert set(rows["GEOID"]) == {"25009000300"} and len(rows) == 2


def test_validation_drops_unknown_codes_and_bad_values():
    _, cb = load_db("testcity", "demographics", 2022, make_outputs())
    f = validate_filters({"variable_codes": ["X'; DROP TABLE obs;--", POP],
                          "geo_level": "county", "order": "sideways", "top_n": 10_000,
                          "denominator": AGE}, cb)  # a total from another table is dropped
    assert f == {"variable_codes": [POP], "geo_level": "place", "geoids": [], "order": None,
                 "top_n": 60, "denominator": None, "unanswerable": False}


def test_unanswerable_skips_query_and_second_call():
    out, seen = make_outputs(), []
    r = ask("crime rate?", city="testcity", outputs=out,
            llm=fake_llm({"variable_codes": ["B99999_001E"]}, seen))
    assert r["rows"] == 0 and len(seen) == 1 and "doesn't cover" in r["answer"]


def test_cached_census_label_overrides_wrong_codebook_label():
    out = make_outputs()
    shells = out / "cache" / "shells" / "2022" / "acs_acs5"
    shells.mkdir(parents=True)
    (shells / "B01002.json").write_text(json.dumps({"B01002_001E": "Estimate!!Median age --!!Total:"}))
    con, cb = load_db("testcity", "demographics", 2022, out)
    assert cb.set_index("variable_code").label[AGE] == "Median age --"
    assert cb.set_index("variable_code").label[POP] == "Total population"  # no shell: codebook kept
    assert con.execute("SELECT DISTINCT label FROM obs WHERE variable_code = ?", [AGE]).fetchone()[0] == "Median age --"


def test_prompt_numbers_are_readable():
    from chatbot.census_chat import for_prompt
    rows = pd.DataFrame({"NAME": ["Lawrence", "Tract 1", "Tract 2"], "value": [88067.0, 31.5, None]})
    assert for_prompt(rows).splitlines()[1:] == ["Lawrence\t88,067", "Tract 1\t31.5", "Tract 2\t"]


TOT, HISP = "B03001_001E", "B03001_003E"


def hispanic_outputs() -> Path:
    """Tract 1 has the most Hispanic residents; tract 3 has the highest Hispanic share."""
    out = make_outputs()
    cb = pd.read_csv(out / "codebooks" / "demographics_codebook.csv")
    extra = cb.iloc[:2].assign(variable_code=[TOT, HISP], label=["Total", "Hispanic or Latino"])
    pd.concat([cb, extra]).to_csv(out / "codebooks" / "demographics_codebook.csv", index=False)
    t = out / "testcity" / "demographics" / "2022" / "tract.csv"
    pd.read_csv(t, dtype=str).assign(**{TOT: [1000, 800, 200], HISP: [600, 200, 180]}).to_csv(t, index=False)
    return out


def test_percent_of_same_table_total():
    con, cb = load_db("testcity", "demographics", 2022, hispanic_outputs())
    f = validate_filters({"variable_codes": [HISP], "geo_level": "tract", "denominator": TOT}, cb)
    rows = run_query(con, f)
    pct = rows[rows.variable_code == HISP].set_index("GEOID").pct.to_dict()
    assert pct == {"25009000100": 60.0, "25009000200": 25.0, "25009000300": 90.0}
    assert rows[rows.variable_code == TOT].pct.isna().all()  # the total itself has no share


def test_rank_by_share_not_count():
    con, cb = load_db("testcity", "demographics", 2022, hispanic_outputs())
    f = validate_filters({"variable_codes": [HISP], "geo_level": "tract", "order": "desc",
                          "top_n": 1, "denominator": TOT}, cb)
    assert set(run_query(con, f).GEOID) == {"25009000300"}  # 90% beats tract 1's larger count
    f["denominator"] = None
    assert set(run_query(con, f).GEOID) == {"25009000100"}


def test_answer_prompt_carries_pct():
    out, seen = hispanic_outputs(), []
    ask("share hispanic in tract 3?", city="testcity", outputs=out,
        llm=fake_llm({"variable_codes": [HISP], "geo_level": "tract", "geoids": ["Tract 3"],
                      "denominator": TOT}, seen))
    assert "90.0" in seen[1] and f"% of {TOT}" in seen[1]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
