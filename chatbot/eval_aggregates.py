"""Live evaluation of aggregate questions: 46 questions whose answer is one figure for several variables or several
areas (residents 65 and over, the average census tract, how many tracts have more than 5,000 residents), each checked
against a value computed directly from the CSVs with pandas (not through the chatbot's SQL).

Set up as for chatbot/eval_chat.py, whose grading it reuses. Six income questions need the income_poverty topic and
one household-size question needs housing; without them, those questions expect the "download it" decline:
    python main.py --city lawrence --topic income_poverty --year 2022 --geo all
    python -m chatbot.eval_aggregates [outputs/eval_aggregates.jsonl]

Makes about 110 Gemini calls; overload/quota errors are retried, so a run can take 5-20 minutes.
"""
import json, re, sys, time

import pandas as pd
from chatbot import census_chat as cc, eval_chat
from chatbot.eval_chat import AGE65, B, P, T, _q, if_have, pct, place, retrying, top, tr

def areas(topic, level):
    return pd.read_csv(f"outputs/lawrence/{topic}/2022/{level}.csv", dtype={"GEOID": str})

b01 = lambda nums: [f"B01001_{i:03d}E" for i in nums]
UNDER18 = b01(list(range(3, 7)) + list(range(27, 31)))
A18_64 = b01(list(range(7, 20)) + list(range(31, 44)))
F65 = b01(range(44, 50))
POP, AGE, HISP, HTOT, INC = "B01001_001E", "B01002_001E", "B03001_003E", "B03001_001E", "B19013_001E"
U25, O100 = [f"B19001_{i:03d}E" for i in range(2, 6)], [f"B19001_{i:03d}E" for i in range(14, 18)]
T["a65"], T["u18"] = T[AGE65].sum(axis=1), T[UNDER18].sum(axis=1)
T["u18_pct"] = 100 * T.u18 / T[POP]
B["a65"] = B[AGE65].sum(axis=1)

