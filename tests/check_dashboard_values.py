"""Dashboard numbers vs the downloaded CSVs, in the city, all-tracts and single-tract views.

Needs the Lawrence 2022 downloads (README, Step 2); skips when they are missing. Takes about a minute.
Run from the repo root:  python tests/check_dashboard_values.py
Exit 1 lists every metric that differs from the value computed here straight from the CSVs.
"""
import base64, json, sys
from pathlib import Path
import numpy as np, pandas as pd
from streamlit.testing.v1 import AppTest
O = Path("outputs/lawrence")
NEED = ["commuting", "demographics", "economic", "health", "housing", "income_poverty", "internet_access"]
if any(not (O / t / "2022" / "place.csv").exists() for t in NEED):
    print("skip: download these topics first:", ", ".join(NEED)); sys.exit(0)
def csv(t, lv): return pd.read_csv(O / t / "2022" / f"{lv}.csv", dtype={"GEOID": str})
def money(v): return "—" if pd.isna(v) else f"${int(v):,}"
def pct(n, d): return f"{100 * n / d:.1f}%"
def expected(view):
    lv = "place" if view != "Tract 2501" else "tract"
    def r(t):
        d = csv(t, lv)
        return d.iloc[0] if lv == "place" else d[d["NAME"].str.contains("Census Tract 2501;")].iloc[0]
    com, hl, net, inc, eco, dem, hou = r("commuting"), r("health"), r("internet_access"), r("income_poverty"), r("economic"), r("demographics"), r("housing")
    dis = [f"B18101_{n:03d}E" for n in (4, 7, 10, 13, 16, 19, 23, 26, 29, 32, 35, 38)]
    occ = [(3, 39), (19, 55), (27, 63), (30, 66), (34, 70)]
    e = {
        "Mean Travel Time": f"{com['B08013_001E'] / com['B08303_001E']:.1f} min",
        "With a Disability": pct(sum(hl[c] for c in dis), hl["B18101_001E"]),
        "Deep Poverty (< 50%)": pct(inc["C17002_002E"], inc["C17002_001E"]),
        "Income < $20k": pct(net["B28004_005E"] + net["B28004_009E"], net["B28004_002E"] + net["B28004_006E"]),
        "Income $20k–$75k": pct(sum(net[f"B28004_{n:03d}E"] for n in (13, 17, 21)), sum(net[f"B28004_{n:03d}E"] for n in (10, 14, 18))),
        "Income $75k+": pct(net["B28004_025E"], net["B28004_022E"]),
        "Median Age": f"{dem['B01002_001E']:.1f}",
        "Median HH Income": money(inc['B19013_001E']),
        "Below Poverty": pct(inc["B17001_002E"], inc["B17001_001E"]),
        "Median Gross Rent": money(hou['B25064_001E']),
        "Median Home Value": money(hou['B25077_001E']),
        "Median Earnings — Male": money(eco['B20002_002E']),
        "Median Earnings — Female": money(eco['B20002_003E']),
    }
    occ_e = [round(100 * (eco[f"C24010_{m:03d}E"] + eco[f"C24010_{f:03d}E"]) / eco["C24010_001E"], 1) for m, f in occ]
    return e, occ_e
def run(view):
    at = AppTest.from_file(str(Path.cwd() / (sys.argv[1] if len(sys.argv) > 1 else "dashboard.py")), default_timeout=180).run()
    if view != "City Total":
        at = at.sidebar.radio[0].set_value("Census Tract").run()
        sb = at.sidebar.selectbox[0]
        at = sb.set_value(sb.options[0 if view == "All tracts" else 1]).run()
    return at
bad = 0
for view in ["City Total", "All tracts", "Tract 2501"]:
    at = run(view)
    shown = {}
    for m in at.metric:
        shown.setdefault(m.label, m.value)   # first occurrence (key-metrics row comes first)
    exp, occ_e = expected("City Total" if view == "All tracts" else view)
    print(f"== {view}: exceptions={len(at.exception)}")
    bad += len(at.exception)
    for k, v in exp.items():
        ok = shown.get(k) == v
        # all-tracts counts are sums of tracts; they equal the city's because the tracts make up the city
        bad += not ok
        print(f"   {'ok ' if ok else 'BAD'} {k:26} shown {shown.get(k)!s:14} expected {v}")
    occ_chart = [c for c in at.get("plotly_chart") if "Occupation" in json.dumps(json.loads(c.proto.spec)["layout"].get("title", {}))]
    tr = json.loads(occ_chart[0].proto.spec)["data"][0]
    shown_occ = [float(t.rstrip("%")) for t in tr["text"]]
    ok = shown_occ == occ_e; bad += not ok
    print(f"   {'ok ' if ok else 'BAD'} occupation shares shown {shown_occ} expected {occ_e} (sum {sum(occ_e):.1f})")
    empty = []
    for c in at.get("plotly_chart"):
        spec = json.loads(c.proto.spec)
        vals = []
        for t in spec.get("data", []):
            for key in ("x", "y", "values"):
                v = t.get(key)
                if isinstance(v, dict) and "bdata" in v: v = np.frombuffer(base64.b64decode(v["bdata"]), dtype=np.dtype(v["dtype"])).tolist()
                vals += [x for x in (v or []) if isinstance(x, (int, float)) and x]
        if not vals: empty.append((spec.get("layout", {}).get("title") or {}).get("text", "?"))
    print(f"   charts={len(at.get('plotly_chart'))} empty={empty}")
    bad += len(empty)
print("BAD total:", bad); sys.exit(1 if bad else 0)
