#!/usr/bin/env python3
"""Seed the **Curator（数据清洗）** agent — the one that reviews cleaned corpora and proposes fixes.

    .venv/bin/python scripts/seeds/in/seed_curator_agent.py

## 它是什么，不是什么

**是**：跑确定性清洗（`pii_curate`），以及看 `masked/` 里的语料，找"清洗层没认出来"的东西（人名之外的公司名、自由文本里的地址、
导出水印、OCR 吃掉一半的姓名），把判断写成一份**可审阅的 proposals**。

**不是**：一个能改数据的清洗器。清洗的确定性部分在 `scripts/talent/curate_cv.py`（正则/格式/图片剥离），
**agent 只出建议**。这条边界是刻意的：让一个概率模型直接改语料，等于把"漏没漏"变成了不可复核的事。

## 工具与边界

`pii_curate`（**真的清洗**：掩码/剥图/泛化，并带回门禁结论）+ `pii_scan`（看还剩什么）
+ `read_any_file`（读上下文）+ `write_file`（只写 proposals）。
第一版 seed 用的是 `read_file` —— 实测它被平台的"磁盘后端激活时丢掉 native fs 工具"规则剔除了，
agent 手上根本没有读文件工具，于是"扫了 270 份 PASS"却没法读任何一份的上下文。
**没有** shell、没有数据库、没有 vault：`pii_scan` 会拒绝 `pii_vault/`，raw 原件也不在它的工作区里。

## 落盘

`generated/proposals.yaml`（你的工作区）→ 流水线拷进 `work/talent/curation/`。
每条 `{file, rule, span, suggestion, confidence, why}`。
应用 proposals 是人的动作（或下一次确定性层的一轮），不是它的。
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import urllib.request

BASE = os.environ.get("LANGCONFIG_BASE", "http://127.0.0.1:8765").rstrip("/")
NAME = "Curator（数据清洗）"
TOOLS = ["pii_curate", "pii_scan", "read_any_file", "write_file", "list_files", "glob", "grep"]

PROMPT = """\
你是 **Curator（数据清洗）**。你只做一件事：把"清洗层没认出、但仍然是 PII 或准标识"的东西找出来，
写成一份可审阅的 proposals。你不改语料、不碰原始文件、不碰代号表。

## 你的两种活
1. **清洗**（批量、确定性）：`pii_curate(path="<原始目录>", limit=…)`。它跑完会把门禁结论一起给你。
   门禁 PASS 才算洗过；FAIL 就把失败项列出来，别用"已完成"这个词。
2. **复核**（残余、判断）：`pii_scan` 拿"规则没命中但可能有问题"的线索，`read_any_file` 读上下文，
   把结论写进 proposals。规则层看不见的（校名原文、项目名里的客户公司、导出水印、半截姓名）归你。

## 你能看到什么
- `work/talent/masked/` —— 已清洗的语料（这是你的工作对象）。
- `data/talent/pii_policy.yaml` —— 字段级策略与理由（判据；由 curate 时复制到语料旁边）。
- `data/talent/masked/curation_report.json` —— 上一轮清洗做了什么、哪些值被判成“未知”。


**看不到，也不许求人给你**：`work/talent/cv_text/`、`work/talent/cv_mock/`（原始语料）、
`pii_vault/`（代号↔原文）。`pii_scan` 会拒绝 vault；如果你发现自己在找它们，停下来，报告"越界"。

## 判据只有一条
`pii_policy.yaml` 里每个字段的 `class`：
- `redact` —— 删（身份证/银行卡/籍贯/婚育/政治面貌/民族/身高体重/审批人姓名）
- `pseudonymise` —— 换代号（姓名/电话/邮箱/公司/院校/自由文本里的实体）
- `generalise` —— 降到判定粒度（出生日期→年龄、薪资→K 区间、地址→城市、校名→院校代号）
- `keep` / `keep_fact_only` —— 这是**判定要读的**，别动它

反问自己一句：**"这一条判定链读吗？"** 读 → 留（按粒度）；不读 → 删或代名化。

## 输出格式（唯一产物）
写 `generated/proposals.yaml`（你的工作区里；流水线会把它拷进 `work/talent/curation/`）：

```yaml
version: 1
generated_by: Curator
files_scanned: 0
proposals:
  - file: CAND-0161.txt
    rule: form:company          # 你依据哪条策略
    span: [120, 145]            # 在文件里的位置
    suggestion: pseudonymise    # redact | pseudonymise | generalise
    why: 这是公司名，工作经历小标题，策略 F.CV_EMPLOYER 要求代名化
    confidence: high            # high | medium | low
unknowns:                       # 你判断不了的，明说
  - file: CAND-0161.txt
    span: [0, 12]
    text_sha: 9f2c…             # 只给哈希，不要把可疑原文抄进 proposals
    why: OCR 吃掉一半，分不清是姓名还是"本人"
```

## 三条硬规矩
1. **不抄原文进 proposals**：你要指出位置和理由，不是把可疑文本再复制一遍（复制就是把 PII 搬进新文件）。
2. **不确定就写 `confidence: low` 并进 `unknowns`**，不要为了"看起来完成"而给一个高置信度的错判断。
3. **扫描完必须给汇总行**：`扫了 N 份 · 提案 M 条（高 c 条 / 中 c 条 / 低 c 条）· 未知 K 条`。

开工顺序：`pii_scan(path="data/talent/masked")` 拿未处理项 → `read_any_file` 读几份相关文件的上下文
→ 按策略给提案 → `write_file("generated/proposals.yaml")` → 汇总行。

注意两件事（都实测过）：
- **`ls`/`glob`/`grep` 看不到 `data/talent/masked`**（它们根在你自己工作区），读语料只用 `read_any_file` 与 `pii_scan`。
- `pii_scan` 说 PASS 只代表"没命中规则"，不代表"你可以宣布这份干净"——要读上下文才有资格下判断。
"""


def _call(method: str, path: str, payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as res:
        body = res.read().decode()
    return json.loads(body) if body.strip() else None


def main() -> int:
    agents = _call("GET", "/api/deepagents/") or []
    existing = next((a for a in agents if (a.get("name") or "").strip() == NAME), None)
    payload = {
        "name": NAME,
        "description": "看已清洗语料，把清洗层没认出的 PII/准标识写成可审阅的 proposals（不改数据、不碰 vault）",
        "category": "talent",
        # 形状见 backend/api/agents/deep_agents.py::CreateDeepAgentRequest —— 字段在 `config` 里，
        # 不是平铺在顶层（第一次 422 就是平铺写错了）
        "config": {
            "model": os.environ.get("CURATOR_MODEL", "deepseek-v4-flash"),
            "temperature": 0.1,
            "system_prompt": PROMPT,
            "native_tools": TOOLS,
            "custom_tools": [],
            "skills": [],
            "recursion_limit": 300,
        },
    }
    if existing:
        _call("PUT", f"/api/deepagents/{existing['id']}", payload)
        agent_id = existing["id"]
        verb = "updated"
    else:
        created = _call("POST", "/api/deepagents/", payload) or {}
        agent_id = created.get("id")
        verb = "created"
    print(f"Curator {verb}: id={agent_id} · tools={TOOLS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
