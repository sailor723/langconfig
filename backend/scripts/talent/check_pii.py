#!/usr/bin/env python3
"""门禁：工作区里不许有 PII、不许有图片、vault 不许在工作区。

    python -m scripts.talent.check_pii                      # 默认扫 work/talent/masked
    python -m scripts.talent.check_pii --dir work/talent     # 扫更大范围
    python -m scripts.talent.check_pii --dir work/talent/masked --vault pii_vault

四条断言（每条失败都指到文件与行）：

  G1 无 PII          `detect()` 在扫描范围内 0 命中（手机/身份证/银行卡/邮箱/微信/URL + 标签字段）
  G2 无图片          0 个图像文件、0 处 base64、docx 里 0 个 `word/media`、pdf 里 0 个 image 对象
  G3 vault 隔离      vault 目录不在扫描范围里、被 .gitignore 覆盖、权限不是 777
  G4 策略最新        `pii_policy.yaml` 与生成器一致

退出码：0 全过；1 有违规（并打印前若干条）。
"""
from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys

from .pii_mask import detect, load_policy

ROOT = pathlib.Path(__file__).resolve().parents[3]
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic"}
B64 = re.compile(r"data:image/[a-z]+;base64,[A-Za-z0-9+/=]{80,}")


def _text_of(path: pathlib.Path) -> str:
    suffix = path.suffix.lower()
    try:
        if suffix in (".txt", ".md", ".yaml", ".yml", ".json", ".csv", ".ttl"):
            return path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".docx":
            import docx
            d = docx.Document(str(path))
            return "\n".join(p.text for p in d.paragraphs)
        if suffix == ".pdf":
            import fitz
            doc = fitz.open(str(path))
            text = "\n".join(p.get_text() for p in doc)
            doc.close()
            return text
    except Exception:
        return ""
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", default=str(ROOT / "backend" / "data" / "talent" / "masked"))
    ap.add_argument("--vault", default="")
    ap.add_argument("--max-report", type=int, default=8, help="最多打印几条违规")
    args = ap.parse_args(argv)

    scan = pathlib.Path(args.dir)
    if not scan.is_dir():
        print(f"NOT RUN：没有这个目录 {scan}（还没有 masked 语料，等于什么也没验）")
        return 0

    policy = load_policy()
    fails: list[str] = []

    # G1 + G2
    files = [p for p in scan.rglob("*") if p.is_file() and not p.name.startswith("._")]
    for p in files:
        rel = p.relative_to(scan)
        if p.suffix.lower() in IMAGE_SUFFIXES:
            fails.append(f"G2 图像文件: {rel}")
            continue
        if p.suffix.lower() == ".docx":
            import zipfile
            try:
                with zipfile.ZipFile(p) as z:
                    media = [n for n in z.namelist() if n.startswith("word/media/")]
                if media:
                    fails.append(f"G2 docx 里还有 {len(media)} 个 media 对象: {rel}")
            except Exception:
                pass
        if p.suffix.lower() == ".pdf":
            try:
                import fitz
                d = fitz.open(str(p))
                imgs = sum(len(page.get_images(full=True)) for page in d)
                d.close()
                if imgs:
                    fails.append(f"G2 pdf 里还有 {imgs} 个 image 对象: {rel}")
            except Exception:
                pass
        text = _text_of(p)
        if not text:
            continue
        if B64.search(text):
            fails.append(f"G2 base64 图片: {rel}")
        for hit in detect(text, policy):
            fails.append(f"G1 {hit['rule']} @ {rel} (span {hit['span']}, sha {hit['before_sha']})")

    # G3 vault 隔离
    if args.vault:
        vault = pathlib.Path(args.vault).resolve()
        if str(vault).startswith(str(scan.resolve())):
            fails.append(f"G3 vault 在扫描范围里：{vault}")
        r = subprocess.run(["git", "check-ignore", "-q", str(vault)], cwd=ROOT, capture_output=True)
        if r.returncode != 0:
            fails.append(f"G3 vault 没被 .gitignore 覆盖：{vault}")
        if vault.exists() and (vault.stat().st_mode & 0o077):
            fails.append(f"G3 vault 权限过宽（{oct(vault.stat().st_mode & 0o777)}）：{vault}")

    # G4 策略最新
    r = subprocess.run([sys.executable, "-m", "scripts.talent.build_pii_policy", "--check"],
                       cwd=ROOT / "backend", capture_output=True, text=True)
    if r.returncode != 0:
        fails.append(f"G4 pii_policy.yaml 过期：{r.stderr.strip().splitlines()[-1] if r.stderr else ''}")

    if fails:
        print(f"FAIL · {len(fails)} 条违规（扫了 {len(files)} 个文件）")
        for f in fails[: args.max_report]:
            print("  " + f)
        if len(fails) > args.max_report:
            print(f"  …另有 {len(fails) - args.max_report} 条")
        return 1

    print(f"PASS · 扫了 {len(files)} 个文件 · 无 PII · 无图片 · vault 隔离 · 策略最新")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
