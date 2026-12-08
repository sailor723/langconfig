#!/usr/bin/env python3
"""promote_cv —— 把 cv_draft 的抽取结果落成 ABox 里的候选人。

缺这一环时，第 3/4/5 步只能靠调用方现拼 dict 绕过（本轮 RYRXVY5R 就是这么跑的）。
设计上守三条：
  · 默认 --dry：只打印将要写入的三元组，不动 abox.ttl；
  · --append：以**完整 URI 的 Turtle 三元组**追加，不重排整个 ABox（避免 15k 行文件的巨型 diff）；
  · 只写有引文的值：抽取层给了 quote 的才写，读不出的不写（null ≠ 0）。

用法：
    python -m scripts.talent.promote_cv --id GDong_202608            # 预览
    python -m scripts.talent.promote_cv --id GDong_202608 --append   # 追加
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
TALENT = ROOT / "work" / "talent"
DRAFT = TALENT / "cv_draft"
PROFILE = ROOT / "backend" / "features" / "ontology" / "profiles" / "talent_v1" / "talent_v1_settings.json"
CATALOG = TALENT / "component_catalog.yaml"


def load_profile() -> tuple[str, pathlib.Path]:
    s = json.loads(PROFILE.read_text(encoding="utf-8"))
    base = PROFILE.parent
    abox = base / (s.get("abox") or "abox.ttl")
    return (s.get("ns") or "").rstrip("#") + "#", abox


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--append", action="store_true", help="真的追加进 abox.ttl")
    args = ap.parse_args()

    draft_p = DRAFT / f"{args.id}.json"
    if not draft_p.is_file():
        print(f"缺 {draft_p.relative_to(ROOT)} —— 先跑 llm_extract_cv")
        return 2
    doc = json.loads(draft_p.read_text(encoding="utf-8"))
    raw = doc.get("raw") or {}

    ns, abox = load_profile()
    cat = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    by_label = {c["label"].lower(): c["id"] for c in cat["components"]}
    by_id = {c["id"] for c in cat["components"]}

    def comp(name: str) -> str | None:
        n = (name or "").strip()
        return n if n in by_id else by_label.get(n.lower())

    triples: list[str] = [f"<{ns}{args.id}> a <{ns}Candidate> ."]
    skipped = []
    for field, prop in (("age", "age"), ("education_rank", "educationRank"),
                        ("years_experience", "yearsExperience")):
        item = raw.get(field) or {}
        val, quote = item.get("value"), item.get("quote")
        if val is None:
            skipped.append(f"{field}(null)")
            continue
        if not quote:
            skipped.append(f"{field}(无引文)")
            continue
        lit = val if isinstance(val, (int, float)) else f'"{val}"'
        triples.append(f"<{ns}{args.id}> <{ns}{prop}> {lit} .")

    skills = []
    for s in raw.get("skills") or []:
        cid = comp(s.get("name"))
        if not cid or not s.get("quote"):
            skipped.append(f"skill:{s.get('name')}(无组件或无引文)")
            continue
        if cid not in skills:
            skills.append(cid)
            triples.append(f"<{ns}{args.id}> <{ns}hasSkill> <{ns}{cid}> .")

    print(f"候选人 {args.id} → {abox.relative_to(ROOT)}")
    print(f"  三元组 {len(triples)} 条（技能 {len(skills)}）")
    for t in triples:
        print("   ", t)
    if skipped:
        print("  跳过:", ", ".join(skipped[:8]))

    if not args.append:
        print("\n（--dry）没有写入。加 --append 才落盘。")
        return 0

    text = abox.read_text(encoding="utf-8")
    if f"<{ns}{args.id}>" in text:
        print("ABox 里已有该候选人 —— 先手工确认是否要覆盖，本脚本不覆盖。")
        return 3
    abox.write_text(text.rstrip("\n") + "\n\n# ── promote_cv 追加 ──\n" + "\n".join(triples) + "\n",
                    encoding="utf-8")
    print(f"已追加 {len(triples)} 条到 {abox.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
