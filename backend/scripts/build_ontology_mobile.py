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

    # ---- panels
    panels = payload.get("panels") or []
    if panels:
        parts.append("<h2>看板</h2>")
        for p in panels:
            res = next(iter((p.get("results") or {}).values()), {}) or {}
            rows = res.get("rows") or []
            body = _bars(rows, res.get("unit"), series=p.get("kind") == "series")
            parts.append(
                f'<div class="card panel"><div class="t">{html.escape(p.get("title") or "")}</div>'
                f'<div class="q">{_txt(p.get("question"))}</div>{body}'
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
