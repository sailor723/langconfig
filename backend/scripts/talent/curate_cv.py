#!/usr/bin/env python3
"""Curator 的确定性层：把一批原始简历清洗成"判定能用、认不出人"的 masked 版本。

    python -m scripts.talent.curate_cv --raw work/talent/cv_text --out backend/data/talent/masked

为什么默认落在 `backend/data/talent/masked` 而不是 `work/talent/masked`：agent 的文件工具只在**允许根**
（`backend/outputs/users/<id>`、`backend/data`、仓库 `data/` …）里工作，`work/` 不在其中；
而且相对路径 `data/talent/masked` 只解析到 `backend/data/…`（根列表里它在前）。
清洗结果必须让 Curator 读得到，原始语料则相反必须读不到 —— `work/talent/cv_text/` 正好在根之外。

做三件事，顺序不能换：

1. **先剥图片**（docx 的 `word/media` + `a:blip`；pdf 的 image xobject）——照片是最强的再识别手段，
   而且它必须在任何 OCR / 抽取之前消失。只保留 `has_photo` 这个事实。
2. **再掩文本**：标签字段（姓名/电话/邮箱/出生/籍贯/婚姻/院校/公司/薪资/地点）按 `pii_policy.yaml`
   分类处理；实体级（手机/固话/邮箱/身份证/银行卡/微信/URL）全文扫描。
3. **最后写报告**：每条变换只记 `rule / class / before_sha256 / after`，**原文不落日志**。

Vault（代号↔原文）永远写在 `--vault` 指定的目录（默认仓库根 `pii_vault/`，gitignored），
**绝不**写进 `--out`。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys

from .pii_mask import (Vault, load_policy, mask_text, strip_images_docx, strip_images_pdf)

ROOT = pathlib.Path(__file__).resolve().parents[3]
DEFAULT_VAULT = pathlib.Path(os.environ.get("LANGCONFIG_PII_VAULT") or ROOT / "pii_vault")
#: 清洗结果的默认落点（agent 可读的根内）；原始语料仍在 work/talent/（根外）
DEFAULT_OUT = ROOT / "backend" / "data" / "talent" / "masked"
TEXT_SUFFIXES = {".txt", ".md"}
#: 文件名里的个人信息比正文更隐蔽：`【专案工程师_东莞 10-15K】徐__ 7年.txt` 的「徐」、
#: `游__37岁专案.txt` 的「游」都是姓氏。**不猜哪一段是岗位名** —— 输出名只留候选人代号，
#: 原名 ↔ 代号 的对应只写在 vault 里（那里才是可逆映射该待的地方）。
def safe_relname(rel: pathlib.Path, vault: Vault) -> pathlib.Path:
    """输出名 = `<CAND-code><ext>`；原名与代号的对应写入 vault。"""
    code = vault.code_for("CAND", str(rel))
    return rel.parent / f"{code}{rel.suffix.lower()}"


def _read_docx_text(path: pathlib.Path) -> str:
    try:
        import docx
    except Exception:
        return ""
    try:
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append("\t".join(c.text for c in row.cells))
        return "\n".join(parts)
    except Exception:
        return ""


def _read_pdf_text(path: pathlib.Path) -> str:
    try:
        import fitz
    except Exception:
        return ""
    try:
        doc = fitz.open(str(path))
        text = "\n".join(page.get_text() for page in doc)
        doc.close()
        return text
    except Exception:
        return ""


def curate_file(src: pathlib.Path, dst: pathlib.Path, policy: dict, vault: Vault, *, dry: bool,
                self_code: str = "") -> dict:
    suffix = src.suffix.lower()
    has_photo = False
    if suffix == ".docx":
        if not dry:
            has_photo = strip_images_docx(src)
        text = _read_docx_text(src)
    elif suffix == ".pdf":
        if not dry:
            has_photo = strip_images_pdf(src)
        text = _read_pdf_text(src)
    elif suffix in TEXT_SUFFIXES:
        text = src.read_text(encoding="utf-8", errors="replace")
    else:
        return {"source": src.name, "skipped": f"unsupported suffix {suffix}"}

    masked, report = mask_text(text, policy, vault, source=src.name, self_code=self_code)
    report.has_photo = has_photo
    if not dry:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if suffix in TEXT_SUFFIXES:
            dst.write_text(masked, encoding="utf-8")
        else:
            # 二进制：图片已从源文件剥离，这里把**清洗后的副本**落盘（文本层由 extract 负责）
            dst.write_bytes(src.read_bytes())
    out = report.as_dict()
    out["bytes"] = len(masked)
    return out


def curate_batch(raw_dir, out_dir, vault_dir, *, limit: int = 0, dry_run: bool = False,
                 report_path=None, clean: bool = False) -> dict:
    """清洗一批语料，返回报告 dict。**CLI 与 agent 工具共用这一份实现。**

    拒绝的三种输入（不是参数校验，是安全边界）：
      · out 与 raw 同一目录（清洗结果必须单独落盘，否则等于原地改原件）
      · vault 在 out 之内或反之（映射表不能和产物住一起）
      · vault 落在 raw 之内（原文与代号同处一地，掩了也白掩）
    """
    raw = pathlib.Path(raw_dir)
    out = pathlib.Path(out_dir)
    vault_path = pathlib.Path(vault_dir)
    if not raw.is_dir():
        raise ValueError(f"没有这个目录：{raw}")
    if out.resolve() == raw.resolve():
        raise ValueError("out 不能等于 raw（清洗结果要单独落盘）")
    if out.resolve().is_relative_to(vault_path.resolve()) or vault_path.resolve().is_relative_to(out.resolve()):
        raise ValueError("vault 不能放在输出目录里（也不许反过来）")
    if vault_path.resolve().is_relative_to(raw.resolve()):
        raise ValueError("vault 不能放在原始语料目录里")

    policy = load_policy()
    vault = Vault(vault_path)
    if clean and not dry_run and out.is_dir():
        # 重跑不 clean 会留下上一轮的产物（改过命名规则后更明显：旧名与新名同时存在，
        # 门禁把旧文件也算进去）。clean 只删**本次会重建的东西**，且只删 out_dir 里的文件。
        import shutil
        for child in out.iterdir():
            if child.name == "curation_report.json":
                continue
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    files = sorted(p for p in raw.rglob("*") if p.is_file() and not p.name.startswith("._"))
    if limit:
        files = files[:limit]

    results, totals = [], {"redact": 0, "pseudonymise": 0, "generalise": 0, "unknown": 0, "photos": 0}
    for src in files:
        rel = src.relative_to(raw)
        dst_rel = safe_relname(rel, vault)
        rec = curate_file(src, out / dst_rel, policy, vault, dry=dry_run,
                          self_code=dst_rel.stem.split("__")[0])
        # 报告里**不能留原始文件名**：文件名本身就带姓（`【专案工程师…】徐__ 7年.txt`）。
        # 之前只加了 source_sha 却漏删 source，门禁如实打出 FAIL —— Curator agent 自己先发现的。
        rec.pop("source", None)
        rec["source_sha"] = __import__("hashlib").sha256(str(rel).encode()).hexdigest()[:16]
        rec["out"] = str(dst_rel)
        results.append(rec)
        for k in ("redact", "pseudonymise", "generalise"):
            totals[k] += (rec.get("counts") or {}).get(k, 0)
        totals["unknown"] += len(rec.get("unknown") or [])
        totals["photos"] += 1 if rec.get("has_photo") else 0

    # 策略必须和语料一起可读：agent 的文件工具只在允许根里工作，work/talent/ 在根外。
    if not dry_run:
        out.mkdir(parents=True, exist_ok=True)
        (out.parent / "pii_policy.yaml").write_text(
            (ROOT / "work" / "talent" / "pii_policy.yaml").read_text(encoding="utf-8"), encoding="utf-8")

    def _rel(p: pathlib.Path) -> str:
        """报告里只写仓库内相对路径：绝对路径既是环境泄漏，又会被"导出水印"规则误判成长 token。"""
        try:
            return str(p.resolve().relative_to(ROOT))
        except ValueError:
            return f"…/{p.name}"

    report = {"mode": "dry-run" if dry_run else "write",
              "raw": _rel(raw), "out": _rel(out), "vault": _rel(vault_path),
              "files": len(files), "totals": totals, "per_file": results}
    if not dry_run:
        target = pathlib.Path(report_path) if report_path else out / "curation_report.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["report_path"] = str(target)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", required=True, help="原始简历目录（PDF/DOCX/TXT）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录（默认 backend/data/talent/masked）")
    ap.add_argument("--vault", default=str(DEFAULT_VAULT), help="vault 目录（必须在工作区之外）")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个文件（试跑用）")
    ap.add_argument("--dry-run", action="store_true", help="只报数，不写任何文件")
    ap.add_argument("--clean", action="store_true", help="先清空输出目录里上一轮的产物（改名/改规则后必跑）")
    ap.add_argument("--report", default="", help="报告写到哪（默认 <out>/curation_report.json）")
    args = ap.parse_args(argv)
    try:
        report = curate_batch(args.raw, args.out, args.vault, limit=args.limit,
                              dry_run=args.dry_run, report_path=args.report or None,
                              clean=args.clean)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.dry_run:
        print(json.dumps(report, ensure_ascii=False, indent=2)[:1200])
        return 0
    totals = report["totals"]
    print(f"{report['files']} 份 → {report['out']} · 删除 {totals['redact']} · 代名化 {totals['pseudonymise']} · "
          f"泛化 {totals['generalise']} · 未知 {totals['unknown']} · 含照片 {totals['photos']}")
    print(f"报告：{report['report_path']} · vault：{report['vault']}（不在 git 里）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
