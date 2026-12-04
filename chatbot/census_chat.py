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
and put GEMINI_API_KEY=... in the repo's .env.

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
# gemini-2.5-flash (used by the police assistant) is closed to new API keys as of Dec 2026.
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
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


# ---------------------------------------------------------------------------
# Step 1-2: question -> validated filters
# ---------------------------------------------------------------------------

PARSE_PROMPT = """You turn a question about US Census ACS data for {city} ({year}) into JSON filters.
Pick variable codes ONLY from this codebook (code | sub-theme | label):
{codebook}

Return only JSON with these keys:
  "variable_codes": list of 1-{max_vars} codes from the codebook that answer the question
  "geo_level": "place" (whole city), "tract" (census tracts) or "block_group"
  "geoids": list of specific GEOIDs or tract numbers the user named, else []
  "order": "desc", "asc" or null (use when the user asks for most/least/top/bottom)
  "top_n": integer or null
  "denominator": when the user asks for a share, percent, proportion or rate: the code of the
      matching total from the SAME table (usually that table's _001E "Total" row), else null
  "unanswerable": true if no codebook variable fits, else false
Default geo_level to "place" unless the question is about neighborhoods, tracts or block groups.

Question: {question}"""


def parse_question(question: str, codebook: pd.DataFrame, city: str, year: int, llm) -> dict:
    lines = "\n".join(f"{r.variable_code} | {r.sub_theme} | {r.label}" for r in codebook.itertuples())
    raw = llm(PARSE_PROMPT.format(city=city, year=year, codebook=lines,
                                  max_vars=MAX_VARS, question=question))
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    return validate_filters(json.loads(raw), codebook)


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
    if den not in known or not codes or table(den) != table(codes[0]) or den == codes[0]:
        den = None
    return {"variable_codes": codes, "geo_level": level, "geoids": geoids, "order": order,
            "top_n": top_n, "denominator": den,
            "unanswerable": bool(f.get("unanswerable")) or not codes}


def table(code: str) -> str:
    return code.split("_")[0]


# ---------------------------------------------------------------------------
# Step 3: filters -> parameterized SQL
# ---------------------------------------------------------------------------

def run_query(con, f: dict) -> pd.DataFrame:
    """Requested rows, plus pct = 100 * value / denominator for same-table variables."""
    codes, den, level = f["variable_codes"], f["denominator"], f["geo_level"]
    wanted = codes + ([den] if den else [])
    key = "pct" if den else "value"
    sql = [
        "WITH d AS (SELECT GEOID, value AS den FROM obs WHERE geo_level = ? AND variable_code = ?),",
        "scored AS (SELECT o.geo_level, o.GEOID, o.NAME, o.variable_code, o.label, o.value,",
        "  CASE WHEN split_part(o.variable_code, '_', 1) = ? AND o.variable_code <> ?",
        "       THEN round(100 * o.value / nullif(d.den, 0), 1) END AS pct",
        "  FROM obs o LEFT JOIN d USING (GEOID)",
        f"  WHERE o.geo_level = ? AND o.variable_code IN ({','.join('?' * len(wanted))}))",
        "SELECT * FROM scored WHERE TRUE",
    ]
    params: list = [level, den, table(den) if den else None, den, level, *wanted]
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
        params += [codes[0], f["top_n"] or 5]
        order = f"CASE WHEN variable_code = ? THEN 0 ELSE 1 END, {key} {direction}, "
        params.append(codes[0])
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

Question: {question}

These rows are the complete, already-filtered result of: {scope}

Rows (geo_level, GEOID, NAME, variable_code, label, value, pct). pct is value as a percent of the
denominator row, computed exactly; quote it rather than recomputing:
{rows}"""


def describe(f: dict) -> str:
    """Plain-English scope of the query, so the model trusts a ranked subset."""
    s = f"variables {', '.join(f['variable_codes'])} at {f['geo_level']} level"
    if f["geoids"]:
        s += f", limited to {', '.join(f['geoids'])}"
    if f["denominator"]:
        s += f"; pct = % of {f['denominator']}"
    if f["order"]:
        word = "highest" if f["order"] == "desc" else "lowest"
        by = "pct of " if f["denominator"] else ""
        s += f"; the {f['top_n'] or 5} areas with the {word} {by}{f['variable_codes'][0]} out of all areas, sorted"
    return s


def for_prompt(rows: pd.DataFrame) -> str:
    """Rows as tab-separated text with readable numbers: 88067.0 -> 88,067, 31.5 stays 31.5."""
    def fmt(v):
        return "" if pd.isna(v) else f"{v:,.0f}" if float(v).is_integer() else f"{v:,}"
    out = rows.copy()
    out["value"] = out["value"].map(fmt)
    return out.to_csv(index=False, sep="\t")  # tabs: no quotes around "88,067"


def ask(question: str, city: str = "lawrence", topic: str = "demographics", year: int = 2022,
        llm=None, outputs: Path = ROOT / "outputs") -> dict:
    llm = llm or gemini()
    con, codebook = load_db(city, topic, year, outputs)
    filters = parse_question(question, codebook, city, year, llm)
    if filters["unanswerable"]:
        return {"filters": filters, "rows": 0,
                "answer": f"The {topic} data doesn't cover that question."}
    rows = run_query(con, filters)
    answer = llm(ANSWER_PROMPT.format(year=year, city=city, question=question,
                                      scope=describe(filters), rows=for_prompt(rows)))
    return {"filters": filters, "rows": len(rows), "answer": answer.strip()}


def gemini():
    """Return a prompt -> text function backed by Gemini (key from GEMINI_API_KEY or .env)."""
    from dotenv import load_dotenv
    from google import genai
    from google.genai import types

    load_dotenv(ROOT / ".env")
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    cfg = types.GenerateContentConfig(temperature=0)
    return lambda prompt: client.models.generate_content(model=MODEL, contents=prompt, config=cfg).text


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("question")
    p.add_argument("--city", default="lawrence")
    p.add_argument("--topic", default="demographics")
    p.add_argument("--year", type=int, default=2022)
    p.add_argument("--show-filters", action="store_true")
    a = p.parse_args()
    result = ask(a.question, a.city, a.topic, a.year)
    if a.show_filters:
        print(json.dumps(result["filters"], indent=2), f"\n({result['rows']} rows)\n")
    print(result["answer"])


if __name__ == "__main__":
    main()
