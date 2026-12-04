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
    # Offline: a groups cache so table_universes() never calls the Census API in tests.
    (out / "cache").mkdir()
    (out / "cache" / "groups_2022_acs_acs5.json").write_text(json.dumps([
        {"name": "B01001", "universe ": "Total population"}, {"name": "B01002", "universe ": "Total population"},
        {"name": "B03001", "universe ": "Total population"}, {"name": "B16002", "universe ": "Households"}]))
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
                 "top_n": 60, "denominator": None, "aggregate": None, "unanswerable": False,
                 "combination": False}


def test_unanswerable_skips_query_and_second_call():
    out, seen = make_outputs(), []
    r = ask("crime rate?", city="testcity", outputs=out,
            llm=fake_llm({"variable_codes": ["B99999_001E"]}, seen))
    # parse + the topic-routing call ("ANSWER" isn't a topic, so no hop); no answer call
    assert r["rows"] == 0 and len(seen) == 2 and "doesn't cover" in r["answer"]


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


M65, F65 = "B01001_020E", "B01001_044E"


def age_outputs() -> Path:
    """Two age-group columns from one table, so they can be summed; tract 2 has a suppressed cell."""
    out = make_outputs()
    cb = pd.read_csv(out / "codebooks" / "demographics_codebook.csv")
    extra = cb.iloc[:2].assign(variable_code=[M65, F65], label=["Male 65 and 66", "Female 65 and 66"])
    pd.concat([cb, extra]).to_csv(out / "codebooks" / "demographics_codebook.csv", index=False)
    d = out / "testcity" / "demographics" / "2022"
    pd.read_csv(d / "place.csv", dtype=str).assign(**{M65: [41], F65: [59]}).to_csv(d / "place.csv", index=False)
    t = pd.read_csv(d / "tract.csv", dtype=str).assign(**{M65: [10, 30, 25], F65: [12, None, 40]})
    t.to_csv(d / "tract.csv", index=False)
    return out


def test_universe_shown_to_parser():
    out, seen = make_outputs(), []
    ask("how many people?", city="testcity", outputs=out,
        llm=fake_llm({"variable_codes": [POP]}, seen))
    assert f"{POP} | Population & Age | Total population | Total population" in seen[0]


def test_sum_is_exact_in_sql_and_null_if_a_part_is_suppressed():
    con, cb = load_db("testcity", "demographics", 2022, age_outputs())
    f = validate_filters({"variable_codes": [M65, F65], "geo_level": "tract", "aggregate": "sum"}, cb)
    rows = run_query(con, f)
    assert set(rows.variable_code) == {"SUM"}
    got = rows.set_index("GEOID").value
    assert got["25009000100"] == 22 and got["25009000300"] == 65 and pd.isna(got["25009000200"])


def test_sum_ranks_and_takes_a_denominator():
    con, cb = load_db("testcity", "demographics", 2022, age_outputs())
    f = validate_filters({"variable_codes": [M65, F65], "geo_level": "tract", "aggregate": "sum",
                          "order": "desc", "top_n": 1, "denominator": POP}, cb)
    rows = run_query(con, f)  # tract 3: 65 of 200 = 32.5% beats tract 1: 22 of 300
    assert list(rows.GEOID) == ["25009000300"] and rows.pct.iloc[0] == 32.5


def test_sum_dropped_for_one_variable_or_mixed_tables():
    _, cb = load_db("testcity", "demographics", 2022, age_outputs())
    assert validate_filters({"variable_codes": [M65], "aggregate": "sum"}, cb)["aggregate"] is None
    assert validate_filters({"variable_codes": [M65, AGE], "aggregate": "sum"}, cb)["aggregate"] is None


def test_answer_prompt_has_sum_row_not_parts():
    out, seen = age_outputs(), []
    ask("how many 65+?", city="testcity", outputs=out,
        llm=fake_llm({"variable_codes": [M65, F65], "aggregate": "sum"}, seen))
    assert "SUM" in seen[1] and "\t100\t" in seen[1] and "summed into one SUM row" in seen[1]


