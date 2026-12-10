#!/usr/bin/env python3
"""Render an ontology REPORT — the document genre, not the dashboard.

WHY THIS EXISTS. A dashboard and a report are different genres, and forcing one into the other
costs the thing that makes each worth having:

  · a dashboard must stay live — every number compiled, every panel re-cut when the data moves;
  · a report must read like a document — hero header, numbered sections, prose, decision tables.

`~/Downloads/03 首期商业试点方案.html` is the second genre: no charts, hand-typed numbers, ten
chapters. Copying its LAYOUT into the board would delete the panels that gates D1/D3/D8/D9 check and
would put hand-typed digits back on screen. Copying its STYLE into an export costs neither.

So this renderer takes a `report.json` declaration (sections, prose, tables, KPI strip) and emits
HTML in that document's visual language — while every number still comes from a compiled metric.

THREE RULES THE RENDERER ENFORCES, so a report cannot drift from the board:

  1. every `{metric}` placeholder must resolve to a compiled value — otherwise it REFUSES to write
     the file (a report that silently ships ⟪拒绝⟫ where a number belongs is worse than no report);
  2. prose may not carry a bare digit or a Chinese numeral + measure word — the same rule the
     dashboard gate applies (D7b/D7c), checked here because the report is not rendered by that gate;
  3. a table's rows are the metric's own rows — nothing is re-sorted, rounded or summarised.

    backend/.venv/bin/python backend/scripts/build_ontology_report.py --key cream_pilot

Exit: 0 written · 1 a rule it will not paper over · 2 bad arguments.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve()
BACKEND = HERE.parents[1]                      # backend/
REPO = BACKEND.parent
ONTOLOGY = BACKEND / "features" / "ontology"
PROFILES = ONTOLOGY / "profiles"

PLACEHOLDER = re.compile(r"\{([A-Za-z_][\w]*)(?::([^}]+))?\}")
CJK_COUNT = re.compile(r"[一二三四五六七八九十百千万两][一二三四五六七八九十百千万两]*\s*"
                       r"(项|条|个|道|类|格|人|名|家|次|种|倍|成)")
BARE_DIGIT = re.compile(r"(?<![A-Za-z0-9])\d")

CSS = """
    :root {
      --navy: #1B2A4A;
      --amber: #E67E22;          /* 只用于大号数字与下划线：白底对比度 2.85:1，小字不用它 */
      --amber-ink: #B45309;      /* 小字用的同色系深档，对比度 4.6:1 */
      --bg: #F8FAFC; --card: #FFFFFF; --text: #1E293B; --muted: #475569;
      --border: #E2E8F0; --green: #059669; --red: #B91C1C; --amber-bg: #FEF3C7;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", -apple-system, sans-serif;
           background: var(--bg); color: var(--text); line-height: 1.65; }
    .container { max-width: 1080px; margin: 0 auto; padding: 32px 20px 60px; }
    header { background: linear-gradient(135deg, var(--navy), #0F172A); color: white;
             padding: 48px 32px; border-radius: 16px; margin-bottom: 32px; }
    header h1 { font-size: 28px; margin-bottom: 8px; line-height: 1.35; }
    header .sub { opacity: .85; font-size: 15px; }
    .badge { display: inline-block; background: var(--amber); color: white; padding: 4px 12px;
             border-radius: 20px; font-size: 13px; font-weight: 600; margin-bottom: 16px; }
    .section { background: var(--card); border-radius: 12px; padding: 28px; margin-bottom: 24px;
               box-shadow: 0 1px 3px rgba(0,0,0,.06); border: 1px solid var(--border); }
    .section h2 { font-size: 20px; color: var(--navy); margin-bottom: 16px;
                  padding-bottom: 10px; border-bottom: 2px solid var(--amber); }
    .section h3 { font-size: 16px; color: var(--navy); margin: 20px 0 10px; }
    table { width: 100%; border-collapse: collapse; font-size: 14px; margin-top: 10px; }
    th, td { padding: 12px 14px; text-align: left; border-bottom: 1px solid var(--border);
             vertical-align: top; }
    th { background: #F1F5F9; color: var(--navy); font-weight: 600; }
    tr:hover td { background: #FAFBFC; }
    td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
    .kpi { display: flex; flex-wrap: wrap; gap: 14px; margin-bottom: 8px; }
    .kpi .box { flex: 1 1 200px; background: var(--amber-bg); border-radius: 10px; padding: 16px 18px; }
    .kpi .num { font-size: 26px; font-weight: 700; color: var(--amber); line-height: 1.2; }
    .kpi .lbl { font-size: 13px; color: var(--navy); margin-top: 4px; font-weight: 600; }
    .kpi .sm { font-size: 12px; color: var(--muted); margin-top: 4px; }
    .note { font-size: 13px; color: var(--muted); margin-top: 14px; }
    .callout { background: #F1F5F9; border-left: 3px solid var(--amber); border-radius: 0 8px 8px 0;
               padding: 14px 16px; margin-top: 14px; font-size: 14px; }
    .quote { font-size: 13px; color: var(--amber-ink); margin-top: 10px; }
    ul, ol { padding-left: 20px; font-size: 14px; margin-top: 10px; }
    li { margin-bottom: 8px; }
    .footer { text-align: center; color: var(--muted); font-size: 13px; margin-top: 40px; }
    @media (max-width: 640px) { header { padding: 32px 20px; } .section { padding: 20px; } }
    @media print { body { background: #fff; } .section { box-shadow: none; } }
"""


def _bootstrap(profile: pathlib.Path):
    """Load the profile the same way the gates do (APP_SETTINGS before sqlgen/guard import)."""
    os.environ["APP_SETTINGS"] = str(profile)
    for p in (str(BACKEND), str(ONTOLOGY / "compiler")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import psycopg2                                        # noqa: PLC0415
    import actions                                          # noqa: PLC0415
    import sqlgen                                           # noqa: PLC0415
    import run_dashboard                                    # noqa: PLC0415
    return psycopg2, actions, sqlgen, run_dashboard


def _value(rows):
    if not rows:
        return None
    row = rows[0]
    return row[0] if row else None


def _fmt(value, unit: str | None) -> str:
    if value is None:
        return "—"
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value)
    # A percentage is declared in one of three ways across the profiles: `percent` (cream_pilot),
    # `百分比（已按 :scale 100.0 放大）` (esg_labor_v1), or a bare `%`. All three mean the same thing
    # to a reader, and printing 「60」 for a rate is the kind of thing a report must not do.
    if unit and ("percent" in unit or "百分比" in unit or unit.strip() == "%" or "%" in unit):
        return f"{n:,.2f}%"
    if unit and ("RMB" in unit or "元" in unit):
        return f"{n:,.2f}"
    if abs(n - round(n)) < 1e-9:
        return f"{int(round(n)):,}"
    return f"{n:,.2f}"


def render(decl: dict, results: dict, base: dict) -> tuple[str, list[str]]:
    """Declaration + compiled results → HTML. Returns (html_text, problems)."""
    problems: list[str] = []

    def fill(text: str, where: str) -> str:
        # rule 1: a placeholder that does not resolve is a REFUSAL, not a ⟪…⟫ on the page
        def sub(m: re.Match) -> str:
            name, key = m.group(1), m.group(2)
            res = results.get(name) or {}
            if res.get("status") != "ok":
                problems.append(f"{where}: {{{name}}} 没有编译值（{res.get('status')}）")
                return m.group(0)
            if key:
                want = [k.strip().lower() for k in key.split("|")]
                for row in res.get("rows") or []:
                    ks = [("null" if k is None else str(k).lower()) for k in row[:-1]]
                    if ks == want:
                        return _fmt(row[-1], res.get("unit"))
                problems.append(f"{where}: {{{name}:{key}}} 在结果里找不到这一组")
                return m.group(0)
            if res.get("keys"):
                problems.append(f"{where}: {{{name}}} 是分组指标，必须写 key")
                return m.group(0)
            return _fmt(_value(res.get("rows")), res.get("unit"))
        return PLACEHOLDER.sub(sub, text or "")

    def guard(text: str, where: str) -> str:
        # rule 2: same no-hand-typed-number rule the dashboard gate applies
        bare = [m.group(0) for m in CJK_COUNT.finditer(PLACEHOLDER.sub("", text or ""))]
        if bare:
            problems.append(f"{where}: 手打的中文计数 {' '.join(bare)}")
        if BARE_DIGIT.search(PLACEHOLDER.sub("", text or "")):
            problems.append(f"{where}: 手打了数字（必须走占位符）")
        return text

    def page(raw: str, where: str) -> str:
        """Guard the DECLARATION, then fill it.

        Order matters and this is not cosmetic: `fill` first turns {didIncrementalGp} into
        「2,218,425.39」, so a guard running afterwards sees a digit and reports OUR OWN compiled
        value as a hand-typed number. Measured on the first draft of cream's report: every block
        that cited a metric was rejected.
        """
        guard(raw or "", where)
        return fill(raw or "", where)

    def esc(text: str) -> str:
        return html.escape(text, quote=False)

    def inline(text: str) -> str:
        """`**bold**` → <b>, and `{metric}` → the compiled number. Escaped first, so a metric
        value can never inject markup."""
        out = esc(text)
        out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
        return out

    # ── header ───────────────────────────────────────────────────────────────
    head = [f'<div class="badge">{esc(page(decl.get("badge") or "", "badge"))}</div>',
            f'<h1>{inline(page(decl.get("title") or "", "title"))}</h1>',
            f'<div class="sub">{inline(page(decl.get("subtitle") or "", "subtitle"))}</div>']

    body: list[str] = []
    # ── KPI strip ────────────────────────────────────────────────────────────
    kpis = decl.get("kpis") or []
    if kpis:
        boxes = []
        for k in kpis:
            metric = k.get("metric") or ""
            res = results.get(metric) or {}
            shown = fill("{%s}" % metric, f"kpi {metric}") if res.get("status") == "ok" \
                else "⟪" + str(res.get("status")) + "⟫"
            if res.get("status") != "ok":
                problems.append(f"kpi {metric}: 没有编译值（{res.get('status')}）")
            boxes.append(
                f'        <div class="box"><div class="num">{shown}</div>'
                f'<div class="lbl">{inline(page(k.get("label") or "", f"kpi {metric} label"))}</div>'
                f'<div class="sm">{inline(page(k.get("note") or "", f"kpi {metric} note"))}</div></div>')
        body.append('    <div class="section">\n      <div class="kpi">\n' + "\n".join(boxes)
                    + '\n      </div>\n    </div>')

    # ── sections ─────────────────────────────────────────────────────────────
    for si, sec in enumerate(decl.get("sections") or []):
        heading = page(sec.get("heading") or "", f"section {si} heading")
        parts = [f'    <div class="section">\n      <h2>{inline(heading)}</h2>']
        for bi, blk in enumerate(sec.get("blocks") or []):
            kind = blk.get("kind") or "prose"
            where = f"section {si} block {bi} ({kind})"
            if kind in ("prose", "note", "callout"):
                text = page(blk.get("text") or "", where)
                cls = "callout" if kind == "callout" else "note"
                parts.append(f'      <p class="{cls}">{inline(text)}</p>')
            elif kind == "subhead":
                parts.append(f'      <h3>{inline(page(blk.get("text") or "", where))}</h3>')
            elif kind == "list":
                items = blk.get("items") or []
                lis = []
                for it in items:
                    t = page(str(it), where)
                    lis.append(f"        <li>{inline(t)}</li>")
                parts.append("      <ul>\n" + "\n".join(lis) + "\n      </ul>")
            elif kind == "table":
                metric = blk.get("metric") or ""
                res = results.get(metric) or {}
                cols = blk.get("columns") or []
                hide = bool(blk.get("hide_value"))
                rows = res.get("rows") or []
                if res.get("status") != "ok":
                    problems.append(f"{where}: 指标 {metric} 没有编译值（{res.get('status')}）")
                    parts.append(f'      <p class="note">⟪{esc(metric)} 无法编译⟫</p>')
                    continue
                head_cells = "".join(
                    f'<th{" class=\"num\"" if i == len(cols) - 1 else ""}>{esc(c)}</th>'
                    for i, c in enumerate(cols or [str(i + 1) for i in range(len(rows[0]) if rows else 0)]))
                trs = []
                for row in rows:
                    cells = "\n".join(
                        f'          <td{" class=\"num\"" if i == len(row) - 1 else ""}>'
                        f'{esc(_fmt(c, None) if i == len(row) - 1 and isinstance(c, (int, float)) else ("—" if c is None else str(c)))}</td>'
                        for i, c in enumerate(row[: len(row) - 1 if hide else len(row)]))
                    trs.append(f"        <tr>\n{cells}\n        </tr>")
                parts.append("      <table>\n        <thead>\n          <tr>" + head_cells
                             + "</tr>\n        </thead>\n        <tbody>\n" + "\n".join(trs)
                             + "\n        </tbody>\n      </table>")
                cap = blk.get("note")
                if cap:
                    parts.append(f'      <p class="note">{inline(page(cap, where + " note"))}</p>')
                # 表格底下那行小字是给读者做索引用的，所以先说业务名，内部编号放括号里。
                # 「口径：<camelCase>」在业务报告上读起来像引擎日志——这份报告的读者是评审，
                # 不是建模的人（lessons L24）。
                _label = esc(res.get("label") or metric)
                parts.append(f'      <p class="quote">来源：{_label}（内部编号 {esc(metric)}）</p>')
            else:
                problems.append(f"{where}: 未知的块类型 {kind!r}")
        parts.append("    </div>")
        body.append("\n".join(parts))

    footer = page(decl.get("footer") or "", "footer")
    if footer:
        body.append(f'    <div class="footer">{inline(footer)}</div>')

    stamp = base.get("stamp") or ""
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{esc(decl.get('title') or '')}</title>
  <style>{CSS}  </style>
</head>
<body>
  <div class="container">
    <header>
      {"".join(f"      {h}" + chr(10) for h in head)}    </header>
{"".join(b + chr(10) for b in body)}    <div class="footer" style="font-size:12px;opacity:.8">
      由本体编译生成 · {esc(stamp)} · 每个数字都来自已声明指标（报告中不含手打数字）
    </div>
  </div>
</body>
</html>
"""
    return doc, problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True, help="ontology key, e.g. cream_pilot")
    ap.add_argument("--decl", default="", help="report.json (defaults to the profile's own)")
    ap.add_argument("--out", default="", help="output html (defaults to work/<key>/report.html)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    profile_dir = PROFILES / args.key
    if not profile_dir.is_dir():
        print(f"no profile at {profile_dir}", file=sys.stderr)
        return 2
    settings = sorted(profile_dir.glob("*_settings.json"))
    if not settings:
        print(f"no *_settings.json in {profile_dir}", file=sys.stderr)
        return 2
    decl_path = pathlib.Path(args.decl) if args.decl else profile_dir / "report.json"
    if not decl_path.is_file():
        print(f"no report declaration at {decl_path}", file=sys.stderr)
        return 2

    decl = json.loads(decl_path.read_text(encoding="utf-8"))
    psycopg2, actions, sqlgen, rd = _bootstrap(settings[0].resolve())
    g = sqlgen.load()
    conn = psycopg2.connect(**actions.dsn())
    cur = conn.cursor()
    try:
        # every metric the declaration mentions, compiled through the SAME path the board uses
        names = [k.get("metric") for k in decl.get("kpis") or [] if k.get("metric")]
        names += [b.get("metric") for s in decl.get("sections") or []
                  for b in s.get("blocks") or [] if b.get("metric")]
        # EVERY string in the declaration, not only a prose block's `text`. A `{metric}` inside a
        # `list` item or a table's `note` is validated by render() but was never compiled here, so
        # the report refused to write with "没有编译值（None）" — measured 2026-12-10 on esg_os_v1,
        # where the first declaration to put a placeholder in a list item could not be built at all.
        def _strings(node):
            if isinstance(node, str):
                yield node
            elif isinstance(node, dict):
                for v in node.values():
                    yield from _strings(v)
            elif isinstance(node, list):
                for v in node:
                    yield from _strings(v)

        for blob in _strings(decl):
            names += [m[0] for m in PLACEHOLDER.findall(blob or "")]
        uniq = list(dict.fromkeys(n for n in names if n))
        results = {n: rd.run_metric(cur, g, n) for n in uniq}
    finally:
        cur.close()
        conn.close()

    import datetime as _dt
    doc, problems = render(decl, results,
                           {"stamp": _dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
    if problems:
        print("REFUSING TO WRITE — 报告里有会与数据脱钩的东西：", file=sys.stderr)
        for p in problems:
            print(f"  · {p}", file=sys.stderr)
        return 1

    out = pathlib.Path(args.out) if args.out else REPO / "work" / args.key / "report.html"
    if args.dry_run:
        print(f"[dry-run] would write {out}  ({len(doc)} chars, {len(uniq)} metrics compiled)")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    print(f"[OK] {out}  ({len(doc):,} chars · {len(uniq)} metrics compiled · 0 hand-typed numbers)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
