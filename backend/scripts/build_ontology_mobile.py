#!/usr/bin/env python3
"""Build ONE self-contained, mobile-first HTML page for an ontology + its board.

Why this exists
---------------
The workbench needs the app running: `dashboard/panels` is a live call, and every panel is
compiled from the TTL against a real database. That is right for working, and useless for
sending: a colleague on a phone gets a file, not a server.

So this writes a single file that needs nothing — no network, no app, no database:

  * **本体**: classes with their properties, the business description of each, and the links
    between them (read from the TTL, not from a screenshot);
  * **分析**: the headline, the KPI cards and every panel's numbers, taken from the SAME
    compile the workbench uses (`run_dashboard.build`), so the two cannot disagree;
  * **边界**: the declared refusals and what the data cannot answer — a board that hides its
    holes is a slide, not a report.

No number is typed into this file: everything is read from the payload. Inline CSS, inline
SVG, no external request, `<details>` for collapsibles so it works without JavaScript.

Usage::

    .venv/bin/python backend/scripts/build_ontology_mobile.py \\
        --profile backend/features/ontology/profiles/xingye_bakery_v1/xingye_bakery_v1_settings.json \\
        --out work/xingye_bakery_v1/ontology-and-board.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend/features/ontology/compiler"))

CSS = """
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--fg:#e8eaf0;--mut:#98a0b3;--accent:#7aa2f7;--warn:#e0af68;--ok:#7ee787}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;padding:18px 14px 40px}
.wrap{max-width:720px;margin:0 auto}
h1{font-size:21px;margin:0 0 4px;line-height:1.3}
h2{font-size:15px;margin:30px 0 10px;color:var(--mut);font-weight:600;letter-spacing:.02em}
.sub{color:var(--mut);font-size:13px;margin-bottom:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:10px}
.headline{font-size:16px;line-height:1.65}
.kpis{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
.kpi .v{font-size:22px;font-weight:700;letter-spacing:-.01em}
.kpi .n{font-size:12.5px;color:var(--mut);margin-top:2px}
.kpi .note{font-size:11.5px;color:#7d8598;margin-top:6px;line-height:1.45}
.panel .t{font-weight:600;font-size:14.5px}
.panel .q{color:var(--mut);font-size:12.5px;margin:2px 0 10px}
.row{display:grid;grid-template-columns:minmax(72px,34%) 1fr auto;gap:8px;align-items:center;margin:6px 0;font-size:13px}
.bar{height:9px;border-radius:5px;background:linear-gradient(90deg,var(--accent),#4b6dbd);min-width:2px}
.bar.s{background:linear-gradient(90deg,#9ece6a,#4c8a3f)}
.val{color:var(--mut);font-variant-numeric:tabular-nums;font-size:12.5px;white-space:nowrap}
.lbl{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
details{border:1px solid var(--line);border-radius:12px;background:var(--card);padding:10px 12px;margin-bottom:8px}
summary{cursor:pointer;font-weight:600;font-size:14px}
summary span{color:var(--mut);font-weight:400;font-size:12.5px}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:12.5px}
td,th{text-align:left;padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mut);font-weight:500}
code{background:#101319;border:1px solid var(--line);border-radius:5px;padding:1px 5px;font-size:12px}
.hole{border-left:3px solid var(--warn);background:#1a1710;border-radius:8px;padding:10px 12px;margin:8px 0;font-size:13px}
.hole b{color:var(--warn)}
.see{font-size:13px;color:var(--mut);margin:4px 0 0 0;padding-left:18px}
.see li{margin:5px 0}
footer{margin-top:30px;color:#6b7280;font-size:12px;line-height:1.7}
svg{width:100%;height:auto;display:block}
.track{height:9px;border-radius:5px;background:#0e1117;border:1px solid #1e2430;overflow:hidden}
.legend{display:flex;flex-wrap:wrap;gap:6px 12px;margin-top:8px;font-size:12px;color:var(--mut)}
.legend.col{flex-direction:column;gap:5px}
.lg{display:inline-flex;align-items:center;gap:5px}
.lg i{width:9px;height:9px;border-radius:2px;display:inline-block}
.lg b{color:var(--fg);font-weight:600}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.stat{background:#0f131a;border:1px solid var(--line);border-radius:9px;padding:9px 10px}
.stat .v{font-size:19px;font-weight:700}
.stat .n{font-size:11.5px;color:var(--mut);margin-top:2px}
.donutwrap{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.track .bar{height:9px}

"""


def _txt(value) -> str:
    """A declaration field may be a string OR a list of strings (the bigger boards write their
    details as a list of points). Join instead of assuming a str, or the whole page dies on one
    panel. Measured: esg_labor_v1 has 34 panels and 9 of them carry a list."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(_txt(v) for v in value)
    return html.escape(str(value))

def _fmt(value, unit: str | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        return html.escape(value)
    u = (unit or "").strip()
    if u == "percent":
        return f"{value:.2f}%"
    if u == "元":
        return f"¥{value:,.2f}"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) or (isinstance(value, float) and float(value).is_integer()):
        return f"{int(value):,}{(' ' + u) if u and u not in ('count',) else ''}"
    return f"{value:,.2f}{(' ' + u) if u else ''}"


PALETTE = ["#7aa2f7", "#9ece6a", "#e0af68", "#bb9af7", "#f7768e", "#2ac3de", "#ff9e64", "#73daca"]


def _nice_ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    step = (hi - lo) / n
    mag = 10 ** max(0, -int(f"{step:e}".split("e")[1])) if step else 1
    step = (int(step / mag) + 1) * mag
    start = lo - (lo % step)
    out, v = [], start
    while v <= hi + step * 0.001:
        out.append(v)
        v += step
    return out[:6]


def svg_hbars(rows: list, unit: str | None) -> str:
    """Horizontal bars — the default for a ranking. Track + fill, value right-aligned."""
    vals = [(str(r[0]), float(r[1])) for r in rows if len(r) >= 2 and isinstance(r[1], (int, float))]
    if not vals:
        return '<div class="q">（无数据）</div>'
    top = max(v for _, v in vals) or 1
    out = []
    for label, v in vals:
        pct = max(2, round(100 * v / top))
        out.append(
            f'<div class="row"><div class="lbl">{html.escape(label)}</div>'
            f'<div class="track"><div class="bar" style="width:{pct}%"></div></div>'
            f'<div class="val">{_fmt(v, unit)}</div></div>'
        )
    return "".join(out)


def svg_line(rows: list, unit: str | None) -> str:
    """A time series (or any ordered axis): line + area, with y tick labels and sparse x labels."""
    pts = [(str(r[0]), float(r[1])) for r in rows if len(r) >= 2 and isinstance(r[1], (int, float))]
    if len(pts) < 2:
        return svg_hbars(rows, unit)
    W, H, padL, padR, padT, padB = 320, 150, 44, 10, 12, 26
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    ticks = _nice_ticks(lo, hi)
    lo2, hi2 = min(lo, ticks[0]), max(hi, ticks[-1])
    span = (hi2 - lo2) or 1

    def X(i):
        return padL + (W - padL - padR) * (i / max(1, len(pts) - 1))

    def Y(v):
        return padT + (H - padT - padB) * (1 - (v - lo2) / span)

    grid = "".join(
        f'<line x1="{padL}" y1="{Y(t):.1f}" x2="{W - padR}" y2="{Y(t):.1f}" stroke="#262b36" stroke-width="1"/>'
        f'<text x="{padL - 6}" y="{Y(t) + 4:.1f}" text-anchor="end" font-size="9" fill="#98a0b3">{_fmt(t, unit)}</text>'
        for t in ticks)
    line = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, (_, v) in enumerate(pts))
    area = f"M {X(0):.1f},{H - padB} L " + " L ".join(f"{X(i):.1f},{Y(v):.1f}" for i, (_, v) in enumerate(pts)) \
           + f" L {X(len(pts) - 1):.1f},{H - padB} Z"
    dots = "".join(
        f'<circle cx="{X(i):.1f}" cy="{Y(v):.1f}" r="2.6" fill="#0f1115" stroke="{PALETTE[0]}" stroke-width="1.8"/>'
        for i, (_, v) in enumerate(pts))
    step = max(1, len(pts) // 4)
    xlab = "".join(
        f'<text x="{X(i):.1f}" y="{H - 9}" text-anchor="middle" font-size="9" fill="#98a0b3">'
        f'{html.escape(lbl[:14])}</text>'
        for i, (lbl, _) in enumerate(pts) if i % step == 0 or i == len(pts) - 1)
    return (f'<svg viewBox="0 0 {W} {H}" role="img">'
            f'<defs><linearGradient id="g{abs(hash(tuple(pts))) % 99999}" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0%" stop-color="{PALETTE[0]}" stop-opacity="0.28"/>'
            f'<stop offset="100%" stop-color="{PALETTE[0]}" stop-opacity="0.02"/></linearGradient></defs>'
            f'{grid}<path d="{area}" fill="url(#g{abs(hash(tuple(pts))) % 99999})"/>'
            f'<polyline points="{line}" fill="none" stroke="{PALETTE[0]}" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round"/>{dots}{xlab}</svg>')


def svg_vbars(groups: list[str], series: list[tuple[str, dict]], unit: str | None) -> str:
    """Grouped vertical bars — one group per key, one bar per metric."""
    n, m = len(groups), max(1, len(series))
    W, H, padL, padR, padT, padB = 320, 160, 36, 8, 14, 34
    vals = [float(v) for _, data in series for v in data.values()]
    top = max(vals) if vals else 1
    ticks = _nice_ticks(0, top)
    hi = max(top, ticks[-1]) or 1
    gw = (W - padL - padR) / max(1, n)
    bw = max(3, (gw - 6) / m)
    bars, labs = [], []
    for gi, g in enumerate(groups):
        for si, (mname, data) in enumerate(series):
            v = data.get(g)
            if v is None:
                continue
            h = (H - padT - padB) * (v / hi)
            x = padL + gi * gw + 3 + si * bw
            bars.append(f'<rect x="{x:.1f}" y="{H - padB - h:.1f}" width="{max(2, bw - 1):.1f}" '
                        f'height="{h:.1f}" rx="2" fill="{PALETTE[si % len(PALETTE)]}"/>')
        labs.append(f'<text x="{padL + gi * gw + gw / 2:.1f}" y="{H - 12}" text-anchor="middle" '
                    f'font-size="8.5" fill="#98a0b3">{html.escape(str(g)[:10])}</text>')
    grid = "".join(
        f'<line x1="{padL}" y1="{H - padB - (H - padT - padB) * t / hi:.1f}" x2="{W - padR}" '
        f'y2="{H - padB - (H - padT - padB) * t / hi:.1f}" stroke="#262b36"/>'
        f'<text x="{padL - 5}" y="{H - padB - (H - padT - padB) * t / hi + 3:.1f}" text-anchor="end" '
        f'font-size="8.5" fill="#98a0b3">{_fmt(t, unit)}</text>' for t in ticks)
    legend = "".join(
        f'<span class="lg"><i style="background:{PALETTE[i % len(PALETTE)]}"></i>{html.escape(nm)}</span>'
        for i, (nm, _) in enumerate(series)) if m > 1 else ""
    return f'<svg viewBox="0 0 {W} {H}">{grid}{"".join(bars)}{"".join(labs)}</svg>' + \
           (f'<div class="legend">{legend}</div>' if legend else "")


def svg_stacked(rows: list, unit: str | None) -> str:
    """Stacked bars from a two-key result: (key1 = group, key2 = segment, value)."""
    groups, segments, cell = [], [], {}
    for r in rows:
        if len(r) < 3 or r[2] is None:
            continue                      # a missing segment is not a zero — skip it, do not draw it
        g, s, v = str(r[0]), str(r[1]), float(r[2])
        if g not in groups:
            groups.append(g)
        if s not in segments:
            segments.append(s)
        cell[(g, s)] = v
    if not groups or not segments:
        return svg_hbars(rows, unit)
    W, H, padL, padB, padT = 320, 170, 34, 34, 12
    totals = [sum(cell.get((g, sg), 0) for sg in segments) for g in groups]
    hi = max(totals) or 1
    ticks = _nice_ticks(0, hi)
    hi2 = max(hi, ticks[-1]) or 1
    gw = (W - padL - 8) / max(1, len(groups))
    parts, labs = [], []
    for gi, g in enumerate(groups):
        y = H - padB
        for si, s in enumerate(segments):
            v = cell.get((g, s), 0)
            if not v:
                continue
            h = (H - padT - padB) * v / hi2
            parts.append(f'<rect x="{padL + gi * gw + 3:.1f}" y="{y - h:.1f}" width="{max(2, gw - 8):.1f}" '
                         f'height="{h:.1f}" fill="{PALETTE[si % len(PALETTE)]}"/>')
            y -= h
        labs.append(f'<text x="{padL + gi * gw + gw / 2:.1f}" y="{H - 12}" text-anchor="middle" '
                    f'font-size="8.5" fill="#98a0b3">{html.escape(g[:10])}</text>')
    grid = "".join(
        f'<line x1="{padL}" y1="{H - padB - (H - padT - padB) * t / hi2:.1f}" x2="{W - 8}" '
        f'y2="{H - padB - (H - padT - padB) * t / hi2:.1f}" stroke="#262b36"/>' for t in ticks)
    legend = "".join(
        f'<span class="lg"><i style="background:{PALETTE[i % len(PALETTE)]}"></i>{html.escape(s)}</span>'
        for i, s in enumerate(segments))
    return f'<svg viewBox="0 0 {W} {H}">{grid}{"".join(parts)}{"".join(labs)}</svg>' \
           f'<div class="legend">{legend}</div>'


def svg_donut(rows: list, unit: str | None) -> str:
    """A donut for a small set of parts-of-whole — with the percentage in the legend."""
    vals = [(str(r[0]), float(r[1])) for r in rows if len(r) >= 2 and isinstance(r[1], (int, float))]
    vals = [v for v in vals if v[1] > 0]
    if not vals or len(vals) > 8:
        return svg_hbars(rows, unit)
    total = sum(v for _, v in vals) or 1
    cx = cy = 60
    r_out, r_in = 56, 34
    import math
    arcs, ang = [], -math.pi / 2
    for i, (label, v) in enumerate(vals):
        sweep = 2 * math.pi * v / total
        a0, a1 = ang, ang + sweep
        large = 1 if sweep > math.pi else 0
        x0, y0 = cx + r_out * math.cos(a0), cy + r_out * math.sin(a0)
        x1, y1 = cx + r_out * math.cos(a1), cy + r_out * math.sin(a1)
        x2, y2 = cx + r_in * math.cos(a1), cy + r_in * math.sin(a1)
        x3, y3 = cx + r_in * math.cos(a0), cy + r_in * math.sin(a0)
        arcs.append(f'<path d="M {x0:.1f},{y0:.1f} A {r_out},{r_out} 0 {large} 1 {x1:.1f},{y1:.1f} '
                    f'L {x2:.1f},{y2:.1f} A {r_in},{r_in} 0 {large} 0 {x3:.1f},{y3:.1f} Z" '
                    f'fill="{PALETTE[i % len(PALETTE)]}" stroke="#171a21" stroke-width="1.5"/>')
        ang = a1
    legend = "".join(
        f'<span class="lg"><i style="background:{PALETTE[i % len(PALETTE)]}"></i>'
        f'{html.escape(v[0])} <b>{_fmt(v[1], unit)}</b> · {100 * v[1] / total:.1f}%</span>'
        for i, v in enumerate(vals))
    return (f'<div class="donutwrap"><svg viewBox="0 0 120 120" style="width:120px;flex:0 0 120px">'
            f'{"".join(arcs)}<text x="60" y="62" text-anchor="middle" font-size="13" fill="#e8eaf0" '
            f'font-weight="700">{_fmt(total, unit)}</text></svg>'
            f'<div class="legend col">{legend}</div></div>')


def _bars(rows: list, unit: str | None, series: bool = False) -> str:
    """Horizontal bars — readable on a phone, and no chart library needed."""
    vals = [(str(r[0]), float(r[1]) if isinstance(r[1], (int, float)) else r[1]) for r in rows if len(r) >= 2]
    nums = [v for _, v in vals if isinstance(v, (int, float))]
    top = max(nums) if nums else 1
    out = []
    for label, v in vals:
        pct = 0 if not isinstance(v, (int, float)) or top == 0 else max(2, round(100 * v / top))
        out.append(
            f'<div class="row"><div class="lbl">{html.escape(label)}</div>'
            f'<div><div class="bar{" s" if series else ""}" style="width:{pct}%"></div></div>'
            f'<div class="val">{_fmt(v, unit)}</div></div>'
        )
    return "".join(out)


def _structure(profile: pathlib.Path) -> list[dict]:
    """Read classes / properties / links out of the TTL. No screenshot, no hand copy."""
    from rdflib import Graph, Namespace, RDF, RDFS, OWL

    import json as _json
    _s = _json.loads(profile.read_text(encoding="utf-8"))
    # `ontology_dir` is a declaration, not a convention: cream_pilot keeps its TTL at the profile root
    onto_dir = profile.parent / (_s.get("ontology_dir") or "ontology")
    g = Graph()
    for ttl in sorted(onto_dir.glob("*.ttl")):
        g.parse(ttl, format="turtle")
    _overlay = profile.parent / (_s.get("overlay") or "metrics_ext.ttl")
    if _overlay.is_file() and _overlay.parent != onto_dir:
        g.parse(_overlay, format="turtle")
    ns = Namespace(str(g.value(predicate=RDF.type, object=OWL.Ontology) or "") or "https://cube.local/ontology/xingye#")
    # the profile's own namespace: take it from the settings, it is the one the TTL was read with
    import json
    settings = json.loads(profile.read_text(encoding="utf-8"))
    ns = Namespace(settings["ns"])
    E = lambda name: ns[name]

    def txt(s, p):
        v = g.value(s, p)
        return str(v) if v is not None else ""

    out = []
    for cls in g.subjects(RDF.type, OWL.Class):
        table = txt(cls, E("physicalTable"))
        if not table:
            continue
        props, links = [], []
        for prop in g.subjects(RDFS.domain, cls):
            col = txt(prop, E("physicalColumn"))
            item = {"name": str(prop).split("#")[-1], "label": txt(prop, RDFS.label), "col": col,
                    "desc": txt(prop, E("businessDescription")) or txt(prop, RDFS.comment)}
            if (prop, RDF.type, OWL.ObjectProperty) in g:
                item["to"] = str(g.value(prop, RDFS.range) or "").split("#")[-1]
                links.append(item)
            else:
                props.append(item)
        out.append({"name": str(cls).split("#")[-1], "label": txt(cls, RDFS.label), "table": table,
                    "pk": txt(cls, E("primaryKey")),
                    "desc": txt(cls, E("businessDescription")) or txt(cls, RDFS.comment),
                    "props": props, "links": links})
    return out


def _panel_body(kind: str, items: list) -> str:
    """One drawing per declared kind. Falls back to horizontal bars — never to a blank card."""
    if not items:
        return '<div class="q">（本题没有可编译的数：它按名拒绝，见下方「做不到什么」）</div>'
    name, res = items[0]
    rows = res.get("rows") or []
    unit = res.get("unit")
    keys = res.get("keys") or 0

    if kind == "hole":
        return '<div class="q">（按名拒绝）</div>'
    if kind in ("kpi", "parallel"):
        # scalars: one stat per metric — a bar chart of one value says nothing
        stats = []
        for nm, r in items:
            rr = r.get("rows") or []
            v = rr[0][0] if rr and rr[0] else None
            stats.append(f'<div class="stat"><div class="v">{_fmt(v, r.get("unit"))}</div>'
                         f'<div class="n">{_txt(r.get("label") or nm)}</div></div>')
        return f'<div class="stats">{"".join(stats)}</div>'
    if kind == "series" or (keys == 1 and _looks_ordered(rows)):
        return svg_line(rows, unit)
    if kind == "stacked" or (keys == 2 and all(len(r) >= 3 for r in rows)):
        return svg_stacked(rows, unit)
    if kind == "donut":
        return svg_donut(rows, unit)
    if kind == "composition":
        return svg_donut(rows, unit) if len(rows) <= 6 else svg_hbars(rows, unit)
    if kind == "ranked":
        return svg_hbars(rows, unit)
    if kind == "bar":
        # one bar per metric per key (grouped)
        if len(items) > 1 or keys == 1:
            groups = [str(r[0]) for r in (items[0][1].get("rows") or []) if len(r) >= 2]
            series = [(nm, {str(r[0]): float(r[1]) for r in (r_.get("rows") or [])
                            if len(r) >= 2 and isinstance(r[1], (int, float))})
                      for nm, r_ in items]
            if groups and any(s for _, s in series):
                return svg_vbars(groups, series, unit)
        return svg_hbars(rows, unit)
    if kind in ("matrix", "table"):
        return _html_table(items)
    return svg_hbars(rows, unit)


def _looks_ordered(rows: list) -> bool:
    """A one-key result is a time axis when its keys read like dates — otherwise it is a ranking."""
    import re

    keys = [str(r[0]) for r in rows if r]
    if len(keys) < 3:
        return False
    return sum(bool(re.match(r"^\d{4}[-/]?\d{2}([-/]\d{2})?$", k)) for k in keys) >= len(keys) * 0.7


def _html_table(items: list) -> str:
    """A matrix / table panel: the first metric as-is, every number formatted."""
    name, res = items[0]
    rows = res.get("rows") or []
    cols = res.get("columns") or []
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols) or ""
    body = "".join(
        "<tr>" + "".join(f"<td>{_fmt(v, res.get('unit'))}</td>" for v in r) + "</tr>" for r in rows[:40])
    more = f'<div class="q" style="margin-top:6px">仅列前 40 行（共 {len(rows)} 行）</div>' if len(rows) > 40 else ""
    return f"<table><tr>{head}</tr>{body}</table>{more}"


def build(profile_path: pathlib.Path) -> str:
    import json

    import run_dashboard

    payload = run_dashboard.build(str(profile_path))
    settings = json.loads(profile_path.read_text(encoding="utf-8"))
    structure = _structure(profile_path)

    title = payload.get("title") or settings.get("title") or profile_path.stem
    subtitle = payload.get("subtitle") or ""
    briefing = payload.get("briefing") or {}

    parts: list[str] = []
    parts.append(f"<h1>{html.escape(title)}</h1>")
    if subtitle:
        parts.append(f'<div class="sub">{html.escape(subtitle)}</div>')
    if briefing.get("headline"):
        parts.append(f'<div class="card headline">{html.escape(briefing["headline"])}</div>')

    # ---- KPI cards
    kpis = payload.get("kpis") or []
    if kpis:
        parts.append("<h2>关键数字</h2><div class=\"kpis\">")
        for k in kpis:
            res = k.get("result") or {}
            rows = res.get("rows") or []
            value = rows[0][0] if rows and rows[0] else None
            parts.append(
                f'<div class="kpi"><div class="v">{_fmt(value, res.get("unit"))}</div>'
                f'<div class="n">{html.escape(res.get("label") or k.get("metric") or "")}</div>'
                + (f'<div class="note">{_txt(k.get("note"))}</div>' if k.get("note") else "")
                + "</div>"
            )
        parts.append("</div>")

    # ---- panels: one drawing per declared kind (SVG, no library, no network)
    panels = payload.get("panels") or []
    if panels:
        parts.append("<h2>看板</h2>")
        for p in panels:
            kind = (p.get("kind") or "").lower()
            results = p.get("results") or {}
            items = [(name, r) for name, r in results.items() if (r or {}).get("status") == "ok"]
            parts.append(
                f'<div class="card panel"><div class="t">{_txt(p.get("title") or "")}</div>'
                f'<div class="q">{_txt(p.get("question"))}</div>'
                + _panel_body(kind, items)
                + (f'<div class="q" style="margin:10px 0 0">{_txt(p["details"])}</div>'
                   if p.get("details") else "")
                + "</div>"
            )

    # ---- ontology structure
    if structure:
        total_props = sum(len(c["props"]) + len(c["links"]) for c in structure)
        parts.append(f"<h2>本体 · {len(structure)} 个对象 / {total_props} 个属性</h2>")
        for c in structure:
            props_html = "".join(
                f"<tr><td><code>{html.escape(p['label'] or p['name'])}</code><br>"
                f"<span class=\"val\">{html.escape(p['col'])}</span></td><td>{html.escape(p['desc'])}</td></tr>"
                for p in c["props"]
            )
            links_html = "".join(
                f"<tr><td><code>{html.escape(l['label'] or l['name'])}</code><br>"
                f"<span class=\"val\">{html.escape(l['col'])}</span></td><td>→ {html.escape(l.get('to',''))}"
                f"{(' · ' + html.escape(l['desc'])) if l.get('desc') else ''}</td></tr>"
                for l in c["links"]
            )
            parts.append(
                f'<details><summary>{html.escape(c["label"] or c["name"])} '
                f'<span>· 表 {html.escape(c["table"])} · 主键 {html.escape(c["pk"])}</span></summary>'
                + (f'<div class="q" style="margin:8px 0">{html.escape(c["desc"])}</div>' if c["desc"] else "")
                + f"<table><tr><th>属性</th><th>业务含义</th></tr>{props_html}{links_html}</table>"
                + "</details>"
            )

    # ---- holes + cannot see
    holes = payload.get("holes") or []
    if holes or briefing.get("cannot_see"):
        parts.append("<h2>这份数据做不到什么</h2>")
        for h in holes:
            parts.append(
                f'<div class="hole"><b>按名拒绝：{html.escape(h.get("label") or h.get("metric") or "")}</b>'
                f' — {html.escape(h.get("reason") or "")}</div>'
            )
        if briefing.get("cannot_see"):
            parts.append('<ul class="see">' + "".join(
                f"<li>{html.escape(x)}</li>" for x in briefing["cannot_see"]) + "</ul>")
    if briefing.get("next"):
        parts.append(f'<div class="card"><b>下一步</b> {html.escape(briefing["next"])}</div>')

    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    parts.append(
        f"<footer>本页由 <code>build_ontology_mobile.py</code> 生成（{stamp}）。"
        f"所有数字来自本体声明的一次编译，与工作台同一条 SQL；没有手打数字。"
        f"离线可读：无外部请求、无 JS 依赖。<br>本体 <code>{html.escape(str(profile_path.parent.name))}</code>"
        f" · 数据集 <code>{html.escape(str((settings.get('dsn') or {}).get('dbname') or '—'))}</code>"
        f"</footer>"
    )

    return (
        "<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><div class=\"wrap\">"
        + "".join(parts)
        + "</div></body></html>"
    )


INDEX_CSS = """
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--fg:#e8eaf0;--mut:#98a0b3;--accent:#7aa2f7}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);padding:18px 14px 40px;
font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:720px;margin:0 auto}h1{font-size:21px;margin:0 0 6px}
.sub{color:var(--mut);font-size:13px;margin-bottom:18px}
a.card{display:block;text-decoration:none;color:inherit;background:var(--card);border:1px solid var(--line);
border-radius:12px;padding:13px 14px;margin-bottom:10px}
a.card:active{border-color:var(--accent)}
.t{font-weight:600;font-size:15px}.m{color:var(--mut);font-size:12.5px;margin-top:4px}
.k{color:var(--accent);font-size:12.5px;margin-top:6px}
footer{margin-top:26px;color:#6b7280;font-size:12px}
"""


def build_index(static_dir: pathlib.Path) -> str:
    """An index of every generated page in this directory — so a phone user needs one link, not eleven."""
    import re

    rows = []
    for f in sorted(static_dir.glob("*-ontology-and-board.html")):
        s = f.read_text(encoding="utf-8")
        title = (re.search(r"<title>(.*?)</title>", s) or [None, f.stem])[1]
        kpi = s.count('class="kpi"')
        panel = s.count('class="card panel"')
        obj = s.count("<details>")
        rows.append((f.name, html.unescape(title), kpi, panel, obj, f.stat().st_size / 1024))
    rows.sort(key=lambda r: (-r[3], r[0]))
    cards = "".join(
        f'<a class="card" href="{html.escape(name)}"><div class="t">{html.escape(title)}</div>'
        f'<div class="k">{panel} 面板 · {kpi} 个关键数字 · {obj} 个本体对象</div>'
        f'<div class="m">{html.escape(name)} · {kb:.0f} KB · 离线可读</div></a>'
        for name, title, kpi, panel, obj, kb in rows
    )
    return (
        "<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>本体与看板 · 送阅版</title><style>{INDEX_CSS}</style></head><body><div class=\"wrap\">"
        "<h1>本体与看板 · 送阅版</h1>"
        '<div class="sub">每一页都是自包含文件：无外部请求、无数据库、手机上直接打开。</div>'
        + cards
        + "</div></body></html>"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", help="path to <key>_settings.json")
    ap.add_argument("--index", help="build an index page for the *-ontology-and-board.html files in this dir")
    ap.add_argument("--out", required=True, help="output .html path")
    args = ap.parse_args()
    out = pathlib.Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.index:
        out.write_text(build_index(pathlib.Path(args.index).expanduser().resolve()), encoding="utf-8")
    else:
        if not args.profile:
            ap.error("pass --profile <settings.json> or --index <dir>")
        out.write_text(build(pathlib.Path(args.profile).expanduser().resolve()), encoding="utf-8")
    kb = out.stat().st_size / 1024
    print(f"wrote {out} ({kb:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
