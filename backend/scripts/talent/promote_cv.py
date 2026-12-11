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
FACTS = TALENT / "cv_facts.json"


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

    # ── cv_facts.json：overlay_llm 的数据源（专业/年限/性别/技能明细都靠它）
    def fact(field_key: str, draft_key: str, basis: str = "stated") -> dict | None:
        item = raw.get(draft_key) or {}
        if item.get("value") is None or not item.get("quote"):
            return None
        return {"value": item["value"], "basis": basis,
                "quote": item.get("quote"), "why": item.get("why")}

    facts_entry: dict = {"source_file": doc.get("source_file") or ""}
    for out_key, draft_key in (("age", "age"), ("education_rank", "education_rank"),
                               ("major", "major"), ("gender", "gender"),
                               ("full_time", "full_time")):
        f = fact(out_key, draft_key)
        if f:
            facts_entry[out_key] = f
    y = fact("years", "years_experience")
    if y:
        facts_entry["years"] = y
    sk_items = [{"name": s["name"], "quote": s["quote"]}
                for s in (raw.get("skills") or []) if s.get("name") and s.get("quote")]
    if sk_items:
        facts_entry["skills"] = {"value": sk_items, "basis": "stated"}

    print(f"候选人 {args.id} → {abox.relative_to(ROOT)}")
    print(f"  cv_facts.json 字段: {', '.join(k for k in facts_entry if k != 'source_file')}")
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
        print("ABox 里已有该候选人 —— 跳过三元组，只补 cv_facts.json。")
    else:
        abox.write_text(text.rstrip("\n") + "\n\n# ── promote_cv 追加 ──\n"
                        + "\n".join(triples) + "\n", encoding="utf-8")
        print(f"已追加 {len(triples)} 条到 {abox.relative_to(ROOT)}")

    facts = json.loads(FACTS.read_text(encoding="utf-8")) if FACTS.is_file() else {}
    if args.id in facts:
        print(f"cv_facts.json 里已有 {args.id} —— 不覆盖（先手工删）")
    else:
        facts[args.id] = facts_entry
        FACTS.write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"cv_facts.json 追加 {args.id}（现 {len(facts)} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
