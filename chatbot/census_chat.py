"""
census_chat.py: filter-based Q&A over downloaded ACS CSVs (demographics first).

No vector store (see the TAG paper: RAG is a poor fit for numeric, comparative
tables). Flow:
  1. Gemini turns the question into JSON filters, choosing variable codes from
     the topic codebook.
  2. The filters are validated against the codebook (the model never writes SQL).
  3. A fixed, parameterized DuckDB query runs over the downloader's CSVs.
  4. Gemini writes a text answer grounded only in the returned rows.

Setup: run the downloader first, e.g.
    python main.py --city lawrence --topic demographics --year 2022 --geo all
    python main.py --topic demographics --codebook
and give it Gemini access in the repo's .env, either through the team's Vertex AI project
(GOOGLE_APPLICATION_CREDENTIALS, GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION; see README) or with
GEMINI_API_KEY=... (free tier, rate-limited).

Usage:
    python -m chatbot.census_chat "What is the median age in Lawrence?"
    python -m chatbot.census_chat --show-filters "Which 5 tracts have the most residents?"
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
GEO_LEVELS = ("place", "tract", "block_group")
# Default model per backend; GEMINI_MODEL overrides both. gemini-2.5-flash (the police assistant's
# model) is closed to new API keys as of Dec 2026, and gemini-3.5-flash-lite isn't on Vertex us-central1.
VERTEX_MODEL, API_KEY_MODEL = "gemini-2.5-flash", "gemini-3.5-flash-lite"
MAX_VARS = 12
MAX_ROWS = 60


# ---------------------------------------------------------------------------
# Data: wide CSVs -> one long DuckDB table
# ---------------------------------------------------------------------------

def load_db(city: str, topic: str, year: int, outputs: Path = ROOT / "outputs"):
    """Return (duckdb connection with table `obs`, codebook DataFrame)."""
    codebook = pd.read_csv(outputs / "codebooks" / f"{topic}_codebook.csv")
    # The topic YAML labels are wrong for some tables (e.g. B16002, B06007, B11003 in Dec 2026);
    # prefer the Census API labels the downloader caches, keep the YAML label otherwise.
    official = official_labels(outputs, codebook["dataset"].iloc[0], year)
    codebook["label"] = [official.get(c, l) for c, l in zip(codebook["variable_code"], codebook["label"])]
    # Each table counts one universe (people, households, ...). Showing it stops the model picking
    # a people count for a households question.
    universes = table_universes(outputs, codebook["dataset"].iloc[0], year)
    codebook["universe"] = [universes.get(table(c), "") for c in codebook["variable_code"]]
    labels = codebook.set_index("variable_code")[["label", "sub_theme"]]
    frames = []
    for level in GEO_LEVELS:
        path = outputs / city / topic / str(year) / f"{level}.csv"
        if not path.exists():
            continue
        wide = pd.read_csv(path, dtype={"GEOID": str, "tract": str})
        value_cols = [c for c in wide.columns if c in labels.index]
        long = wide.melt(id_vars=["GEOID", "NAME"], value_vars=value_cols,
                         var_name="variable_code", value_name="value")
        long["geo_level"] = level
        frames.append(long)
    if not frames:
        raise FileNotFoundError(
            f"No CSVs under {outputs / city / topic / str(year)}: run the downloader first."
        )
    obs = pd.concat(frames, ignore_index=True).join(labels, on="variable_code")
    obs["year"] = year
    con = duckdb.connect()
    con.register("obs_df", obs)
    con.execute("CREATE TABLE obs AS SELECT * FROM obs_df")
    return con, codebook


def official_labels(outputs: Path, dataset: str, year: int) -> dict:
    """variable_code -> readable Census API label, from the downloader's table cache."""
    out = {}
    for path in (outputs / "cache" / "shells" / str(year) / dataset.replace("/", "_")).glob("*.json"):
        for code, label in json.loads(path.read_text()).items():
            parts = [p.rstrip(":") for p in label.split("!!") if p not in ("Estimate", "Total:")]
            out[code] = " > ".join(parts) or "Total"
    return out


def table_universes(outputs: Path, dataset: str, year: int) -> dict:
    """table id -> universe ("Households", "Total population", ...) from Census groups.json.

    Uses the downloader's cache (outputs/cache/groups_{year}_{dataset}.json), fetching it once if
    missing. Offline with no cache: returns {} and the prompt simply has no universe column values.
    """
    from downloader.table_browser import fetch_groups
    try:
        groups = fetch_groups(year, dataset, cache_dir=outputs / "cache")
    except Exception:
        return {}
    # The API spells this key "universe " (trailing space); accept both spellings.
    return {g["name"]: (g.get("universe") or g.get("universe ") or "").strip() for g in groups}


