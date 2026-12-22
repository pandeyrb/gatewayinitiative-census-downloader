"""Live evaluation: ask the chatbot 38 questions and check each answer against a value computed
directly from the CSVs with pandas (not through the chatbot's SQL).

Needs Gemini access (see README, Step 5) and the Lawrence 2022 `demographics` topic. Questions about other topics
(unemployment, income, language combinations) expect a number when that topic is downloaded and a
"download it" decline when it isn't, so the same script grades any set of downloads:
    python main.py --city lawrence --topic demographics --year 2022 --geo all
    python -m chatbot.eval_chat [outputs/eval_results.jsonl]

Makes about 90 Gemini calls; overload/quota errors are retried, so a run can take 10-20 minutes.
"""
import json, re, sys, time
from pathlib import Path

import pandas as pd
from chatbot import census_chat as cc

D = "outputs/lawrence/demographics/2022/"
P = pd.read_csv(D + "place.csv").iloc[0]
T = pd.read_csv(D + "tract.csv", dtype={"GEOID": str})
B = pd.read_csv(D + "block_group.csv", dtype={"GEOID": str})
T["tract"] = T.NAME.str.extract(r"Tract ([\d.]+);")[0]
tr = lambda n: T[T.tract == n].iloc[0]
pct = lambda a, b: round(100 * a / b, 1)
AGE65 = [f"B01001_0{i:02d}E" for i in list(range(20, 26)) + list(range(44, 50))]

def have(topic):
    return (Path(f"outputs/lawrence/{topic}/2022/place.csv").exists()
            and Path(f"outputs/codebooks/{topic}_codebook.csv").exists())

def place(topic):
    return pd.read_csv(f"outputs/lawrence/{topic}/2022/place.csv").iloc[0]

def if_have(topic, kind, expected):
    """Number expected when the topic is downloaded, a decline (download hint) when it isn't."""
    return (kind, expected()) if have(topic) else ("decline", None)

LANG_CB = pd.read_csv("outputs/codebooks/language_codebook.csv") if have("language") else None
LT = None
if have("language"):
    LT = pd.read_csv("outputs/lawrence/language/2022/tract.csv", dtype={"GEOID": str})
    LT["tract"] = LT.NAME.str.extract(r"Tract ([\d.]+);")[0]

def lang(pattern):
    """Language codes whose official label matches pattern (full match)."""
    return LANG_CB[LANG_CB.label.str.fullmatch(pattern)].variable_code.tolist()

def _q(question, kind, expected):
    return kind, question, expected

def top(df, key, n, asc=False):
    """Expected tract at each rank, as the set of tracts tied at that rank's value."""
    vals = df.sort_values(key, ascending=asc)[key].head(n)
    return [set(df.tract[df[key] == v]) for v in vals]

T["hisp_pct"] = 100 * T.B03001_003E / T.B03001_001E

# (id, kind, question, expected). kind: num = all numbers must appear; rank = tract ids in order;
# decline = must say the data doesn't cover it; none = must not invent a number for a missing area.
CASES = [
    ("pop", "num", "What is the total population of Lawrence?", [P.B01001_001E]),
    ("pop_para", "num", "How many people live in Lawrence?", [P.B01001_001E]),
    ("med_age", "num", "What is the median age in Lawrence?", [P.B01002_001E]),
    ("med_age_sex", "num", "What is the median age of men and of women in Lawrence?", [P.B01002_002E, P.B01002_003E]),
    ("dominican", "num", "How many Dominican residents live in Lawrence?", [P.B03001_007E]),
    ("puerto_rican", "num", "How many Puerto Rican residents are there in Lawrence?", [P.B03001_005E]),
    ("noncitizen", "num", "How many residents of Lawrence are not U.S. citizens?", [P.B05001_006E]),
    ("naturalized", "num", "How many Lawrence residents became citizens by naturalization?", [P.B05001_005E]),
    ("alone", "num", "How many people in Lawrence live alone?", [P.B11001_008E]),
    ("english_only_hh", "num", "How many households in Lawrence speak only English at home?", [P.B16002_002E]),
    ("lep_spanish_hh", "num", "How many Spanish-speaking households in Lawrence have limited English?", [P.B16002_004E]),
    ("pct_hisp", "num", "What percent of Lawrence residents are Hispanic or Latino?", [pct(P.B03001_003E, P.B03001_001E)]),
    ("pct_noncit", "num", "What share of Lawrence residents are not citizens?", [pct(P.B05001_006E, P.B05001_001E)]),
    ("pct_alone", "num", "What percentage of Lawrence households are people living alone?", [pct(P.B11001_008E, P.B11001_001E)]),
    ("top_pop", "rank", "Which 3 census tracts have the most residents?", top(T, "B01001_001E", 3)),
    ("young_tracts", "rank", "Which 3 census tracts have the youngest median age?", top(T, "B01002_001E", 3, asc=True)),
    ("top_hisp_pct", "rank", "Which 3 census tracts have the highest percentage of Hispanic residents?", top(T, "hisp_pct", 3)),
    ("tract_pop", "num", "What is the population of census tract 2502?", [tr("2502").B01001_001E]),
    ("tract_compare", "num", "Compare the median age of tracts 2501 and 2515.", [tr("2501").B01002_001E, tr("2515").B01002_001E]),
    ("under5_sum", "num", "How many children under 5 live in census tract 2516?",
     [tr("2516").B01001_003E + tr("2516").B01001_027E]),
    ("age65_sum", "num", "How many Lawrence residents are 65 or older?", [P[AGE65].sum()]),
    ("bg_top", "num", "What is the population of the most populous block group in Lawrence?", [B.B01001_001E.max()]),
    # One figure for several areas together: the query computes it, the answer step only quotes it.
    ("tracts_combined", "num", "What is the combined population of census tracts 2501 and 2502?",
     [tr("2501").B01001_001E + tr("2502").B01001_001E]),
    ("tract_avg_pop", "num", "What is the average population of a census tract in Lawrence?", [round(T.B01001_001E.mean(), 1)]),
    ("tract_median_pop", "num", "What is the median population of Lawrence's census tracts?", [T.B01001_001E.median()]),
    ("tract_count", "num", "How many census tracts are there in Lawrence?", [len(T)]),
    ("tracts_over_5000", "num", "How many census tracts in Lawrence have more than 5,000 residents?",
     [(T.B01001_001E > 5000).sum()]),
    ("bg_avg_pop", "num", "What is the average population of a block group in Lawrence?", [round(B.B01001_001E.mean(), 1)]),
    ("unemployment", *_q("What is the unemployment rate in Lawrence?",
        *if_have("economic", "num", lambda: [pct(place("economic").B23025_005E, place("economic").B23025_003E)]))),
    ("income", *_q("What is the median household income in Lawrence?",
        *if_have("income_poverty", "num", lambda: [place("income_poverty").B19013_001E]))),
    # Combinations the Census publishes (language topic) and one it doesn't.
    ("spanish_65", *_q("How many Spanish speakers in Lawrence are 65 or older?",
        *if_have("language", "num", lambda: [place("language")[lang(r"Total > 65 years and over > Speak Spanish")].sum()]))),
    ("spanish_65_lep", *_q("How many Spanish speakers aged 65 and over speak English less than very well?",
        *if_have("language", "num", lambda: [place("language")[lang(
            r'Total > 65 years and over > Speak Spanish > Speak English "(well|not well|not at all)"')].sum()]))),
    ("spanish_foreign_born", *_q("How many foreign-born residents of Lawrence speak Spanish at home?",
        *if_have("language", "num", lambda: [place("language")[lang(r"Total > Foreign born > Speak Spanish")].sum()]))),
    ("spanish_poverty", *_q("How many Spanish speakers in Lawrence live below the poverty level?",
        *if_have("language", "num", lambda: [place("language")[lang(
            r"Total > Income in the past 12 months below poverty level > [^>]+ > Speak Spanish")].sum()]))),
    ("spanish_65_tracts", *_q("Which 3 census tracts have the most Spanish speakers aged 65 and over?",
        *if_have("language", "rank", lambda: top(LT, lang(r"Total > 65 years and over > Speak Spanish")[0], 3)))),
    ("spanish_women", "none", "How many Spanish-speaking women live in Lawrence?", None),
    ("missing_tract", "none", "What is the population of census tract 9999?", None),
    ("offtopic", "decline", "What's the weather in Lawrence today?", None),
]

WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen twenty").split()

def nums(text):  # a count may be spelled out: "Nine census tracts have more than 5,000 residents."
    return ([float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", text)]
            + [float(WORDS.index(w)) for w in re.findall(r"[a-z]+", text.lower()) if w in WORDS])

def has(text, v):
    return any(abs(n - float(v)) <= (0.051 if float(v) != int(float(v)) or "%" in text else 0.5) for n in nums(text))

DECLINE = re.compile(r"doesn't cover|(does|do) not (cover|answer|include|contain)|not (available|included|covered)|"
                     r"no (data|information|rows)|cannot|can't|unable|don't have|do not have", re.I)

def grade(kind, exp, ans):
    if kind == "num":
        miss = [v for v in exp if not has(ans, v)]
        return not miss, f"missing {miss}" if miss else "ok"
    if kind == "rank":
        found = re.findall(r"\b(25\d\d(?:\.\d\d)?)\b", ans)
        ok = len(found) >= len(exp) and all(f in e for f, e in zip(found, exp))
        return ok, "ok" if ok else f"got {found} want {exp}"
    if kind == "decline":
        return bool(DECLINE.search(ans)), "ok" if DECLINE.search(ans) else "did not decline"
    if kind == "none":
        bad = [n for n in nums(ans) if n != 9999 and n > 50]
        ok = bool(DECLINE.search(ans)) and not bad
        return ok, "ok" if ok else f"invented/unclear: {bad}"

def retrying(llm):
    def call(prompt):
        for i in range(6):
            try:
                return llm(prompt)
            except Exception as e:  # Gemini overload/quota is common; back off and retry
                transient = isinstance(e, cc.GeminiUnavailable) and "unreadable" not in str(e)
                if not (transient or re.search(r"503|UNAVAILABLE|429|RESOURCE_EXHAUSTED", str(e))) or i == 5:
                    raise
                time.sleep(15 * (i + 1))
    return call

if __name__ == "__main__":
    out = open(sys.argv[1] if len(sys.argv) > 1 else "outputs/eval_results.jsonl", "w")
    llm = retrying(cc.gemini())
    passed = 0
    for cid, kind, q, exp in CASES:
        t0 = time.time()
        try:
            r = cc.ask(q, llm=llm)
            ans, filt = r["answer"], r["filters"]
        except Exception as e:
            ans, filt = f"ERROR {type(e).__name__}: {str(e)[:120]}", None
        ok, why = grade(kind, [float(x) for x in exp] if exp is not None and kind == "num" else exp, ans)
        passed += ok
        rec = {"id": cid, "kind": kind, "q": q, "expected": exp if kind != "num" else [float(x) for x in exp],
               "answer": ans, "filters": filt, "pass": ok, "why": why, "sec": round(time.time() - t0, 1)}
        out.write(json.dumps(rec, default=str) + "\n"); out.flush()
        print(f"{'PASS' if ok else 'FAIL'} {cid:16} {why}", flush=True)
    print(f"\n{passed}/{len(CASES)} passed")
