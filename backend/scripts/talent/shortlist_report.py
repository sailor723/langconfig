#!/usr/bin/env python3
"""短名单 + 报告：从「这一池简历」里给出 N 个人（默认 5，可 5–10）和一份能给人看的报告。

规矩（沿用第 3/5 步）：
  · 只在 `work/talent/pools/<JD>.yaml` 这一池里挑，不做全库交叉比对；
  · 先排除：**essential 要求被判「不满足」**的剔除，其余保留（读不到 ≠ 不合格）；
  · 再排序：满足条数 desc → 未知条数 asc（确定性，不重算）；
  · 目标人数由调用方给；为凑数放宽**必须记账**。

产物：
  work/talent/shortlist/<JD>.yaml         结构化名单（机读）
  work/talent/reports/<JD>-短名单.md       报告（人读）

用法：
    python -m scripts.talent.shortlist_report --jd RYRXVY5R --target 5
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

from scripts.talent.evaluate import load_candidates, overlay_llm, overlay_hr  # noqa: E402
from scripts.talent.pick_final import load_inputs, judge_all                  # noqa: E402

TALENT = ROOT / "work" / "talent"
POOLS = TALENT / "pools"
OUT_SL = TALENT / "shortlist"
OUT_REP = TALENT / "reports"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jd", required=True)
    ap.add_argument("--target", type=int, default=5, help="要几个人（建议 5–10）")
    args = ap.parse_args()

    pool_p = POOLS / f"{args.jd}.yaml"
    if not pool_p.is_file():
        print(f"没有池清单 {pool_p.relative_to(ROOT)} —— 先跑 ingest_cv_batch")
        return 2
    pool = yaml.safe_load(pool_p.read_text(encoding="utf-8")) or {}
    ids = [i for i in (pool.get("ids") or [])]
    if not ids:
        print("池是空的")
        return 2

    cat, lib, link, atts = load_inputs(args.jd)
    cands = {c["id"]: c for c in load_candidates()}
    overlay_llm(list(cands.values()))
    overlay_hr(list(cands.values()))

    rows, excluded, unknown_total = [], [], 0
    for cid in ids:
        cand = cands.get(cid)
        if cand is None:
            excluded.append({"candidate": cid, "why": "不在 ABox（没落盘）"})
            continue
        res = judge_all(cand, link, lib, atts)
        v = {req: r["state"] for req, r in res.items()}
        ess_fail = [req for req, st in v.items()
                    if st == "不满足" and any(c["requirement"] == req and c.get("tier") == "essential"
                                              for c in link["citations"])]
        sat = sum(1 for st in v.values() if st == "满足")
        unk = sum(1 for st in v.values() if st == "未知")
        unknown_total += unk
        rows.append({"candidate": cid, "satisfied": sat, "unknown": unk,
                     "verdicts": v, "essential_fail": ess_fail})
        if ess_fail:
            excluded.append({"candidate": cid, "why": "essential 不满足", "requirements": ess_fail})

    kept = [r for r in rows if not r["essential_fail"]]
    kept.sort(key=lambda r: (-r["satisfied"], r["unknown"], r["candidate"]))
    picked, relaxed = kept[: args.target], kept[args.target:]
    for r in relaxed:
        r["note"] = "超出目标人数，未入名单（为凑数放进来的话要在这里记账）"

    OUT_SL.mkdir(parents=True, exist_ok=True)
    OUT_REP.mkdir(parents=True, exist_ok=True)
    rec = {"jd": args.jd, "step": "3 短名单（池内）", "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
           "target": args.target, "count": {"pool": len(ids), "kept": len(kept),
                                            "picked": len(picked), "excluded": len(excluded)},
           "picked": picked, "excluded": excluded, "relaxed_out": relaxed}
    sl_p = OUT_SL / f"{args.jd}.yaml"
    sl_p.write_text(yaml.safe_dump(rec, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8")

    # ── 报告
    CN = ["一", "二", "三", "四", "五", "六"]
    sn = 0
    L = [f"# {args.jd} · 短名单（{len(picked)} 人）", "",
         f"生成时间 {rec['generated_at']} · 池 {len(ids)} 份 · 保留 {len(kept)} · 排除 {len(excluded)} · 目标 {args.target}", ""]
    L += [f"## {CN[sn]}、怎么判的".replace(CN[sn], CN[sn]), ""]
    L = [x.replace(f"## {CN[sn]}、怎么判的", f"## {CN[sn]}、怎么判的") for x in L]
    L += ["先按 **essential 要求**排除（判「不满足」才剔，读不到一律保留），",
          "再按 **满足条数 → 未知条数** 排序取前 N。排序是确定性的，不含人工判断。", ""]
    L += ["| 条款 | 层级 | 客户原文（逐字，含行号） |", "|---|---|---|"]
    for c in link["citations"]:
        L.append(f"| {c['id']} | {c.get('tier')} | L{c.get('txt_line')} {c.get('verbatim', '')[:44]} |")
    sn += 1
    L += ["", f"## {CN[sn]}、名单（{len(picked)} 人）", ""]
    for i, r in enumerate(picked, 1):
        L.append(f"### {i}. {r['candidate']}")
        L.append(f"- 满足 **{r['satisfied']}** 条 · 未知 **{r['unknown']}** 条")
        detail = "；".join(f"{k}={v}" for k, v in r["verdicts"].items())
        L.append(f"- 逐条：{detail}")
        L.append("")
    if excluded:
        sn += 1
        L += [f"## {CN[sn]}、排除", ""]
        for e in excluded:
            L.append(f"- `{e['candidate']}`：{e['why']}" + (f"（{e.get('requirements')}）" if e.get("requirements") else ""))
        L.append("")
    if relaxed:
        sn += 1
        L += [f"## {CN[sn]}、超出目标人数（未入名单）", ""]
        for r in relaxed:
            L.append(f"- `{r['candidate']}`：满足 {r['satisfied']} · 未知 {r['unknown']}")
        L.append("")
    sn += 1
    L += [f"## {CN[sn]}、这份名单不能回答什么", "",
          f"- 全池「未知」合计 **{unknown_total}** 条：这些格子在简历里读不到，**不等于不合格**，要一面问；",
          "- 这是**池内**短名单，没有做全库交叉比对 —— 换一批简历结论会变；",
          "- 排序只反映「已写下来的证据多少」，写得细的人会靠前，这是已知偏差。", ""]
    rep_p = OUT_REP / f"{args.jd}-短名单.md"
    rep_p.write_text("\n".join(L) + "\n", encoding="utf-8")

    print(f"名单: {sl_p.relative_to(ROOT)}")
    print(f"报告: {rep_p.relative_to(ROOT)}")
    print(f"池 {len(ids)} → 保留 {len(kept)} → 入名单 {len(picked)}（排除 {len(excluded)}）")
    for r in picked:
        print(f"  ✓ {r['candidate']}: 满足 {r['satisfied']} / 未知 {r['unknown']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