# ---------------------------------------------------------------------------
# Step 1-2: question -> validated filters
# ---------------------------------------------------------------------------

PARSE_PROMPT = """You turn a question about US Census ACS data for {city} ({year}) into JSON filters.
Pick variable codes ONLY from this codebook (code | sub-theme | universe | label).
The universe says what a table counts. Match it to the question: a question about households needs
a variable whose universe is Households; a question about people needs a population universe.
A question can combine characteristics (e.g. Spanish speakers aged 65 and over). Use only variables
whose own label covers EVERY characteristic asked about. Never answer a combined question with a
variable that covers only part of it, and never mix variables from different tables to build one.
Limited English: the Census counts everyone who speaks English "well", "not well" or "not at all"
as speaking English "less than very well". For "less than very well" or "limited English", select
all three of those rows (not just "not well" and "not at all") and set aggregate to "sum".
{codebook}

Return only JSON with these keys:
  "variable_codes": list of 1-{max_vars} codes from the codebook that answer the question
  "geo_level": "place" (whole city), "tract" (census tracts) or "block_group"
  "geoids": list of specific GEOIDs or tract numbers the user named, else []
  "order": "desc", "asc" or null (use when the user asks for most/least/top/bottom)
  "top_n": integer or null
  "denominator": when the user asks for a share, percent, proportion or rate: the code of the
      matching total from the SAME table (usually that table's _001E "Total" row), else null.
      Put the total here only, never in variable_codes.
  "aggregate": "sum" when the answer is the total of several variables (e.g. all age groups 65 and
      over, male and female), else null. Sums are computed exactly; never ask the answer step to add.
  "unanswerable": true if no codebook variable fits, else false
  "combination": true when the question combines characteristics and no single variable here covers
      all of them together (set unanswerable true as well), else false
Default geo_level to "place" unless the question is about neighborhoods, tracts or block groups.

Question: {question}"""


def parse_question(question: str, codebook: pd.DataFrame, city: str, year: int, llm) -> dict:
    lines = "\n".join(f"{r.variable_code} | {r.sub_theme} | {r.universe} | {r.label}"
                      for r in codebook.itertuples())
    raw = llm(PARSE_PROMPT.format(city=city, year=year, codebook=lines,
                                  max_vars=MAX_VARS, question=question))
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise GeminiUnavailable("Gemini sent back an unreadable reply; please try again.") from e
    return validate_filters(parsed, codebook)


ROUTE_PROMPT = """A question about US Census ACS data for {city} isn't covered by the '{topic}' topic.
Which of these topics most likely covers it? Prefer the topic whose tables mention every
characteristic in the question together (e.g. "Poverty Status ... by Language" for Spanish speakers
in poverty). If several fit equally, prefer one marked [downloaded].
{topics}
Reply with the topic name only, or none if no topic fits.

Question: {question}"""


def route_topic(question: str, city: str, topic: str, topics: dict, llm) -> str | None:
    """Ask which other topic covers a question; only a listed topic name is accepted."""
    if not topics:
        return None
    catalog = "\n".join(f"  {t}: {about}" for t, about in topics.items())
    reply = (llm(ROUTE_PROMPT.format(city=city, topic=topic, topics=catalog, question=question)) or "")
    reply = reply.strip().strip("`'\".").lower()
    return reply if reply in topics else None


def validate_filters(f: dict, codebook: pd.DataFrame) -> dict:
    """Keep only values the codebook and schema allow; this is the trust boundary."""
    known = set(codebook["variable_code"])
    codes = [c for c in f.get("variable_codes") or [] if c in known][:MAX_VARS]
    level = f.get("geo_level") if f.get("geo_level") in GEO_LEVELS else "place"
    order = f.get("order") if f.get("order") in ("asc", "desc") else None
    top_n = f.get("top_n")
    top_n = min(int(top_n), MAX_ROWS) if isinstance(top_n, (int, float)) and top_n > 0 else None
    geoids = [str(g) for g in f.get("geoids") or []][:50]
    den = f.get("denominator")
    # A share is only meaningful against a total from the same table (same universe).
    if den not in known or not codes or table(den) != table(codes[0]) or den in codes:
        den = None
    # Summing only makes sense for 2+ variables of one table (same universe, no double counting
    # across tables).
    agg = "sum" if (f.get("aggregate") == "sum" and len(codes) > 1
                    and len({table(c) for c in codes}) == 1) else None
    return {"variable_codes": codes, "geo_level": level, "geoids": geoids, "order": order,
            "top_n": top_n, "denominator": den, "aggregate": agg,
            "unanswerable": bool(f.get("unanswerable")) or not codes,
            "combination": f.get("combination") is True}


