"""The skill table must describe what is on disk — no dead rows, no dead paths, no twin names.

The catalogue is a table indexed from the filesystem, and the index only ever adds. Two different
failures follow, and they look alike from the UI:

* **a ghost** — a renamed skill leaves its old id behind. The Skills page lists the same skill
  twice, under the same Chinese name, and the ghost still carries the body it had before the
  rename, so an agent resolving the old id reads a different procedure than the one on disk. This
  is how it was reported: "there are 2 build ontology from db".
* **a dead path** — the install directory moved and rows kept the old prefix. The skill still runs
  (it is loaded from disk), but the editor's file tree 404s, because that reads `source_path`.

Three guards, because the cause, the path and the symptom are different questions — and because the
obvious rule (delete any row whose `source_path` is missing) is wrong in the second case: on ECS that
rule would have deleted 104 live skills rather than the ten dead ones.

These are DB-backed on purpose (they are about rows, not files). When one fires, the repair is
`backend/scripts/prune_ghost_skills.py --apply --repair-paths`, then `POST /api/skills/reload-all`.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from prune_ghost_skills import classify, scan_builtin  # noqa: E402

from db.database import SessionLocal  # noqa: E402
from models.skill import Skill, SkillSourceType  # noqa: E402


def _builtin_rows():
    db = SessionLocal()
    try:
        return (
            db.query(Skill)
            .filter(Skill.source_type == SkillSourceType.BUILTIN)
            .order_by(Skill.skill_id)
            .all()
        )
    finally:
        db.close()


def test_scan_finds_the_builtin_skills_the_loader_would_load():
    """The scan keys on the directory name, as `SkillLoader` does; a frontmatter name would not do.

    Cheap sanity check on the helper the other two tests trust: `triage` carries
    `name: Triage（分诊）`, and a scan that used it would report every translated skill as a ghost.
    """
    on_disk = scan_builtin()
    assert len(on_disk) >= 100
    assert "triage" in on_disk
    assert all(Path(d).name == sid for sid, d in on_disk.items())


def test_no_builtin_row_whose_skill_the_disk_no_longer_has():
    db = SessionLocal()
    try:
        ghosts, _stale = classify(db, scan_builtin())
    finally:
        db.close()

    assert not ghosts, (
        "builtin skill rows the filesystem no longer offers (a rename left them behind):\n  "
        + "\n  ".join(f"{g['skill_id']} -> {g['source_path']}" for g in ghosts)
        + "\nrepair: backend/scripts/prune_ghost_skills.py --apply"
    )


def test_no_builtin_row_points_at_a_directory_other_than_where_the_skill_lives():
    db = SessionLocal()
    try:
        _ghosts, stale = classify(db, scan_builtin())
    finally:
        db.close()

    assert not stale, (
        "builtin rows whose source_path is not the live directory (the install moved):\n  "
        + "\n  ".join(f"{s['skill_id']}: {s['source_path']} -> {s['live_dir']}" for s in stale)
        + "\nrepair: backend/scripts/prune_ghost_skills.py --repair-paths"
    )


def test_no_two_builtin_rows_share_a_display_name():
    """The symptom the user sees: two rows that read identically cannot be told apart."""
    by_name = defaultdict(list)
    for row in _builtin_rows():
        by_name[(row.name or "").strip()].append(row.skill_id)

    collisions = {name: ids for name, ids in by_name.items() if name and len(ids) > 1}

    assert not collisions, (
        "two builtin skills under one display name:\n  "
        + "\n  ".join(f"{name!r} -> {ids}" for name, ids in collisions.items())
    )


def test_the_prune_only_ever_targets_builtin_rows():
    """Personal/project skills live in the database first; a missing mirror is not proof they are gone.

    Pinned because the opposite rule — delete anything unbacked — would wipe a personal skill the
    moment its working copy moved out of the sandbox. The classifier therefore filters on
    source_type before anything else.
    """
    db = SessionLocal()
    try:
        ghosts, stale = classify(db, scan_builtin())
        builtin_ids = {row.skill_id for row in _builtin_rows()}
    finally:
        db.close()

    leaked = [t["skill_id"] for t in (*ghosts, *stale) if t["skill_id"] not in builtin_ids]
    assert not leaked, f"the repair would touch non-builtin skills: {leaked}"
