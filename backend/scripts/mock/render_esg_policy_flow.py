#!/usr/bin/env python3
"""把「八项政策要求 → 三道关口 → 通过」画成一张 graphviz 图。

为什么单独写一个脚本而不是手画：**图上的每个数字都必须来自编译出来的指标**。一张手画的
流程图会在数据变化后继续画着旧的 7 / 5 / 3，而没人会去核对它——这正是这块板其他部分
花力气避免的事。这里六个数从 sqlgen 编译、经数据库执行取得，与看板卡片是同一个来源。

结构借鉴 `scripts/talent/render_graph.py`：
  · 每个政策一个 cluster（像它的「每个维度一个 cluster」），**没通过的政策也在图上**，
    只是标红并注明卡在哪一关——「这一项没通过」和「这一项不存在」是两件事。
  · 右侧是漏斗本身（8 → 7 → 5 → 3），数字取自已编译的指标。
  · 图上没有一处手打数字，除了从指标取来的值本身。

用法：
    python -m scripts.mock.render_esg_policy_flow
    ... --open          # 渲染后直接打开 SVG
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
PROFILE = ROOT / "backend/features/ontology/profiles/esg_labor_v1/esg_labor_v1_settings.json"
OUT = ROOT / "work/esg_labor_v1/graph"

FONT = "PingFang SC"
OK_FILL, OK_LINE = "#d8efd8", "#2e7d32"      # 通过
BAD_FILL, BAD_LINE = "#fbe4e4", "#c62828"    # 卡住
GATE_FILL, GATE_LINE = "#eeeeee", "#9e9e9e"  # 关卡
PASS_FILL, PASS_LINE = "#d6e4f0", "#4a7ba7"  # 漏斗节点


def compiled_values(profile: pathlib.Path) -> dict[str, int]:
    """Compile the funnel metrics through the ontology and run them — never hand-typed."""
    sys.path.insert(0, str(ROOT / "backend/features/ontology"))
    import ontology_profile                                    # noqa: PLC0415
    ontology_profile.use(profile)
    import psycopg2                                            # noqa: PLC0415
    import dsn as _dsn                                         # noqa: PLC0415
    import sqlgen                                              # noqa: PLC0415

    g = sqlgen.load()
    cfg = _dsn.resolved(json.loads(profile.read_text(encoding="utf-8")))
    conn = psycopg2.connect(**cfg)
    cur = conn.cursor()
    out: dict[str, int] = {}
    for name in ("policyGridCells", "CellWithPolicyCount", "CellNoPolicyCount",
                 "CellWithObjCount", "CellNoObjCount",
                 "CellEvidenceOkCount", "CellEvidenceBadCount"):
        cur.execute("SAVEPOINT s")
        try:
            cur.execute(sqlgen.compile_metric(g, name).sql)
            out[name] = int(cur.fetchone()[0])
        except Exception:                                      # noqa: BLE001
            cur.execute("ROLLBACK TO SAVEPOINT s")
            out[name] = -1
    # the 8 rows themselves: policy × site × verdict
    cur.execute(sqlgen.compile_metric(g, "policyCellsDetail").sql)
    out["_detail"] = cur.fetchall()
    # which site each policy failed at, and why
    cur.execute(sqlgen.compile_metric(g, "policyCellsByTopicResult").sql)
    out["_by_result"] = cur.fetchall()
    conn.close()
    return out


def build(values: dict[str, int]) -> str:
    n_all = values["policyGridCells"]
    n_doc, n_nodoc = values["CellWithPolicyCount"], values["CellNoPolicyCount"]
    n_obj, n_noobj = values["CellWithObjCount"], values["CellNoObjCount"]
    n_ok, n_bad = values["CellEvidenceOkCount"], values["CellEvidenceBadCount"]
    detail = values["_detail"]

    # 按政策分组，保持声明顺序（数据里的顺序）
    by_policy: dict[str, list[tuple]] = {}
    for topic, site, result, _n in detail:
        by_policy.setdefault(topic, []).append((site, result))

    def esc(s: str) -> str:
        return str(s).replace('"', '\\"')

    L: list[str] = []
    L.append("digraph esg_policy_flow {")
    L.append('  rankdir=LR; compound=true; splines=true; nodesep=0.18; ranksep=1.1;')
    L.append(f'  graph [fontname="{FONT}", bgcolor="white", fontsize=12, '
             f'label="八项政策要求：从发文到通过", labelloc=t, fontsize=16];')
    L.append(f'  node  [fontname="{FONT}", fontsize=10, shape=box, style="rounded,filled"];')
    L.append(f'  edge  [fontname="{FONT}", fontsize=9, arrowsize=0.7];')
    L.append("")

    # ── 左：四项政策，各一个 cluster，两个站点节点。没通过也在图上。
    for i, (topic, sites) in enumerate(by_policy.items()):
        cid = f"cluster_{i}"
        passed = sum(1 for _s, r in sites if r == "有效")
        L.append(f"  subgraph {cid} {{")
        L.append(f'    label="{esc(topic)}　{passed}/{len(sites)} 站点通过"; fontsize=11; '
                 f'style="rounded"; color="{OK_LINE if passed == len(sites) else BAD_LINE}";')
        for j, (site, result) in enumerate(sites):
            nid = f"p{i}s{j}"
            ok = result == "有效"
            L.append(f'    {nid} [label="{esc(site)}\\n{esc(result)}", '
                     f'fillcolor="{OK_FILL if ok else BAD_FILL}", '
                     f'color="{OK_LINE if ok else BAD_LINE}"];')
        L.append("  }")
    L.append("")

    # ── 右：漏斗的三道关 + 通过
    L.append(f'  gate1 [label="① 站点有政策文件\\n{n_doc} / {n_all}", fillcolor="{GATE_FILL}", color="{GATE_LINE}"];')
    L.append(f'  gate2 [label="② 政策有具体承诺\\n{n_obj} / {n_doc}", fillcolor="{GATE_FILL}", color="{GATE_LINE}"];')
    L.append(f'  gate3 [label="③ 证据在时效内\\n{n_ok} / {n_obj}", fillcolor="{PASS_FILL}", color="{PASS_LINE}", penwidth=2];')
    L.append(f'  passed [label="通过审核\\n{n_ok}", fillcolor="{OK_FILL}", color="{OK_LINE}", penwidth=2];')
    L.append("")
    L.append(f'  drop1 [label="卡住：站点未部署\\n{n_nodoc}", fillcolor="{BAD_FILL}", color="{BAD_LINE}", shape=box];')
    L.append(f'  drop2 [label="卡住：政策内容不达要求\\n{n_noobj}", fillcolor="{BAD_FILL}", color="{BAD_LINE}"];')
    L.append(f'  drop3 [label="卡住：证据超时效\\n{n_bad}", fillcolor="{BAD_FILL}", color="{BAD_LINE}"];')
    L.append("")
    L.append(f'  gate1 -> gate2 [label="  {n_obj}", color="{OK_LINE}"];')
    L.append(f'  gate1 -> drop1 [label="  {n_nodoc}", color="{BAD_LINE}"];')
    L.append(f'  gate2 -> gate3 [label="  {n_ok}", color="{OK_LINE}"];')
    L.append(f'  gate2 -> drop2 [label="  {n_noobj}", color="{BAD_LINE}"];')
    L.append(f'  gate3 -> passed [color="{OK_LINE}", penwidth=2];')
    L.append(f'  gate3 -> drop3 [label="  {n_bad}", color="{BAD_LINE}"];')
    L.append("")

    # ── 政策 → 第一关：每条政策一条细线（8 条要求汇入同一个入口）
    for i, (topic, sites) in enumerate(by_policy.items()):
        for j, (_site, _r) in enumerate(sites):
            ok = sum(1 for _s, r in sites if r == "有效") == len(sites)
            L.append(f'  p{i}s{j} -> gate1 [style=dashed, color="{OK_LINE if ok else BAD_LINE}30", '
                     f'arrowsize=0.4, weight=0];')
    L.append("")
    L.append('  { rank=same; gate1; gate2; gate3; }')
    L.append("}")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--profile", default=str(PROFILE))
    args = ap.parse_args()

    values = compiled_values(pathlib.Path(args.profile))
    if values["policyGridCells"] < 0:
        print("pol icyGridCells did not compile — refusing to draw a chart with invented numbers", file=sys.stderr)
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    dot = OUT / "policy_flow.dot"
    dot.write_text(build(values), encoding="utf-8")
    for fmt in ("svg", "png"):
        subprocess.run(["dot", f"-T{fmt}", str(dot), "-o", str(OUT / f"policy_flow.{fmt}")], check=True)
    print(f"wrote {dot.relative_to(ROOT)}")
    print(f"      {OUT.relative_to(ROOT)}/policy_flow.svg · .png")
    print(f"  numbers: {values['policyGridCells']} → 有文件 {values['CellWithPolicyCount']} "
          f"→ 有承诺 {values['CellWithObjCount']} → 通过 {values['CellEvidenceOkCount']}")
    if args.open:
        subprocess.run(["open", str(OUT / "policy_flow.svg")], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
