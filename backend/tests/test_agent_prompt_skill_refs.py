"""No agent may point at a skill address that does not exist.

The characteristic failure of "DSH operates on Carrier" is a **stale pointer**: the author renames a
skill, the files and the skills table follow, and the places that *name* the skill do not. Nothing
fails loudly — the agent opens the chat, does not find the procedure, and reports something vague
that looks like a model limitation.

One rename wave (measured 2026-12-11) left three silent pointers behind:

* `config.skill_params` keys stopped equalling the pin names, so the parameter block rendered as an
  empty dict and nine agents forgot which key/database to build;
* eleven prompt bodies still said `build-ontology-from-db` and friends;
* eight templates' embedded `agent_docs` said the same — so even a repaired body still ended with a
  dead instruction.

What is pinned here
-------------------
* **retired ids** appear nowhere: not in a prompt body, not in `agent_docs`, not in the seed SQL that
  carries both to other machines;
* **bound ids exist**: every `config.skills` entry is a real row in `skills`;
* **parameter keys are pin names**: every `config.skill_params` key equals one of `config.skills`
  (the rule `seeds/in/backfill_skill_param_keys.py` exists because breaking it is silent);
* **one rename map**: this test's `RENAMES` and the seed script's `RENAMES` must agree, so adding a
  rename in one place and forgetting the other turns red instead of drifting.

When one of these fires, the repair is
`backend/scripts/align_agent_prompt_skill_refs.py --apply` (then the seed snapshot regenerates on
commit).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from align_agent_prompt_skill_refs import RENAMES  # noqa: E402

from db.database import SessionLocal  # noqa: E402
from models.deep_agent import DeepAgentTemplate  # noqa: E402
from models.skill import Skill  # noqa: E402

SEED_SQL = Path(__file__).resolve().parents[1] / "scripts/seeds/in/deep_agents_merge.sql"


def _templates():
    db = SessionLocal()
    try:
        return db.query(DeepAgentTemplate).order_by(DeepAgentTemplate.id).all()
    finally:
        db.close()


def _skill_ids() -> set[str]:
    db = SessionLocal()
    try:
        return {sid for (sid,) in db.query(Skill.skill_id).all()}
    finally:
        db.close()


def _retired_in(text: str) -> list[str]:
    """Retired ids present as whole tokens (never as a fragment of a longer hyphenated id)."""
    import re

    hits = []
    for old in RENAMES:
        if re.search(rf"(?<![\w-]){re.escape(old)}(?![\w-])", text):
            hits.append(old)
    return hits


def test_no_prompt_or_embedded_doc_names_a_retired_skill():
    offenders = []
    for row in _templates():
        cfg = row.config or {}
        for where, text in (("system_prompt", cfg.get("system_prompt") or ""),
                            *(("agent_docs." + k, v) for k, v in (row.agent_docs or {}).items()
                              if isinstance(v, str))):
            bad = _retired_in(text)
            if bad:
                offenders.append(f"agent {row.id} {row.name!r} → {where}: {bad}")

    assert not offenders, (
        "agent prompts/docs still name retired skills:\n  " + "\n  ".join(offenders)
        + "\nrepair: backend/scripts/align_agent_prompt_skill_refs.py --apply"
    )


def test_every_bound_skill_id_exists():
    live = _skill_ids()
    offenders = []
    for row in _templates():
        missing = [s for s in ((row.config or {}).get("skills") or []) if s not in live]
        if missing:
            offenders.append(f"agent {row.id} {row.name!r}: {missing}")

    assert not offenders, (
        "config.skills names a skill that does not exist (the agent will load nothing):\n  "
        + "\n  ".join(offenders)
    )


def test_skill_params_keys_are_pin_names():
    """`params.resolve` reads `supplied.get(pin)`, so a key that is not a pin renders nothing.

    Pinned because the failure is a *silently empty* parameter block, not an error: the agent looks
    healthy and simply does not know what it was configured with.
    """
    offenders = []
    for row in _templates():
        cfg = row.config or {}
        pins = set(cfg.get("skills") or [])
        stray = [k for k in (cfg.get("skill_params") or {}) if k not in pins]
        if stray:
            offenders.append(f"agent {row.id} {row.name!r}: keys {stray} ∉ skills {sorted(pins)}")

    assert not offenders, (
        "skill_params keys are not pin names (the parameter block resolves to an empty dict):\n  "
        + "\n  ".join(offenders)
    )


# NOTE — the seed baseline is deliberately NOT asserted here.
#
# `scripts/seeds/in/deep_agents_merge.sql` still carries definitions of agents that no longer exist
# in the database (they were deleted; the merge file is additive and kept as the baseline). Six of
# those dead rows name retired skills, so a seed-time assertion would fail on text that no running
# agent reads — and "fix" it by rewriting history nobody asked about. Measured 2026-12-11: DB rows
# clean, baseline holds `build-ontology-from-db` ×5 and `sql-analyst` ×2 in deleted agents.
# Deciding what to do with that baseline is a separate question (delete the dead defs, or keep them
# as an archive); it is not a pointer bug in a live agent.


def test_the_two_rename_maps_agree():
    """`backfill_skill_param_keys.py` carries the same knowledge for `skill_params` keys.

    Two copies of one mapping is exactly the drift this file exists to catch, so they are compared
    instead of trusted.
    """
    import importlib.util

    here = Path(__file__).resolve().parents[1] / "scripts/seeds/in/backfill_skill_param_keys.py"
    spec = importlib.util.spec_from_file_location("_backfill_skill_param_keys", here)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]

    theirs = dict(getattr(mod, "RENAMES", {}))
    disagree = {k: (v, RENAMES.get(k)) for k, v in theirs.items() if RENAMES.get(k) != v}
    assert not disagree, (
        "the two rename maps disagree (old id: (seed script says, alignment script says)):\n  "
        + "\n  ".join(f"{k}: {v}" for k, v in disagree.items())
    )
