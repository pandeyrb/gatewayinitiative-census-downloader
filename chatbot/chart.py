"""Charts for the chat page, drawn only from the rows an answer was computed from.

The model never supplies a number here: every bar is a query row, and anything that can't be drawn
honestly (mixed units, one number, too many series) comes back as a one-line reason instead.
Colors are the dataviz reference palette, validated for color-vision deficiency in both modes
(light on #ffffff, dark on Streamlit's #0e1117).
"""
import re
import textwrap

import pandas as pd
import plotly.graph_objects as go

from chatbot.census_chat import ACROSS, LEVEL_SEP, table

# "charter school" and "poverty line" must not match; "graph", "graphic", "plot", "gráfico" must.
CHART_WORDS = re.compile(r"\b(charts?|graphs?|graphics?|plots?|visuali[sz]e|visuali[sz]ation|visually|diagrams?"
                         r"|histograms?|draw|bars|maps?|gr[áa]fic[oa]s?)\b", re.I)
# Forms this page can't draw: it says so and draws bars, instead of silently changing the form.
OTHER_FORMS = re.compile(r"\b(pie|donut|doughnut|maps?|scatter|histograms?|line (?:chart|graph)s?|over time"
                         r"|trend)\b", re.I)
MAX_SERIES = 4  # adjacent bars stay distinguishable for color-blind readers up to 4 hues
LIGHT = {"series": ["#257de0", "#f47230", "#00b894", "#f2a600"],
         "ink": "#191919", "ink2": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2"}
DARK = {"series": ["#338ced", "#e76624", "#00a888", "#d28e05"],
        "ink": "#efefef", "ink2": "#9c9c9c", "grid": "#303030", "axis": "#474747"}
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"


def wants_chart(question: str) -> bool:
    return bool(CHART_WORDS.search(question or ""))


def form_note(question: str) -> str:
    """The note for a chart form the page can't draw (pie, map, trend), or ""."""
    m = OTHER_FORMS.search(question or "")
    if not m:
        return ""
    what = m.group(1).lower()
    if what in ("over time", "trend"):
        return "Only one survey period (2018-2022) is downloaded, so there is no change over time to draw."
    return f"This page draws bar charts only, so the {what.split()[0]} you asked for is shown as bars."


def _area(name: str) -> str:
    """"Census Tract 2505; Essex County; Massachusetts" -> "Tract 2505"."""
    parts = [p.strip().replace("Census Tract ", "Tract ") for p in str(name).split(";")]
    return ", ".join(parts[:2] if parts[0].startswith("Block Group") else parts[:1])


def _short_labels(labels: list[str]) -> list[str]:
    """Drop the label levels every bar shares ("Total: Male: ..."), so the bars read "5 to 9 years"."""
    split = [str(l).split(LEVEL_SEP) for l in labels]
    common = 0
    while all(len(s) > common + 1 and s[common] == split[0][common] for s in split):
        common += 1
    return [LEVEL_SEP.join(s[common:]) for s in split]


def _wrap(text: str, width: int) -> str:
    return "<br>".join(textwrap.wrap(str(text), width)) or str(text)


def _fmt(v: float, pct: bool, dollars: bool) -> str:
    if pct:
        return f"{v:.1f}%"
    if dollars:
        return f"${v:,.0f}"
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.1f}"


