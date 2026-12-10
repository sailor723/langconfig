"""事实格（fact）不许接受"没有引用"的 LLM 判定 —— 这是本地小模型最容易踩的那一脚。

实测（2026-11-26，本地 qwen2.5:3b）：C-01「某领域年限不低于 3 年」本体判「未知」，
3B 模型把**总年限 13 年**当领域年限判了「满足」，理由只有 `13 >= 3`，quote=null。
一条事实就这样进了判定。规则改成：**无引用的事实格判定不算判定，进复议**。

能力格（capability）不受此限：它本来就要读散文，判据是引文而不是数值。
"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


#: 用真实存在的一条 fact 要求与一条 capability 要求（策略按 id 查类别，夹具不能自造 id）
def _reqs():
    import yaml
    lib = yaml.safe_load((BACKEND.parent / "work/talent/requirement_library.yaml").read_text(encoding="utf-8"))
    reqs = lib["requirements"]
    fact = next(r["id"] for r in reqs if r.get("data_class") == "fact")
    cap = next(r["id"] for r in reqs if r.get("data_class") == "capability")
    return fact, cap


def _fixture(tmp_path, *, data_class: str, quote, req: str):
    """造一个最小组合 C 现场：一条引用、本体未知、LLM 给了满足。"""
    import yaml

    jd = "夹具"
    REQ = req
    arch = tmp_path / "llm_verdicts" / jd
    arch.mkdir(parents=True)
    (arch / "x.yaml").write_text(yaml.safe_dump({
        "jd": jd, "candidate": "cand_x", "schema": "talent.llm_verdicts/v1",
        "model": "qwen2.5:3b", "temperature": 0,
        "cells": {"C-01": {"state": "满足", "why": "13 >= 3", "quote": quote}},
    }, allow_unicode=True), encoding="utf-8")
    link = {"citations": [{"id": "C-01", "requirement": REQ}]}
    lib = {REQ: {"name": "某领域年限不低于", "data_class": data_class}}
    onto = {REQ: {"state": "未知", "why": "没有数据项", "citation": "C-01"}}
    return jd, link, lib, onto


def test_fact_cell_without_quote_goes_to_deliberation(tmp_path, monkeypatch):
    import scripts.talent.pick_final as pf

    fact, _cap = _reqs()
    jd, link, lib, onto = _fixture(tmp_path, data_class="fact", quote=None, req=fact)
    monkeypatch.setattr(pf, "ARCHIVE", tmp_path / "llm_verdicts")
    final, conflicts = pf.apply_combo_c("cand_x", jd, onto, link)
    req = link["citations"][0]["requirement"]
    assert final[req]["state"] == "复议", final
    assert conflicts and conflicts[0]["llm_quote"] is None


def test_fact_cell_with_quote_is_accepted(tmp_path, monkeypatch):
    import scripts.talent.pick_final as pf

    fact, _cap = _reqs()
    jd, link, lib, onto = _fixture(tmp_path, data_class="fact",
                                   quote="2020.03—2026.06 在东莞做线束设计", req=fact)
    monkeypatch.setattr(pf, "ARCHIVE", tmp_path / "llm_verdicts")
    final, conflicts = pf.apply_combo_c("cand_x", jd, onto, link)
    req = link["citations"][0]["requirement"]
    assert final[req]["state"] == "满足"
    assert final[req]["来源"] == "LLM 补缺口"
    assert not conflicts


def test_capability_cell_does_not_need_a_quote(tmp_path, monkeypatch):
    """能力格子本来就读散文；这里要的是"别把它一并锁死"。"""
    import scripts.talent.pick_final as pf

    _fact, cap = _reqs()
    jd, link, lib, onto = _fixture(tmp_path, data_class="capability", quote=None, req=cap)
    monkeypatch.setattr(pf, "ARCHIVE", tmp_path / "llm_verdicts")
    final, conflicts = pf.apply_combo_c("cand_x", jd, onto, link)
    req = link["citations"][0]["requirement"]
    assert final[req]["state"] == "满足"
    assert not conflicts