def scripted(*replies):
    """Fake LLM that returns the given replies in order (dicts are sent as JSON)."""
    seen, queue = [], list(replies)
    def llm(prompt):
        seen.append(prompt)
        r = queue.pop(0)
        return json.dumps(r) if isinstance(r, dict) else r
    llm.seen = seen
    return llm


def add_topic(out: Path, topic: str) -> None:
    """Copy the fixture's demographics files under another topic name (as if downloaded)."""
    import shutil
    shutil.copy(out / "codebooks" / "demographics_codebook.csv", out / "codebooks" / f"{topic}_codebook.csv")
    shutil.copytree(out / "testcity" / "demographics", out / "testcity" / topic)


MISS = {"variable_codes": [], "unanswerable": True}


def test_miss_points_to_topic_with_download_command():
    llm = scripted(MISS, "economic")
    r = ask("unemployment rate", city="testcity", outputs=make_outputs(), llm=llm)
    assert "'economic' topic" in r["answer"] and "--topic economic --year 2022" in r["answer"]
    assert "economic:" in llm.seen[1] and "economic:" not in llm.seen[0]  # only the router sees topics


def test_miss_answers_from_downloaded_topic_once():
    out = make_outputs(); add_topic(out, "economic")
    llm = scripted(MISS, "economic", {"variable_codes": [POP], "geo_level": "place"}, "FROM ECONOMIC")
    r = ask("unemployment rate", city="testcity", outputs=out, llm=llm)
    assert r["topic"] == "economic" and r["answer"] == "FROM ECONOMIC"


def test_downloaded_topics_are_marked_for_the_router():
    out = make_outputs(); add_topic(out, "economic")
    llm = scripted(MISS, "none")
    ask("q", city="testcity", outputs=out, llm=llm)
    assert "economic: [downloaded]" in llm.seen[1] and "employment: [downloaded]" not in llm.seen[1]


def test_router_sees_every_table_of_a_topic():
    from chatbot.census_chat import topic_catalog
    lang = topic_catalog("demographics")["language"]
    assert "Poverty Status" in lang and "Educational Attainment" in lang  # 5th and 6th tables


def test_answered_question_makes_no_routing_call():
    llm = scripted({"variable_codes": [POP]}, "A")
    ask("q", city="testcity", outputs=make_outputs(), llm=llm)
    assert len(llm.seen) == 2 and "Reply with the topic name" not in "".join(llm.seen)


def test_router_reply_is_normalised_but_must_name_a_topic():
    from chatbot.census_chat import route_topic
    topics = {"economic": "x", "income_poverty": "y"}
    assert route_topic("q", "c", "t", topics, lambda p: " `Economic`.\n") == "economic"
    assert route_topic("q", "c", "t", topics, lambda p: "income_poverty") == "income_poverty"
    assert route_topic("q", "c", "t", topics, lambda p: "economic and income_poverty") is None
    assert route_topic("q", "c", "t", {}, lambda p: 1 / 0) is None  # no topics: no call


def test_hop_cannot_loop():
    out = make_outputs(); add_topic(out, "economic")
    llm = scripted(MISS, "economic", MISS)  # no second routing call after the hop
    r = ask("weather?", city="testcity", outputs=out, llm=llm)
    assert len(llm.seen) == 3 and r["topic"] == "economic" and "doesn't cover" in r["answer"]


def test_unknown_suggested_topic_is_dropped():
    llm = scripted(MISS, "../../etc")
    r = ask("x", city="testcity", outputs=make_outputs(), llm=llm)
    assert r["filters"]["suggest_topic"] is None and r["answer"] == "The demographics data doesn't cover that question."


def test_empty_answer_gets_a_message_not_a_blank_line():
    r = ask("q", city="testcity", outputs=make_outputs(), llm=scripted({"variable_codes": [POP]}, ""))
    assert r["answer"].startswith("Sorry, no answer came back")