def build(data: pd.DataFrame | None, filters: dict, dark: bool = False,
          universes: dict | None = None) -> tuple[go.Figure | None, str]:
    """(figure, note). The note says what the chart leaves out, or why there is no chart.

    universes (table -> "Occupied housing units", ...) names what a share is of; the denominator's own
    label is only "Total".
    """
    if filters.get("parts"):  # rows from separate questions (often separate topics) don't share an axis
        return None, "This reply answers several questions, so no chart is drawn; ask them one at a time for a chart."
    if data is None or not len(data):
        return None, "No rows came back, so there is nothing to chart."
    den = filters.get("denominator")
    d = data[data.variable_code != den] if den else data
    note = []
    if den:
        # Shares exist only for the denominator's own table; other variables stay in the table below.
        same = (d.variable_code == "SUM") | (d.variable_code.map(table) == table(den))
        if (~same).any():
            note.append(f"{d.loc[~same, 'variable_code'].nunique()} variable(s) from other tables are "
                        "only in the table below")
        d, col = d[same], "pct"
    else:
        if len({table(c) for c in d.variable_code if c != "SUM"}) > 1:
            return None, ("These numbers come from different Census tables, with different units, so they "
                          "aren't drawn on one chart; the table below lists them.")
        if d.label.str.contains("Percent").nunique() > 1:  # S1810 holds counts and percents in one table
            return None, "These numbers mix counts and percents, so they aren't drawn on one chart; the table below lists them."
        col = "value"
    missing = d[col].isna()
    if missing.any():
        note.append(f"{int(missing.sum())} suppressed or unavailable value(s) left out")
    d = d[~missing]
    if len(d) < 2:
        return None, "There is only one number here, so there is nothing to chart; it is in the answer above."
    pct, dollars = col == "pct", bool(d.label.str.contains("dollars", case=False).all())
    in_pct = pct or bool(d.label.str.contains("Percent").all())  # a Census percent column (S1810_C03_*)
    codes = list(dict.fromkeys(d.variable_code))  # first-seen order: the ranking variable comes first
    n_areas = d.GEOID.nunique()
    if len(codes) > MAX_SERIES and n_areas > 1:
        return None, (f"{len(codes)} variables across {n_areas} areas is too many series for one chart; "
                      "the table below lists them.")
    if not filters.get("order"):
        codes = sorted(codes)  # Census order keeps brackets in their natural order
    names, universes = dict(zip(d.variable_code, d.label)), universes or {}
    short = dict(zip(codes, _short_labels([names[c] for c in codes])))
    for c in codes:  # a table's own total is labelled only "Total"; its universe says what it counts
        if short[c] == "Total" and universes.get(table(c)):
            short[c] = universes[table(c)]
    if codes == ["SUM"]:
        short["SUM"] = f"Total of {len(filters.get('variable_codes') or [])} Census variables"
    pal = DARK if dark else LIGHT

    if n_areas == 1:  # one area: one bar per variable, in Census order
        vals = d.set_index("variable_code").loc[codes, col].tolist()
        cats, series = [short[c] for c in codes], [(None, vals)]
        title = _area(d.NAME.iloc[0]).split(",")[0]
        if filters.get("across"):  # the bars are one figure across those areas, not one area's numbers
            title = f"{ACROSS[filters['across']]} across {title}"
        if not pct and universes.get(table(codes[0])):
            title += f": {universes[table(codes[0])][0].lower() + universes[table(codes[0])][1:]}"
        if pct and sum(vals) < 99.5:
            note.append(f"the bars cover {sum(vals):.1f}% of the total, since the answer used only these variables")
    else:  # several areas: one bar per area, ranked (in the asked order when the question gave one)
        areas = list(dict.fromkeys(d.GEOID))
        if not filters.get("order"):
            first = d[d.variable_code == codes[0]].set_index("GEOID")[col]
            areas.sort(key=lambda g: -first.get(g, float("-inf")))
        name_of = dict(zip(d.GEOID, d.NAME))
        cats = [_area(name_of[g]) for g in areas]
        piv = d.pivot_table(index="GEOID", columns="variable_code", values=col, aggfunc="first")
        series = [(short[c] if len(codes) > 1 else None,
                   [piv.at[g, c] if g in piv.index and c in piv.columns else None for g in areas]) for c in codes]
        # Several variables: the legend names them, so the title names what they count.
        title = short[codes[0]] if len(codes) == 1 else ("" if pct else universes.get(table(codes[0]), ""))
    if pct:
        whole = universes.get(table(den))
        whole = whole[0].lower() + whole[1:] if whole else "the table total"
        title = f"{title} (share of {whole})" if title else f"Share of {whole}"

    fig = go.Figure()
    for i, (name, vals) in enumerate(series):
        fig.add_bar(y=[_wrap(c, 28) for c in cats], x=vals, orientation="h", name=_wrap(name, 40) if name else "",
                    marker=dict(color=pal["series"][i], line_width=0, cornerradius=4),
                    text=[_fmt(v, in_pct, dollars) if pd.notna(v) else "" for v in vals],
                    textposition="outside", cliponaxis=False, textfont_color=pal["ink"],
                    hovertemplate="<b>%{text}</b><br>%{y}" + (f"<br>{_wrap(name, 40)}" if name else "")
                                  + "<extra></extra>")
    if len(cats) * len(series) > 24:  # a number on every bar stops being read; hover and the table carry them
        fig.update_traces(texttemplate=" ")
    top = max((v for _, vals in series for v in vals if pd.notna(v)), default=0)
    fig.update_layout(
        # Title pinned to the top edge, legend just above the bars, so the two never overlap.
        title=dict(text=_wrap(title, 70), font=dict(size=15, color=pal["ink"]), x=0, xanchor="left",
                   yref="container", y=1, yanchor="top",
                   pad=dict(t=8 + 20 * _wrap(title, 70).count("<br>"))),  # Plotly anchors a wrapped title by its first line
        font=dict(family=FONT, color=pal["ink"], size=13), showlegend=len(series) > 1,
        legend=dict(orientation="h", y=1, yanchor="bottom", x=0, font_color=pal["ink2"]),
        barmode="group", bargap=0.3, bargroupgap=0.08,
        height=max(220, len(cats) * (16 + 20 * len(series)) + 120 + (30 if len(series) > 1 else 0)),
        margin=dict(l=10, r=20, b=40, t=(40 * _wrap(title, 70).count("<br>") + 50 if title else 10)
                                         + (30 if len(series) > 1 else 0)),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", hoverlabel=dict(font_family=FONT),
        xaxis=dict(gridcolor=pal["grid"], gridwidth=1, zeroline=True, zerolinecolor=pal["axis"], zerolinewidth=1,
                   tickfont_color=pal["ink2"], ticksuffix="%" if in_pct else "", tickprefix="$" if dollars else "",
                   separatethousands=True, range=[0, top * 1.18] if top > 0 else None, fixedrange=True,
                   tickformat=",d" if in_pct or top * 1.18 < 10_000 else "~s"),  # 0 / 2,000 under 10K, else 10k / 20k
        yaxis=dict(autorange="reversed", tickfont_color=pal["ink"], automargin=True, fixedrange=True,
                   ticklabelstandoff=8),
    )
    note = "; ".join(note)
    return fig, (note[0].upper() + note[1:] + ".") if note else ""
