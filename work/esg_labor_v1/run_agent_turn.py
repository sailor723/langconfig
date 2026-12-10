#!/usr/bin/env python3
"""Run one chat turn against a Carrier agent over SSE and dump the reply.

usage: run_agent_turn.py <session_id> <prompt_file> <out_json>
"""
from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8765"


def main() -> int:
    session_id, prompt_file, out = sys.argv[1], sys.argv[2], sys.argv[3]
    msg = open(prompt_file, encoding="utf-8").read()
    chunks: list[str] = []
    events = 0
    with httpx.Client(timeout=None) as c:
        with c.stream(
            "POST",
            f"{BASE}/api/chat/message/stream",
            json={
                "session_id": session_id,
                "message": msg,
                "project_id": 1,
                "scope": None,
            },
        ) as r:
            if r.status_code != 200:
                body = r.read().decode("utf-8", "replace")
                print(f"[FAIL] HTTP {r.status_code}: {body[:800]}", file=sys.stderr)
                return 2
            for line in r.iter_lines():
                if not line:
                    continue
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw in ("", "[DONE]"):
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                events += 1
                t = ev.get("type") or ev.get("event")
                if t in ("token", "content", "chunk", "message_delta"):
                    piece = ev.get("content") or ev.get("text") or ev.get("data") or ""
                    if isinstance(piece, str):
                        chunks.append(piece)
                elif t in ("error",):
                    print(f"[EVT error] {ev}", file=sys.stderr)
                elif t in ("tool_call", "tool_start"):
                    print(f"[tool] {ev.get('name') or ev.get('tool')}", file=sys.stderr)
    text = "".join(chunks)
    json.dump(
        {"session_id": session_id, "events": events, "content": text},
        open(out, "w", encoding="utf-8"),
        ensure_ascii=False,
        indent=2,
    )
    print(f"[OK] {out}  events={events}  chars={len(text)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