def topic_catalog(exclude: str, config_dir: Path = ROOT / "config" / "topics",
                  downloaded: set = frozenset()) -> dict:
    """Other topic slugs -> the group labels they cover, so a miss can point to the right topic.

    Topics whose CSVs are already downloaded are marked, so the model prefers one it can answer from.
    """
    import yaml
    out = {}
    for path in sorted(config_dir.glob("*.yaml")):
        if path.stem == exclude:
            continue
        groups = (yaml.safe_load(path.read_text()) or {}).get("variable_groups") or {}
        mark = "[downloaded] " if path.stem in downloaded else ""
        out[path.stem] = mark + "; ".join(str(g.get("label", k)) for k, g in groups.items())
    return out


def downloaded_topics(city: str, year: int, outputs: Path) -> set:
    """Topics whose city CSVs and codebook both exist (a download in progress has only the CSVs)."""
    base = outputs / city
    if not base.is_dir():
        return set()
    return {d.name for d in base.iterdir()
            if (d / str(year) / "place.csv").exists()
            and (outputs / "codebooks" / f"{d.name}_codebook.csv").exists()}


def cross_tables(topic: str, config_dir: Path = ROOT / "config" / "topics") -> list:
    """Group labels of the topic's cross-tabulations ("Age by Language ..."), for the decline message."""
    import yaml
    path = config_dir / f"{topic}.yaml"
    groups = (yaml.safe_load(path.read_text()) or {}).get("variable_groups") or {} if path.exists() else {}
    return [str(g.get("label", k)) for k, g in groups.items() if " by " in str(g.get("label", ""))]


def table(code: str) -> str:
    return code.split("_")[0]


# ---------------------------------------------------------------------------
# Step 3: filters -> parameterized SQL
# ---------------------------------------------------------------------------

def run_query(con, f: dict) -> pd.DataFrame:
    """Requested rows, plus pct = 100 * value / denominator for same-table variables."""
    codes, den, level = f["variable_codes"], f["denominator"], f["geo_level"]
    key = "pct" if den else "value"
    marks = ",".join("?" * len(codes))
    if f.get("aggregate") == "sum":
        # One SUM row per area. If any part is suppressed (NULL) the total is NULL, not an undercount.
        rank_code = "SUM"
        sql = [
            "WITH d AS (SELECT GEOID, value AS den FROM obs WHERE geo_level = ? AND variable_code = ?),",
            "s AS (SELECT geo_level, GEOID, NAME, 'SUM' AS variable_code,",
            "  'Total of: ' || string_agg(label, '; ' ORDER BY variable_code) AS label,",
            "  CASE WHEN count(value) = count(*) THEN sum(value) END AS value",
            f"  FROM obs WHERE geo_level = ? AND variable_code IN ({marks}) GROUP BY geo_level, GEOID, NAME),",
            "scored AS (SELECT s.*, round(100 * s.value / nullif(d.den, 0), 1) AS pct",
            "  FROM s LEFT JOIN d USING (GEOID))",
            "SELECT * FROM scored WHERE TRUE",
        ]
        params: list = [level, den, level, *codes]
    else:
        rank_code = codes[0]
        wanted = codes + ([den] if den else [])
        sql = [
            "WITH d AS (SELECT GEOID, value AS den FROM obs WHERE geo_level = ? AND variable_code = ?),",
            "scored AS (SELECT o.geo_level, o.GEOID, o.NAME, o.variable_code, o.label, o.value,",
            "  CASE WHEN split_part(o.variable_code, '_', 1) = ? AND o.variable_code <> ?",
            "       THEN round(100 * o.value / nullif(d.den, 0), 1) END AS pct",
            "  FROM obs o LEFT JOIN d USING (GEOID)",
            f"  WHERE o.geo_level = ? AND o.variable_code IN ({','.join('?' * len(wanted))}))",
            "SELECT * FROM scored WHERE TRUE",
        ]
        params = [level, den, table(den) if den else None, den, level, *wanted]
    if f["geoids"]:
        # A bare tract number like "2503" or "2503.01" matches the GEOID or appears in NAME.
        sql.append("AND (" + " OR ".join(["GEOID = ? OR NAME ILIKE ?"] * len(f["geoids"])) + ")")
        for g in f["geoids"]:
            params += [g, f"%{g}%"]
    order = ""
    if f["order"]:
        # Rank areas by the first requested variable (its share when a denominator is set),
        # and return them in rank order with the ranking variable first.
        direction = "DESC" if f["order"] == "desc" else "ASC"
        sql.append(f"AND GEOID IN (SELECT GEOID FROM scored WHERE variable_code = ? AND {key} IS NOT NULL "
                   f"ORDER BY {key} {direction} LIMIT ?)")
        params += [rank_code, f["top_n"] or 5]
        order = f"CASE WHEN variable_code = ? THEN 0 ELSE 1 END, {key} {direction}, "
        params.append(rank_code)
    sql.append(f"ORDER BY {order}GEOID, variable_code LIMIT ?")
    params.append(MAX_ROWS * MAX_VARS)
    return con.execute(" ".join(sql), params).df()