# (id, kind, question, expected). kind as in eval_chat, plus set = exactly these tracts are named, in any order.
CASES = [
    # Sums of several variables in one area (the "aggregate": "sum" filter).
    ("v_65_city", "num", "How many Lawrence residents are 65 or older?", [P[AGE65].sum()]),
    ("v_u18_city", "num", "How many people under 18 live in Lawrence?", [P[UNDER18].sum()]),
    ("v_18_64_city", "num", "How many Lawrence residents are aged 18 to 64?", [P[A18_64].sum()]),
    ("v_f65_city", "num", "How many women aged 65 and over live in Lawrence?", [P[F65].sum()]),
    ("v_65_pct", "num", "What percent of Lawrence residents are 65 or older?", [pct(P[AGE65].sum(), P[POP])]),
    ("v_65_top3", "rank", "Which 3 census tracts have the most residents aged 65 or older?", top(T, "a65", 3)),
    ("v_u18_share_top", "rank", "Which census tract has the highest share of residents under 18?",
     top(T, "u18_pct", 1)),
    ("v_u18_tract", "num", "How many residents of census tract 2516 are under 18?", [tr("2516")[UNDER18].sum()]),
    ("v_65_bg_top", "num", "How many residents aged 65 or older live in the block group with the most of them?",
     [B.a65.max()]),
    ("v_inc_u25", *_q("How many households in Lawrence have an income under $25,000?",
        *if_have("income_poverty", "num", lambda: [place("income_poverty")[U25].sum()]))),
    ("v_inc_o100_pct", *_q("What share of Lawrence households earn $100,000 or more?",
        *if_have("income_poverty", "num", lambda: [pct(place("income_poverty")[O100].sum(),
                                                       place("income_poverty").B19001_001E)]))),
    # One figure across areas: a total, average, median or count, or the areas past a number.
    ("a_sum2", "num", "What is the combined population of census tracts 2501 and 2502?",
     [tr("2501")[POP] + tr("2502")[POP]]),
    ("a_sum4", "num", "What is the total population of census tracts 2501, 2502, 2503 and 2504 combined?",
     [sum(tr(n)[POP] for n in ("2501", "2502", "2503", "2504"))]),
    ("a_avg_pop", "num", "What is the average population of a census tract in Lawrence?", [T[POP].mean()]),
    ("a_avg_age", "num", "What is the average of the median ages of Lawrence's census tracts?", [T[AGE].mean()]),
    ("a_count_tracts", "num", "How many census tracts are there in Lawrence?", [len(T)]),
    ("a_count_bg", "num", "How many block groups are there in Lawrence?", [len(B)]),
    ("a_count_gt5000", "num", "How many census tracts in Lawrence have more than 5,000 residents?",
     [(T[POP] > 5000).sum()]),
    ("a_count_age_lt30", "num", "How many census tracts have a median age under 30?", [(T[AGE] < 30).sum()]),
    ("a_which_gt5500", "set", "Which census tracts have more than 5,500 residents?", set(T.tract[T[POP] > 5500])),
    ("a_range", "num", "What is the difference in population between the most and least populous census tracts?",
     [T[POP].max() - T[POP].min()]),
    ("a_top3_total", "num", "How many people in total live in the three most populous census tracts?",
     [T[POP].nlargest(3).sum()]),
    ("a_median_pop", "num", "What is the median population of Lawrence's census tracts?", [T[POP].median()]),
    ("a_min", "num", "How many people live in the least populous census tract?", [T[POP].min()]),
    ("a_max_bg", "num", "What is the population of the most populous block group in Lawrence?", [B[POP].max()]),
    ("a_sum_of_sums", "num", "How many residents aged 65 or older live in census tracts 2501, 2502 and 2503 combined?",
     [sum(tr(n)[AGE65].sum() for n in ("2501", "2502", "2503"))]),
    ("a_pct_combined", "num",
     "What percent of the combined population of census tracts 2501 and 2502 is Hispanic or Latino?",
     [pct(tr("2501")[HISP] + tr("2502")[HISP], tr("2501")[HTOT] + tr("2502")[HTOT])]),
    ("a_all_tracts_total", "num",
     "Adding up all the census tracts, how many Hispanic or Latino residents does Lawrence have?", [T[HISP].sum()]),
    ("a_avg_income", *_q("What is the average median household income across Lawrence's census tracts?",
        *if_have("income_poverty", "num", lambda: [areas("income_poverty", "tract")[INC].mean()]))),
    ("a_count_inc", *_q("How many census tracts have a median household income above $60,000?",
        *if_have("income_poverty", "num", lambda: [(areas("income_poverty", "tract")[INC] > 60000).sum()]))),
    ("a_which_pct", "set", "Which census tracts are more than 85% Hispanic or Latino?", set(T.tract[T.hisp_pct > 85])),
    ("a_count_pct", "num", "How many census tracts are more than 80% Hispanic or Latino?", [(T.hisp_pct > 80).sum()]),
    ("a_avg_bg", "num", "What is the average population of a block group in Lawrence?", [B[POP].mean()]),
    ("a_sum_thresh", "num", "How many people in total live in census tracts that have more than 6,000 residents?",
     [T[POP][T[POP] > 6000].sum()]),
    ("a_count_bg_inc", *_q("How many block groups have a median household income above $60,000?",
        *if_have("income_poverty", "num", lambda: [(areas("income_poverty", "block_group")[INC] > 60000).sum()]))),
    ("a_least3_total", "num", "What is the combined population of the 3 least populous census tracts?",
     [T[POP].nsmallest(3).sum()]),
    ("a_hh_sum2", "num", "How many households are there in census tracts 2507 and 2508 combined?",
     [tr("2507").B11001_001E + tr("2508").B11001_001E]),
    ("a_es_sum2", "num", "¿Cuántas personas viven en total en los tracts 2501 y 2502?",
     [tr("2501")[POP] + tr("2502")[POP]]),
    ("a_noncit_pooled", "num", "Across all census tracts combined, what percent of residents are not U.S. citizens?",
     [pct(T.B05001_006E.sum(), T.B05001_001E.sum())]),
    ("a_count_small_bg", "num", "How many block groups have fewer than 1,000 residents?", [(B[POP] < 1000).sum()]),
    # City figures and plain tract lists: must stay lookups, never a figure computed over the tracts.
    ("g_pop", "num", "What is the total population of Lawrence?", [P[POP]]),
    ("g_med_age", "num", "What is the median age in Lawrence?", [P[AGE]]),
    ("g_income", *_q("What is the median household income in Lawrence?",
        *if_have("income_poverty", "num", lambda: [place("income_poverty")[INC]]))),
    ("g_hh_size", *_q("What is the average household size in Lawrence?",
        *if_have("housing", "num", lambda: [place("housing").B25010_001E]))),
    ("g_each", "set", "What is the population of each census tract?", set(T.tract)),
    ("g_top3", "rank", "Which 3 census tracts have the most residents?", top(T, POP, 3)),
]

def grade(kind, exp, ans):
    if kind == "set":
        found = set(re.findall(r"\b(25\d\d(?:\.\d\d)?)\b", ans))
        return found == exp, "ok" if found == exp else f"got {sorted(found)} want {sorted(exp)}"
    return eval_chat.grade(kind, exp, ans)

if __name__ == "__main__":
    out = open(sys.argv[1] if len(sys.argv) > 1 else "outputs/eval_aggregates.jsonl", "w")
    llm = retrying(cc.gemini())
    passed = 0
    for cid, kind, q, exp in CASES:
        t0 = time.time()
        try:
            r = cc.ask(q, llm=llm)
            ans, filt = r["answer"], r["filters"]
        except Exception as e:
            ans, filt = f"ERROR {type(e).__name__}: {str(e)[:120]}", None
        exp = [float(x) for x in exp] if kind == "num" else exp
        ok, why = grade(kind, exp, ans)
        passed += ok
        rec = {"id": cid, "kind": kind, "q": q,
               "expected": [sorted(s) for s in exp] if kind == "rank" else sorted(exp) if kind == "set" else exp,
               "answer": ans, "filters": filt, "pass": ok, "why": why, "sec": round(time.time() - t0, 1)}
        out.write(json.dumps(rec, default=str) + "\n"); out.flush()
        print(f"{'PASS' if ok else 'FAIL'} {cid:20} {why}", flush=True)
    print(f"\n{passed}/{len(CASES)} passed")
