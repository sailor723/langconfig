#!/usr/bin/env python3
"""Deterministic extractor: EcoVadis xlsx → flat per-question markdown.

Hand-typing the extract is how the G briefing lost its sibling option rows and
claimed "1 + 1 creditable options" for what is really "2 + 6".  This script
exists so the extract is *derived*, never retyped:

    backend/.venv/bin/python backend/scripts/mock/extract_questionnaire.py \
        --out <dir> FBP100xs FB330xs

Every option row in the sheet is emitted, including the escape rows
("No policy yet/I don't know", "Other actions …"), and each row is tagged so
nobody has to guess later whether it was counted as a claim.

Caveat that stays in the output: the escape/other rows are emitted but marked
`NOT-A-CLAIM`, mirroring the convention already used for LAB100/LAB313/LAB600
(5→4, 14→12, 5→4 creditable claims).
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import openpyxl

XLSX = (
    pathlib.Path(__file__).resolve().parents[3]
    / "cases"
    / "Ecovadis assessment questionnaire.xlsx"
)

# An option row whose text matches one of these is an escape hatch, not a claim.
ESCAPE_MARKERS = (
    "No policy yet",
    "No actions yet",
    "Not yet monitored",
    "Other actions on",
    "Other policies on",
)

NOT_A_CLAIM = "<!-- NOT-A-CLAIM: 逃生选项，不计入 claim 数 -->"


def is_escape(text: str) -> bool:
    return any(m.lower() in text.lower() for m in ESCAPE_MARKERS)


def load_questions(xlsx: pathlib.Path) -> dict[str, dict]:
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    ws = wb["Questionnaire"]
    cur: dict | None = None
    out: dict[str, dict] = {}
    for r in range(2, ws.max_row + 1):
        theme = ws.cell(r, 1).value
        name = ws.cell(r, 5).value
        code = ws.cell(r, 6).value
        impact = ws.cell(r, 7).value
        attachment = ws.cell(r, 8).value
        question = ws.cell(r, 9).value
        option = ws.cell(r, 10).value
        examples = ws.cell(r, 11).value
        if code and str(code).strip():
            cur = {
                "code": str(code).strip(),
                "theme": (theme or "").strip(),
                "name": (name or "").strip(),
                "impact": (impact or "").strip(),
                "attachment": (attachment or "").strip(),
                "question": str(question or "").strip(),
                "options": [],
            }
            out[cur["code"]] = cur
        if cur is not None and option and str(option).strip():
            cur["options"].append(
                {
                    "text": str(option).strip(),
                    "examples": str(examples or "").strip(),
                    "row": r,
                }
            )
    return out


def render(q: dict) -> str:
    lines = [
        f"## {q['code']} {q['name']}",
        "",
        f"- 主题：{q['theme']}",
        f"- 是否可附件：{q['attachment'] or 'N/A'}",
        f"- 分数影响：{q['impact'] or 'N/A'}",
        "",
        f"**题干**：{q['question']}",
        "",
        f"**选项（共 {len(q['options'])} 行，逐行照录 sheet 第 10 列）**",
        "",
    ]
    creditable = 0
    for i, opt in enumerate(q["options"], 1):
        escape = is_escape(opt["text"])
        if not escape:
            creditable += 1
        tag = NOT_A_CLAIM if escape else f"<!-- CLAIM: {q['code']}#opt-{i:02d} -->"
        lines.append(f"{i}. {opt['text'].replace(chr(10), ' ')}")
        if escape:
            lines.append(f"   {tag}")
    lines += [
        "",
        f"**本文件可计分选项数 = {creditable}（总行数 {len(q['options'])} 减去逃生行）**",
        "",
    ]
    for opt in q["options"]:
        if opt["examples"]:
            lines += [
                f"**{opt['text'][:40]}… 的附件指引**",
                "",
                opt["examples"],
                "",
            ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="+")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--xlsx", default=str(XLSX))
    args = ap.parse_args()

    xlsx = pathlib.Path(args.xlsx)
    if not xlsx.exists():
        print(f"[FAIL] xlsx not found: {xlsx}", file=sys.stderr)
        return 2

    qs = load_questions(xlsx)
    missing = [c for c in args.codes if c not in qs]
    if missing:
        print(f"[FAIL] codes not in sheet: {missing}", file=sys.stderr)
        return 2

    outdir = pathlib.Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    total = 0
    head = [
        "# EcoVadis 小企业版问卷 · 逐题干与逐选项照录",
        "",
        f"来源：`{xlsx.name}` → `Questionnaire` 表，由 "
        "`backend/scripts/mock/extract_questionnaire.py` 机械生成，未手工改写。",
        "",
        "抽取范围：" + "、".join(f"`{c}`" for c in args.codes),
        "",
        "标注约定：`<!-- CLAIM: … -->` 是可计分主张；"
        "`NOT-A-CLAIM` 是逃生选项（No policy yet / Other actions …），"
        "与 LAB100(5→4)、LAB313(14→12)、LAB600(5→4) 的口径一致。",
        "",
    ]
    body = []
    for code in args.codes:
        q = qs[code]
        body.append(render(q))
        body.append("")
        total += sum(1 for o in q["options"] if not is_escape(o["text"]))

    tail = [
        "---",
        "",
        f"合计可计分选项数 = {total}。",
        "",
        "本文件不包含任何政策结论、不判定得分、不含行业参照值。"
        "它只回答「问卷问了几题、每题有几行选项、哪几行是逃生行」。",
        "",
    ]

    slug = "_".join(c.replace("xs", "") for c in args.codes)
    path = outdir / f"ecovadis_{slug}.md"
    path.write_text("\n".join(head + body + tail), encoding="utf-8")
    print(f"[OK] {path}  可计分选项合计 = {total}")
    for code in args.codes:
        n = sum(1 for o in qs[code]["options"] if not is_escape(o["text"]))
        print(f"     {code}: {len(qs[code]['options'])} 行 → {n} 可计分")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