def test_unreadable_parse_reply_is_a_clear_error():
    from chatbot.census_chat import GeminiUnavailable
    try:
        ask("q", city="testcity", outputs=make_outputs(), llm=scripted(""))
        raise AssertionError("should have raised")
    except GeminiUnavailable as e:
        assert "unreadable" in str(e)


def test_combination_not_published_is_declined_with_the_published_ones():
    out = make_outputs(); add_topic(out, "language")
    miss = {"variable_codes": [], "unanswerable": True, "combination": True}
    llm = scripted(miss, "language", miss)
    r = ask("How many Spanish-speaking women live here?", city="testcity", outputs=out, llm=llm)
    assert r["topic"] == "language" and len(llm.seen) == 3  # parse, route, parse; no answer call
    assert "not available" in r["answer"] and "\n- Age by Language Spoken at Home" in r["answer"]  # one per line
    assert not any(ch.isdigit() for ch in r["answer"].split("Combinations")[0])


def test_combination_without_crosstables_still_declines():
    llm = scripted({"variable_codes": [], "unanswerable": True, "combination": True}, "none")
    r = ask("women over 65 who speak Spanish", city="testcity", topic="economic_test",
            outputs=_with_topic("economic_test"), llm=llm)
    assert r["answer"].startswith("The Census doesn't publish") and "Combinations" not in r["answer"]


def test_combination_flag_must_be_true_not_truthy():
    _, cb = load_db("testcity", "demographics", 2022, make_outputs())
    assert validate_filters({"variable_codes": [POP], "combination": "yes"}, cb)["combination"] is False


def test_topic_mid_download_is_not_used():
    out = make_outputs(); add_topic(out, "economic")
    (out / "codebooks" / "economic_codebook.csv").unlink()  # CSVs written, codebook not yet
    llm = scripted(MISS, "economic")
    r = ask("unemployment rate", city="testcity", outputs=out, llm=llm)
    assert len(llm.seen) == 2 and "Download it with" in r["answer"]
    assert "economic: [downloaded]" not in llm.seen[1]


def test_result_carries_the_rows():
    r = ask("pop", city="testcity", outputs=make_outputs(), llm=scripted({"variable_codes": [POP]}, "A"))
    assert list(r["data"].variable_code) == [POP] and r["rows"] == 1


def _with_topic(name: str) -> Path:
    out = make_outputs(); add_topic(out, name)
    return out


class _FakeModels:
    def __init__(self, failures):
        self.failures, self.calls = list(failures), 0
    def generate_content(self, **kw):
        self.calls += 1
        self.model = kw["model"]
        if self.failures:
            raise self.failures.pop(0)
        return type("R", (), {"text": "OK"})()


def _fake_gemini(failures, monkey_env=True):
    import os
    from google import genai
    from chatbot import census_chat as cc
    models = _FakeModels(failures)
    real = genai.Client
    genai.Client = lambda **kw: type("C", (), {"models": models})()
    os.environ.setdefault("GEMINI_API_KEY", "test-key")
    try:
        waits = []
        return cc.gemini(waits=(1, 2, 3), sleep=waits.append), models, waits
    finally:
        genai.Client = real


def test_gemini_retries_overload_then_answers():
    from google.genai import errors
    busy = errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
    call, models, waits = _fake_gemini([busy, busy])
    assert call("hi") == "OK" and models.calls == 3 and waits == [1, 2]


def test_gemini_gives_up_with_clear_error():
    from google.genai import errors
    from chatbot.census_chat import GeminiUnavailable
    busy = errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
    call, models, waits = _fake_gemini([busy] * 4)
    try:
        call("hi"); raise AssertionError("should have raised")
    except GeminiUnavailable as e:
        assert str(e).startswith("Gemini is overloaded") and models.calls == 4 and waits == [1, 2, 3]


def test_gemini_retries_a_dropped_connection():
    import httpx2
    call, models, waits = _fake_gemini([httpx2.ReadError("Connection reset by peer")])
    assert call("hi") == "OK" and models.calls == 2 and waits == [1]