# ---------------------------------------------------------------------------
# Step 4: rows -> grounded answer
# ---------------------------------------------------------------------------

ANSWER_PROMPT = """Answer the question using ONLY these ACS {year} 5-year estimates for {city}.
Answer the way a helpful librarian would, in 1-3 plain sentences, starting with the answer itself
(no greeting),
e.g. "The total population of Lawrence is 88,067." No headings, no "Label:"/"Geography:" lines,
no variable codes or GEOIDs. For a single tract say "Census tract 2502". When several areas are
listed, say "census tracts" once and then give only the numbers, in rank order, e.g.
"The census tracts with the highest share of non-citizens are 2505 (41.7%), 2516 (33.9%) and
2503 (31.6%)." Copy each number exactly as given (keep the commas), and say plainly if the rows do not answer the question. Blank means suppressed or not available.
If the question combines characteristics and the rows cover only some of them, say which part the
data doesn't cover and give no number for the combination.

Question: {question}

These rows are the complete, already-filtered result of: {scope}

Rows (geo_level, GEOID, NAME, variable_code, label, value, pct). pct is value as a percent of the
denominator row, computed exactly; quote it rather than recomputing. A SUM row is the exact total
of the variables named in its label: quote its value, never add numbers yourself:
{rows}"""


def describe(f: dict) -> str:
    """Plain-English scope of the query, so the model trusts a ranked subset."""
    s = f"variables {', '.join(f['variable_codes'])} at {f['geo_level']} level"
    if f["geoids"]:
        s += f", limited to {', '.join(f['geoids'])}"
    if f.get("aggregate") == "sum":
        s += "; summed into one SUM row per area (exact total)"
    if f["denominator"]:
        s += f"; pct = % of {f['denominator']}"
    if f["order"]:
        word = "highest" if f["order"] == "desc" else "lowest"
        by = "pct of " if f["denominator"] else ""
        what = "SUM" if f.get("aggregate") == "sum" else f["variable_codes"][0]
        s += f"; the {f['top_n'] or 5} areas with the {word} {by}{what} out of all areas, sorted"
    return s


def for_prompt(rows: pd.DataFrame) -> str:
    """Rows as tab-separated text with readable numbers: 88067.0 -> 88,067, 31.5 stays 31.5."""
    def fmt(v):
        return "" if pd.isna(v) else f"{v:,.0f}" if float(v).is_integer() else f"{v:,}"
    out = rows.copy()
    out["value"] = out["value"].map(fmt)
    return out.to_csv(index=False, sep="\t")  # tabs: no quotes around "88,067"


def ask(question: str, city: str = "lawrence", topic: str = "demographics", year: int = 2022,
        llm=None, outputs: Path = ROOT / "outputs", _hop: bool = True) -> dict:
    llm = llm or gemini()
    con, codebook = load_db(city, topic, year, outputs)
    have = downloaded_topics(city, year, outputs)
    filters = parse_question(question, codebook, city, year, llm)
    if filters["unanswerable"]:
        # Only the first topic asks where else to look; after one hop the answer is final.
        other = route_topic(question, city, topic, topic_catalog(topic, downloaded=have), llm) if _hop else None
        filters["suggest_topic"] = other
        if other in have and _hop:
            return ask(question, city, other, year, llm, outputs, _hop=False)  # one hop only
        if other and other not in have:
            answer = (f"The {topic} data doesn't cover that question. It's likely in the '{other}' "
                      f"topic. Download it with `python main.py --city {city} --topic {other} "
                      f"--year {year} --geo all`, then ask again.")
        elif filters["combination"]:
            answer = ("The Census doesn't publish those characteristics together, so that number is "
                      "not available, and adding up or multiplying separate totals would only be a guess.")
            crossed = cross_tables(topic)
            if crossed:
                answer += f"\n\nCombinations published in the {topic} data:\n" + "".join(f"\n- {c}" for c in crossed)
        else:
            answer = f"The {topic} data doesn't cover that question."
        return {"filters": filters, "rows": 0, "topic": topic, "answer": answer, "data": None}
    rows = run_query(con, filters)
    answer = llm(ANSWER_PROMPT.format(year=year, city=city, question=question,
                                      scope=describe(filters), rows=for_prompt(rows)))
    answer = (answer or "").strip() or "Sorry, no answer came back from Gemini; please try again."
    return {"filters": filters, "rows": len(rows), "topic": topic, "answer": answer, "data": rows}


