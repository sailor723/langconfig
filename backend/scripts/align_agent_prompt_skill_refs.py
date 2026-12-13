#!/usr/bin/env python
"""Point every string in a template row at the skills that actually exist.

Why this exists
---------------
A skill's id is not a label; it is the address an agent reads to find the procedure. Rename a skill
and every place that names the old id becomes a dead pointer — but nothing fails loudly. The agent
opens the chat, does not find the skill, and reports something vague that looks like a model
limitation.

One rename wave (measured 2026-12-11, `build-ontology-from-db` → `db-ontology-build` and eight more)
left **four** silent pointers in the same rows:

1. `config.skill_params` keys stopped equalling the pin names, so the parameter block rendered as an
   empty dict and nine agents forgot which key/database they were building — `seeds/in/backfill_skill_param_keys.py` fixed those;
2. eleven templates' prompt **bodies** still told the agent to read the retired ids;
3. eight templates' embedded **`agent_docs`** said the same, so even a repaired body still ended with
   a dead instruction;
4. `config.subagents[].name` still carried the retired ids, and the seed SQL that carries all of this
   to other machines had 52 hits.

That is why this script rewrites the **whole `config` document as text** rather than three known
fields: a rename touches skills, params, subagents, middleware and paths alike, and a guard that
knows only about prompt bodies would keep missing them.

The machine tail is never hand-edited: after the text pass the prompt is re-baked from the row with
the same builder the chat path uses, keeping the `**Workspace**` value the row already displayed so
the view does not quietly switch to the fallback directory.

Usage
-----
    cd backend
    .venv/bin/python scripts/align_agent_prompt_skill_refs.py            # report only
    .venv/bin/python scripts/align_agent_prompt_skill_refs.py --apply
    .venv/bin/python scripts/align_agent_prompt_skill_refs.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

SEED_SQL = BACKEND_ROOT / "scripts/seeds/in/deep_agents_merge.sql"

#: Retired skill id → the id that replaced it.
#:
#: A judgement list, not something git can infer: the rename commits move the directory and rewrite
#: the file, so `--diff-filter=D` never shows the old name. The first four pairs are the same
#: knowledge `seeds/in/backfill_skill_param_keys.py` carries for `skill_params`, and the guard test
#: compares the two maps so one cannot drift from the other.
RENAMES: dict[str, str] = {
    "build-ontology-from-db": "db-ontology-build",
    "edit-ontology-metrics": "db-ontology-metrics",
    "answer-ontology-question": "db-ontology-ask",
    "build-ontology-dashboard": "db-ontology-dashboard",
    "db-query": "db-sql-query",
    "sql-query": "db-sql-query",
    "sql-analyst": "db-sql-analyst",
    "excel-csv-to-postgres": "db-excel-to-postgres",
    "sqlite-to-postgres": "db-sqlite-to-postgres",
}


def _boundary(ident: str) -> re.Pattern[str]:
    """Match a bare id, never a fragment of a longer hyphenated one.

    `sql-query` is a substring of `db-sql-query`, `sqlite-to-postgres` of `db-sqlite-to-postgres`;
    a naive replace would produce `db-db-sql-query`, so the boundary excludes `-` as well.
    """
    return re.compile(rf"(?<![\w-]){re.escape(ident)}(?![\w-])")


def rewrite(text: str) -> tuple[str, dict[str, int]]:
    """Replace every retired id with its current one; report what was touched."""
    hits: dict[str, int] = {}
    for old, new in RENAMES.items():
        text, n = _boundary(old).subn(new, text)
        if n:
            hits[old] = n
    return text, hits


def _workspace_of(prompt: str) -> str | None:
    """The `**Workspace**` value the row displays, so a re-bake keeps showing the same one."""
    m = re.search(r"\*\*Workspace\*\*: (\S+)", prompt or "")
    return m.group(1) if m else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="rewrite rows and the seed file")
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    args = ap.parse_args()

    from sqlalchemy import select

    from core.agents.identity import _strip_identity_block, build_identity_system_prompt
    from db.database import SessionLocal
    from models.deep_agent import DeepAgentTemplate

    db = SessionLocal()
    try:
        rows = db.execute(select(DeepAgentTemplate).order_by(DeepAgentTemplate.id)).scalars().all()
        plan = []
        for row in rows:
            cfg = dict(row.config or {})
            cfg_text, cfg_hits = rewrite(json.dumps(cfg, ensure_ascii=False))
            docs = dict(row.agent_docs or {})
            docs_hits: dict[str, dict[str, int]] = {}
            for fname, text in list(docs.items()):
                if isinstance(text, str):
                    new_text, h = rewrite(text)
                    if h:
                        docs[fname] = new_text
                        docs_hits[fname] = h
            if cfg_hits or docs_hits:
                plan.append({"id": row.id, "name": row.name, "cfg_hits": cfg_hits,
                             "docs_hits": docs_hits, "cfg": json.loads(cfg_text), "docs": docs,
                             "stored": cfg.get("system_prompt") or ""})
    finally:
        db.close()

    seed_text = SEED_SQL.read_text(encoding="utf-8") if SEED_SQL.exists() else ""
    seed_fixed, seed_hits = rewrite(seed_text)

    if args.json:
        print(json.dumps({
            "templates": [{"id": f["id"], "name": f["name"], "config": f["cfg_hits"],
                           "agent_docs": f["docs_hits"]} for f in plan],
            "seed_sql": seed_hits,
        }, ensure_ascii=False, indent=2))
    else:
        if plan:
            print(f"{len(plan)} 个模板的行里还留着退役技能 id：")
            for f in plan:
                bits = [f"{o}→{RENAMES[o]}×{n}" for o, n in f["cfg_hits"].items()]
                bits += [f"{fn}:{sum(h.values())}处" for fn, h in f["docs_hits"].items()]
                print(f"  {f['id']:4} {f['name'][:30]:32} " + ", ".join(bits))
        if seed_hits:
            print(f"\n种子 SQL：{SEED_SQL.name} 里 {sum(seed_hits.values())} 处")
        if not plan and not seed_hits:
            print("没有过期引用：行里的每个字符串与种子文件都指向现存的技能。")

    if not args.apply or not (plan or seed_hits):
        if plan or seed_hits:
            print("\n（只列出，未写。加 --apply 才改库与种子文件。）")
        return 0

    print()
    for f in plan:
        cfg = f["cfg"]
        body = _strip_identity_block(f["stored"])
        ws = _workspace_of(f["stored"])
        if ws:
            cfg["system_prompt"] = build_identity_system_prompt(body, f["id"], ws, f["docs"])
        db = SessionLocal()
        try:
            row = db.get(DeepAgentTemplate, f["id"])
            row.config = cfg
            row.agent_docs = f["docs"]
            db.commit()
            after = (row.config or {}).get("system_prompt") or ""
        finally:
            db.close()
        if _strip_identity_block(after) != body:
            raise SystemExit(f"agent {f['id']}: 正文被改动了，停下来人工看")
        print(f"  {f['id']:4} ok  正文未变；尾巴按已显示的 workspace 重烤（{len(after):,} 字符）")

    if seed_hits:
        SEED_SQL.write_text(seed_fixed, encoding="utf-8")
        print(f"种子 SQL：已改写 {sum(seed_hits.values())} 处")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