def test_gemini_does_not_retry_a_bad_request():
    from google.genai import errors
    bad = errors.ClientError(400, {"error": {"code": 400, "message": "bad", "status": "INVALID_ARGUMENT"}})
    call, models, waits = _fake_gemini([bad])
    try:
        call("hi"); raise AssertionError("should have raised")
    except errors.ClientError:
        assert models.calls == 1 and waits == []



def test_gemini_wrong_model_or_no_access_is_a_message():
    from google.genai import errors
    from chatbot.census_chat import GeminiUnavailable
    for code in (403, 404):
        gone = errors.ClientError(code, {"error": {"code": code, "message": "Publisher model not found",
                                                   "status": "NOT_FOUND"}})
        call, models, waits = _fake_gemini([gone])
        try:
            call("hi"); raise AssertionError("should have raised")
        except GeminiUnavailable as e:
            assert f"({code}: Publisher model not found)" in str(e) and "GEMINI_MODEL" in str(e)
            assert models.calls == 1 and waits == []

GEMINI_ENV = ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GEMINI_API_KEY", "GEMINI_MODEL")


def _backend(env: dict, failures=()):
    """Build cc.gemini() under exactly `env` (no repo .env) with a fake Client; return the Client
    kwargs, the call function and the fake models, or the GeminiUnavailable raised while building."""
    import os
    import dotenv
    from google import genai
    from chatbot import census_chat as cc
    saved = {k: os.environ.pop(k, None) for k in GEMINI_ENV}
    real_client, real_load = genai.Client, dotenv.load_dotenv
    models, seen = _FakeModels(failures), {}
    genai.Client = lambda **kw: seen.update(kw) or type("C", (), {"models": models})()
    dotenv.load_dotenv = lambda *a, **k: None
    os.environ.update(env)
    try:
        return seen, cc.gemini(waits=(1,), sleep=lambda s: None), models
    except cc.GeminiUnavailable as e:
        return seen, e, models
    finally:
        genai.Client, dotenv.load_dotenv = real_client, real_load
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def test_vertex_project_uses_vertex_ai_and_its_model():
    seen, call, models = _backend({"GOOGLE_CLOUD_PROJECT": "proj", "GEMINI_API_KEY": "k"})
    assert seen["vertexai"] is True and seen["project"] == "proj" and seen["location"] == "us-central1"
    assert "api_key" not in seen  # the project wins over a free-tier key
    assert call("hi") == "OK" and models.model == "gemini-2.5-flash"


def test_vertex_location_and_model_can_be_set():
    seen, call, models = _backend({"GOOGLE_CLOUD_PROJECT": "proj", "GOOGLE_CLOUD_LOCATION": "europe-west4",
                                   "GEMINI_MODEL": "gemini-x"})
    call("hi")
    assert seen["location"] == "europe-west4" and models.model == "gemini-x"


def test_api_key_without_project_keeps_its_model():
    seen, call, models = _backend({"GEMINI_API_KEY": "k"})
    call("hi")
    assert seen["api_key"] == "k" and not seen.get("vertexai") and models.model == "gemini-3.5-flash-lite"


def test_no_credentials_is_a_clear_error():
    seen, err, _ = _backend({})
    assert not seen and "GOOGLE_CLOUD_PROJECT" in str(err) and "GEMINI_API_KEY" in str(err)


def test_bad_service_account_key_is_a_clear_error_not_retried():
    from google.auth.exceptions import DefaultCredentialsError
    from chatbot.census_chat import GeminiUnavailable
    _, call, models = _backend({"GOOGLE_CLOUD_PROJECT": "proj"},
                               [DefaultCredentialsError("File /x/key.json was not found.")])
    try:
        call("hi"); raise AssertionError("should have raised")
    except GeminiUnavailable as e:
        assert "GOOGLE_APPLICATION_CREDENTIALS" in str(e) and "/x/key.json" in str(e) and models.calls == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
