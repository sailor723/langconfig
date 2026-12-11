#!/usr/bin/env python
"""Bring the skill table back in line with the filesystem: dead rows out, stale paths fixed.

Why this exists
---------------
The skill catalogue is a database table indexed from the filesystem, and the index only ever adds.
Rename a skill, or move the install directory, and rows survive that no longer describe anything:
the Skills page then lists the same skill twice — the current one and a ghost wearing the body it
had before — and both read as normal entries, because a row renders the same whether or not
anything backs it.

How a ghost is decided
----------------------
**By id against a fresh scan of the disk, never by `source_path`.** The path check looks obvious and
is a trap. Measured (2026-12-11, ECS): the install was upgraded by copying into
`/root/langconfig.new` and then moving it to `/root/langconfig`. `cp -a` preserved mtimes, and
`_load_and_index_skill` only rewrites a row when the file is *newer*, so 104 of 130 rows kept the
dead prefix while their skills sat happily on disk. A path-based prune would have called those 104
live skills ghosts and deleted the catalogue.

So the two questions are separate:

* **is the id on disk?** — no means ghost (`--apply` deletes the row);
* **does the row point at the right directory?** — no means stale path (`--repair-paths` rewrites it
  to where the scan actually found the skill). Harmless to a chat, fatal to "show me this skill's
  files", which reads `source_path` directly.

What is never deleted
---------------------
Personal and project skills live in the database first and their path is a mirror; only a row that
claims to be builtin and whose id the builtin scan cannot find qualifies. A personal row with a
missing mirror is a different (and non-destructive) problem.

Usage
-----
    # list both groups (no writes)
    .venv/bin/python scripts/prune_ghost_skills.py

    # delete ghosts and repoint stale paths
    .venv/bin/python scripts/prune_ghost_skills.py --apply --repair-paths

    # machine-readable, for comparing two installs
    .venv/bin/python scripts/prune_ghost_skills.py --json

Then let the running registry see it (or just restart, which prunes by id on its own):

    curl -s -X POST http://127.0.0.1:8765/api/skills/reload-all
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

for _p in Path(__file__).resolve().parents:
    if (_p / "pyproject.toml").exists():
        sys.path.insert(0, str(_p))
        break

from sqlalchemy import select  # noqa: E402

from core.skills.sync import DEFAULT_BUILTIN_SKILLS_ROOT  # noqa: E402
from db.database import SessionLocal  # noqa: E402
from models.skill import Skill, SkillSourceType  # noqa: E402


def scan_builtin() -> dict[str, str]:
    """`skill_id -> directory` for every SKILL.md under the live builtin root.

    The id is the **directory basename**, exactly as `SkillLoader` derives it
    (`core/skills/loader.py:245`). Reading the frontmatter `name` instead would make every
    translated skill look like a ghost: `triage` carries `name: Triage（分诊）`, and no row is
    keyed on the display name.
    """
    root = Path(DEFAULT_BUILTIN_SKILLS_ROOT)
    found: dict[str, str] = {}
    if not root.is_dir():
        return found
    for md in sorted(root.rglob("SKILL.md")):
        found[md.parent.name] = str(md.parent)
    return found


def classify(db, on_disk: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Split builtin rows into (ghosts, stale-path rows)."""
    ghosts, stale = [], []
    for row in db.execute(select(Skill).order_by(Skill.skill_id)).scalars():
        if row.source_type != SkillSourceType.BUILTIN:
            continue
        live_dir = on_disk.get(row.skill_id)
        if live_dir is None:
            ghosts.append(
                {
                    "skill_id": row.skill_id,
                    "name": row.name,
                    "source_path": row.source_path,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                }
            )
            continue
        if (row.source_path or "").strip() != live_dir:
            stale.append({"skill_id": row.skill_id, "source_path": row.source_path, "live_dir": live_dir})
    return ghosts, stale


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="delete ghost rows (default: list only)")
    ap.add_argument("--repair-paths", action="store_true", help="repoint source_path at the live directory")
    ap.add_argument("--json", action="store_true", help="print both groups as JSON")
    args = ap.parse_args()

    on_disk = scan_builtin()
    db = SessionLocal()
    try:
        ghosts, stale = classify(db, on_disk)
        if args.json:
            print(json.dumps({"on_disk": len(on_disk), "ghosts": ghosts, "stale_paths": stale},
                             ensure_ascii=False, indent=2))
        else:
            print(f"磁盘上 {len(on_disk)} 个 builtin 技能")
            if ghosts:
                print(f"\n幽灵 {len(ghosts)} 条（库里有行，磁盘上没有这个 id）：")
                for g in ghosts:
                    print(f"  {g['skill_id']:28} {g['source_path']}")
            else:
                print("\n幽灵 0 条。")
            if stale:
                print(f"\n路径过期 {len(stale)} 条（技能在，但行指向的目录已经不在）：")
                for s in stale:
                    print(f"  {s['skill_id']:28} {s['source_path']}\n  {'':28} -> {s['live_dir']}")
            else:
                print("路径过期 0 条。")

        wrote = False
        if ghosts and args.apply:
            for g in ghosts:
                row = db.execute(select(Skill).where(Skill.skill_id == g["skill_id"])).scalar_one_or_none()
                if row is not None:
                    db.delete(row)
            wrote = True
            print(f"\n已删除 {len(ghosts)} 条幽灵。")
        if stale and args.repair_paths:
            for s in stale:
                row = db.execute(select(Skill).where(Skill.skill_id == s["skill_id"])).scalar_one_or_none()
                if row is not None:
                    row.source_path = s["live_dir"]
            wrote = True
            print(f"已修正 {len(stale)} 条路径。")
        if wrote:
            db.commit()
            print("让运行中的注册表跟上：curl -s -X POST http://127.0.0.1:8765/api/skills/reload-all")
        elif ghosts or stale:
            print("\n（只列出，未写库。加 --apply / --repair-paths 才动手。）")
    finally:
        db.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
