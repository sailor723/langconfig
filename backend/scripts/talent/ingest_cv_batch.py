#!/usr/bin/env python3
"""接料：把一批 PDF 简历接进流水线（OCR → LLM 抽取 → ABox + cv_facts）。

为什么要有这一步：`llm_extract_cv` 一次只吃一份、`promote_cv` 一次只落一人。
人给的是一个目录（一池），逐个手跑等于把出错机会乘以份数。

产物：
  work/talent/cv_draft/<id>.json   抽取结果（原有）
  ABox / cv_facts                  候选人落盘（原有）
  work/talent/pools/<JD>.yaml      这批人的清单（新增）—— 后续短名单只在这个池里挑

用法：
    python -m scripts.talent.ingest_cv_batch --jd RYRXVY5R --dir /root/intake/cvs
    python -m scripts.talent.ingest_cv_batch --jd RYRXVY5R --dir ... --dry
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import re
import subprocess
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
TALENT = ROOT / "work" / "talent"
POOLS = TALENT / "pools"
PY = str(ROOT / "backend" / ".venv" / "bin" / "python")


def safe(stem: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fa5-]+", "_", stem).strip("_")
    return s[:60] or "cv"


def run(args: list[str]) -> tuple[int, str]:
    p = subprocess.run([PY, "-m", *args], cwd=str(ROOT / "backend"),
                       capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jd", required=True, help="这份池子是对哪个 JD 准备的")
    ap.add_argument("--dir", required=True, help="简历目录（pdf/docx/txt）")
    ap.add_argument("--prefix", default="", help="候选人 id 前缀，默认 <JD>-")
    ap.add_argument("--limit", type=int, default=0, help="只接前 N 份（调试/控成本）")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    d = pathlib.Path(args.dir)
    if not d.is_dir():
        print(f"不是目录: {d}")
        return 2
    files = sorted(p for p in d.iterdir() if p.suffix.lower() in (".pdf", ".docx", ".doc", ".txt", ".md"))
    if args.limit:
        files = files[: args.limit]
    if not files:
        print(f"{d} 里没有 pdf/docx/txt")
        return 2

    prefix = args.prefix or f"{args.jd}-"
    print(f"JD {args.jd} · 池 {len(files)} 份 · 前缀 {prefix}")
    ids, failed = [], []
    for i, f in enumerate(files, 1):
        cid = prefix + safe(f.stem)
        print(f"\n[{i}/{len(files)}] {f.name} → {cid}")
        if args.dry:
            ids.append(cid)
            continue
        rc, out = run(["scripts.talent.llm_extract_cv", "--id", cid, "--source-file", str(f)])
        if rc != 0:
            print(f"  抽取失败: {out.strip().splitlines()[-1][:160] if out.strip() else rc}")
            failed.append((f.name, "extract"))
            continue
        sk = [l for l in out.splitlines() if "技能" in l]
        print("  " + (sk[-1].strip() if sk else "抽取完成"))
        rc2, out2 = run(["scripts.talent.promote_cv", "--id", cid, "--append"])
        if rc2 != 0:
            print(f"  落盘失败: {out2.strip().splitlines()[-1][:160] if out2.strip() else rc2}")
            failed.append((f.name, "promote"))
            continue
        print("  已落盘（ABox + cv_facts）")
        ids.append(cid)

    if args.dry:
        print("\n（--dry）未写入。id 预览:", ids[:5], "..." if len(ids) > 5 else "")
        return 0

    POOLS.mkdir(parents=True, exist_ok=True)
    pool_p = POOLS / f"{args.jd}.yaml"
    old = {}
    if pool_p.is_file():
        old = yaml.safe_load(pool_p.read_text(encoding="utf-8")) or {}
    merged = sorted({*(old.get("ids") or []), *ids})
    pool_p.write_text(yaml.safe_dump({
        "jd": args.jd,
        "source_dir": str(d),
        "updated_at": dt.date.today().isoformat(),
        "ids": merged,
        "failed": [{"file": n, "stage": s} for n, s in failed],
    }, allow_unicode=True, sort_keys=False), encoding="utf-8")

    print(f"\n完成：成功 {len(ids)} · 失败 {len(failed)} · 池内累计 {len(merged)}")
    print(f"池清单: {pool_p.relative_to(ROOT)}")
    if failed:
        print("失败清单已写进池文件，逐条看 failed 字段。")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