def _net_errors() -> tuple:
    """Connection/timeout errors of whichever HTTP library the Gemini SDK uses (httpx2 or httpx)."""
    import importlib
    out = []
    for name in ("httpx2", "httpx"):
        try:
            out.append(importlib.import_module(name).TransportError)
        except (ImportError, AttributeError):
            pass
    return tuple(out)


class GeminiUnavailable(RuntimeError):
    """Gemini kept failing (overloaded, rate limited or unreachable) after our retries."""


RETRY_WAITS = (3, 8, 15)  # seconds between attempts; 4 attempts in all


def gemini(waits=RETRY_WAITS, sleep=None):
    """Return a prompt -> text function backed by Gemini.

    With GOOGLE_CLOUD_PROJECT set (environment or .env) it uses Vertex AI with the service-account key
    in GOOGLE_APPLICATION_CREDENTIALS, which bills the team's project instead of a free-tier quota;
    otherwise GEMINI_API_KEY.

    Overload (503), rate-limit (429) and connection errors are retried a few times with a message
    on stderr. The SDK makes a single attempt by default, so one overload used to end in a traceback;
    attempts=1 is set explicitly so SDK retries never stack on top of these.
    """
    import sys
    import time

    from dotenv import load_dotenv
    from google import genai
    from google.auth.exceptions import GoogleAuthError
    from google.genai import errors, types

    load_dotenv(ROOT / ".env")
    opts = types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1))
    project, key = os.getenv("GOOGLE_CLOUD_PROJECT"), os.getenv("GEMINI_API_KEY")
    if project:
        client = genai.Client(vertexai=True, project=project, http_options=opts,
                              location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"))
        model = os.getenv("GEMINI_MODEL") or VERTEX_MODEL
    elif key:
        client = genai.Client(api_key=key, http_options=opts)
        model = os.getenv("GEMINI_MODEL") or API_KEY_MODEL
    else:
        raise GeminiUnavailable("No Gemini access: set GOOGLE_CLOUD_PROJECT (Vertex AI) or "
                                "GEMINI_API_KEY in .env.")
    cfg = types.GenerateContentConfig(temperature=0)
    sleep = sleep or time.sleep

    def call(prompt):
        for i, wait in enumerate((*waits, None)):
            try:
                return client.models.generate_content(model=model, contents=prompt, config=cfg).text
            except GoogleAuthError as e:  # missing, unreadable or revoked service-account key
                raise GeminiUnavailable(f"Vertex AI sign-in failed ({e}); check "
                                        "GOOGLE_APPLICATION_CREDENTIALS.") from e
            except (errors.APIError, *_net_errors()) as e:
                code = getattr(e, "code", None)
                transient = code in (429, 500, 503, 504) or not isinstance(e, errors.APIError)
                if code in (403, 404):  # no access to the project, or a model name it doesn't serve
                    raise GeminiUnavailable(f"Gemini refused the request ({code}: {e.message}); check "
                                            "GEMINI_MODEL and the project's access.") from e
                if not transient:
                    raise
                why = {429: "Gemini's rate limit was reached", 503: "Gemini is overloaded"}.get(
                    code, "Gemini is not responding")
                if wait is None:
                    raise GeminiUnavailable(f"{why}; please try again in a minute.") from e
                print(f"{why}; retrying in {wait}s ({i + 1}/{len(waits)})…", file=sys.stderr)
                sleep(wait)
    return call


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("question")
    p.add_argument("--city", default="lawrence")
    p.add_argument("--topic", default="demographics")
    p.add_argument("--year", type=int, default=2022)
    p.add_argument("--show-filters", action="store_true")
    a = p.parse_args()
    try:
        result = ask(a.question, a.city, a.topic, a.year)
    except GeminiUnavailable as e:
        raise SystemExit(f"Sorry, no answer: {e}")
    if a.show_filters:
        print(json.dumps(result["filters"], indent=2), f"\n({result['rows']} rows)\n")
    print(result["answer"])


if __name__ == "__main__":
    main()
