#!/usr/bin/env python3
"""把 `config.skill_params` 的键改名，使它们等于 `config.skills` 里的 pin 名。

为什么要写脚本而不是改一条 SQL：**这是九个 agent 的同一个错**，而且错法很安静。

`core/skills/params.resolve` 的取法是 `supplied.get(pin)` —— 键必须等于 pin 名。技能从英文名
改成 `db-ontology-*` 之后，这些 agent 的 `skill_params` 还留着旧键，于是：

    resolved = {"db-ontology-build": {}}      # 空字典，不报错

参数块因此从来没有渲染进系统提示，而 `skills` 声明里那两个参数是 `scope: conversation`，不会
追问——所以 agent 看起来正常，只是**不知道自己该建哪个 key、连哪个库**，每次都要用户重说一遍。

映射是确定的一对一（旧英文名 → 新增的 db- 前缀名），脚本对每个 agent 只重命名键，不动值；
幂等：键已经正确就没有变化。

    python backend/scripts/seeds/in/fix_skill_param_keys.py --dry-run
    python backend/scripts/seeds/in/fix_skill_param_keys.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys

import psycopg2

# 旧英文名 → 现在的 pin 名。只映射这两边都真实存在的技能。
RENAMES = {
    "build-ontology-from-db": "db-ontology-build",
    "edit-ontology-metrics": "db-ontology-metrics",
    "answer-ontology-question": "db-ontology-ask",
    "build-ontology-dashboard": "db-ontology-dashboard",
}


def db():
    """The platform database, resolved the way every other gate resolves a DSN.

    Not `from config import settings`: this script is run from `backend/`, but the same trap that
    killed the first version is worth avoiding — an import that only works from one cwd. `dsn.py`
    reads the repo's single `.env` and applies the documented `${VAR:-default}` rules.
    """
    import pathlib as _pl
    # this file is backend/scripts/seeds/in/x.py → backend/ is parents[3]
    _compiler = _pl.Path(__file__).resolve().parents[3] / "features/ontology/compiler"
    sys.path.insert(0, str(_compiler))
    import dsn as _dsn                                              # noqa: PLC0415
    return psycopg2.connect(**_dsn.resolved({"dsn": {
        "host": "${POSTGRES_HOST:-127.0.0.1}", "port": "${POSTGRES_PORT:-5432}",
        "user": "${POSTGRES_USER}", "password": "${POSTGRES_PASSWORD}",
        "dbname": "${POSTGRES_DB:-langconfig}"}}))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    conn = db()
    cur = conn.cursor()
    cur.execute("select id, name, config from deep_agent_templates "
                "where jsonb_typeof((config->'skill_params')::jsonb) = 'object'")
    changed = 0
    for aid, name, config in cur.fetchall():
        cfg = json.loads(config) if isinstance(config, str) else dict(config or {})
        params = cfg.get("skill_params") or {}
        pins = list(cfg.get("skills") or [])
        bad = {k: v for k, v in params.items() if k not in pins and k in RENAMES}
        if not bad:
            continue
        new_params = {k: v for k, v in params.items() if k not in bad}
        for old_key, value in bad.items():
            new_key = RENAMES[old_key]
            if new_key in new_params:
                print(f"  SKIP {aid} {name}: {new_key} already present")
                continue
            new_params[new_key] = value
            print(f"  {'would rename' if not args.apply else 'renamed'}: "
                  f"{aid} {name}: {old_key} → {new_key}")
            changed += 1
        if args.apply and new_params != params:
            cur.execute("update deep_agent_templates set config = %s, updated_at = now() "
                        "where id = %s", (json.dumps({**cfg, "skill_params": new_params},
                                                     ensure_ascii=False), aid))
    if args.apply:
        conn.commit()
    conn.close()
    print(f"\n{'would change' if not args.apply else 'changed'} {changed} key(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
