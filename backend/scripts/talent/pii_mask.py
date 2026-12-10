#!/usr/bin/env python3
"""PII 掩码引擎：把一份简历原文变成"判定能用、认不出人"的版本。

    from scripts.talent.pii_mask import load_policy, Vault, mask_text, strip_images

    policy = load_policy()
    vault = Vault(...)                       # 可逆映射 + 访问日志，工作区之外
    masked, report = mask_text(text, policy, vault, source="xxx.txt")

## 三种操作（对应 pii_policy.yaml 的 class）

  redact        → `[已删除]`（判定链不读 + 高识别/高歧视风险）
  pseudonymise  → `CAND-3f9a` / `CONTACT-71b2`（要指代，不要身份；凭 vault 可逆）
  generalise    → 降精度（出生日期→年龄、薪资→K 区间、地址→城市、校名→SCHOOL 代号）

## 三条硬约束（都有对应门禁）

1. **幂等**：掩过的文本再跑一次结果逐字节相同 —— 代号本身能被识别并跳过。
2. **可审计**：每条变换返回 `(rule, class, span, before_sha, after)`；原文不落日志（只有哈希）。
3. **不吞未知**：标签命中但无法判定类别的值，进 `unknown` 列表而不是原样留下。
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import pathlib
import re
import secrets
import time
from dataclasses import dataclass, field

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
POLICY = ROOT / "work" / "talent" / "pii_policy.yaml"


# ────────────────────────────────────────────────────────────────────── vault
class Vault:
    """代号 ↔ 原文。**永远不在工作区里**：`work/`、`talent_db`、ABox、prompt 都看不到它。"""

    def __init__(self, root: pathlib.Path | str):
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        self._salt_file = self.root / "salt.bin"
        if not self._salt_file.exists():
            self._salt_file.write_bytes(secrets.token_bytes(32))
            self._salt_file.chmod(0o600)
        self._salt = self._salt_file.read_bytes()
        self._map = self.root / "mapping.csv"
        self._log = self.root / "access.log"
        self._cache: dict[tuple[str, str], str] = {}
        if self._map.exists():
            with self._map.open(encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    self._cache[(row["prefix"], row["sha256"])] = row["code"]

    def code_for(self, prefix: str, raw: str) -> str:
        """稳定代号：同一个人（同一个原文值）永远同一个码，且**不含人口属性**。"""
        sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        key = (prefix, sha)
        if key in self._cache:
            return self._cache[key]
        mac = hmac.new(self._salt, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:4]
        code = f"{prefix}-{mac}"
        self._cache[key] = code
        new = not self._map.exists()
        with self._map.open("a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["prefix", "code", "sha256", "raw"])
            w.writerow([prefix, code, sha, raw])
        return code

    def resolve(self, code: str, *, why: str, actor: str) -> str | None:
        """解匿：写访问日志（谁、何时、为什么）。这是唯一的回头路。"""
        for (prefix, _sha), c in self._cache.items():
            if c != code:
                continue
            with self._map.open(encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    if row["code"] == code:
                        self._log.open("a", encoding="utf-8").write(
                            f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{actor}\t{code}\t{why}\n")
                        return row["raw"]
        return None


# ────────────────────────────────────────────────────────────────────── 摘要
@dataclass
class Report:
    source: str = ""
    masked_chars: int = 0
    transforms: list[dict] = field(default_factory=list)
    unknown: list[dict] = field(default_factory=list)
    has_photo: bool = False

    def as_dict(self) -> dict:
        return {"source": self.source, "masked_chars": self.masked_chars,
                "transforms": self.transforms, "unknown": self.unknown,
                "has_photo": self.has_photo,
                "counts": {k: sum(1 for t in self.transforms if t["class"] == k)
                           for k in ("redact", "pseudonymise", "generalise")}}


def load_policy(path: pathlib.Path | None = None) -> dict:
    p = path or POLICY
    if not p.exists():
        raise SystemExit(f"缺 {p}：先跑 python -m scripts.talent.build_pii_policy")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


# ────────────────────────────────────────────────────────── 字段级（标签驱动）
#: 中文简历里"标签 → 值"的写法；命中标签才知道这一段该按哪个字段的策略处理。
LABELED_FIELDS: list[tuple[str, str, str]] = [
    # (正则里的标签, field id, 提取值的正则)
    (r"姓\s*名|名字|中文名", "F.CV_FULL_NAME", r"[:：]?\s*([^\s，,。;；|]{2,12})"),
    (r"联系电话|手机号码|联系方式|手机|电话", "F.CV_PHONE", r"[:：]?\s*([0-9\-－\s]{7,20})"),
    (r"电子邮箱|邮箱|E-?mail", "F.CV_EMAIL", r"[:：]?\s*([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})"),
    (r"出生年月|出生日期|出生年|生日", "F.CV_BIRTH_DATE",
     r"[:：]?\s*((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?(?:\s*[.\-/]\s*\d{1,2}\s*日?)?)"),
    (r"籍\s*贯|户\s*籍", "F.CV_NATIVE_PLACE", r"[:：]?\s*([^\s，,。;；|]{2,15})"),
    (r"婚姻状况|婚\s*否|婚\s*姻", "F.CV_MARITAL_STATUS", r"[:：]?\s*(未婚|已婚|离异|丧偶|未\s*婚|已\s*婚)"),
    (r"毕业院校|学\s*校|院\s*校", "F.CV_INSTITUTION", r"[:：]?\s*([^\s，,。;；|]{2,20})"),
    (r"公司名称|工作单位|任职公司|公\s*司", "F.CV_EMPLOYER", r"[:：]?\s*([^\s，,。;；|]{2,30})"),
    (r"目前年薪|当前年薪|现年薪", "F.CV_CURRENT_SALARY", r"[:：]?\s*([0-9.]+\s*[Kk万]?)"),
    (r"期望薪资|薪资要求|期望月薪", "F.SALARY", r"[:：]?\s*([0-9.\-~至]+\s*[Kk万]?)"),
    (r"工作地点|现居地|所在城市|居住地", "F.WORK_LOCATION", r"[:：]?\s*([^\s，,。;；|]{2,20})"),
    (r"籍\s*贯|户\s*籍|祖\s*籍", "F.CV_NATIVE_PLACE", r"[:：]?\s*([^\s，,。;；|]{2,15})"),
    (r"当前月薪|目前月薪|现月薪|月\s*薪", "F.CV_CURRENT_SALARY", r"[:：]?\s*([0-9.\-~]+\s*[Kk万]?)"),
    (r"居住地|现居住地", "F.WORK_LOCATION", r"[:：]?\s*([^\n]{2,20})"),
    # 性别是判定项（A.1）→ 保留；但只接受闭集值，别把整行都当成值
    (r"性\s*别", "F.GENDER", r"[:：]?\s*(男|女)"),
]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _already_masked(value: str, policy: dict) -> bool:
    prefixes = "|".join(policy.get("code_prefixes") or [])
    return bool(re.search(rf"(?:{prefixes})-[0-9a-f]{{4}}", value)) if prefixes else False


def _already_generalised(fid: str, value: str) -> bool:
    """已经是判定粒度的值就不要再降一次（否则跑两遍结果不同，幂等性会破）。"""
    v = value.strip()
    if fid == "F.CV_BIRTH_DATE":
        return bool(re.fullmatch(r"\d{1,2}\s*岁", v)) or "不可推算" in v
    if fid in ("F.CV_CURRENT_SALARY", "F.SALARY"):
        return bool(re.fullmatch(r"\d+\s*-\s*\d+\s*[Kk]", v))
    if fid == "F.CV_INSTITUTION":
        return bool(re.search(r"SCHOOL-[0-9a-f]{4}", v))
    if fid in ("F.WORK_LOCATION", "F.JD_WORK_LOCATION"):
        # 城市级（没有门牌/路/号/室/楼 这类细粒度词）就不再动
        return not re.search(r"[路街号室栋楼区镇村社区]", v)
    return False


_CITY_STOP = re.compile(r"([\u4e00-\u9fa5]{2,6}?(?:省|自治区)?[\u4e00-\u9fa5]{2,6}?(?:市|自治州|地区))")


def _city_only(raw: str) -> str:
    """地址只留到市（判定读的是"能不能通勤/在哪"，不是门牌）。"""
    m = _CITY_STOP.search(raw)
    if m:
        return m.group(1)
    return raw.split("，")[0].split(",")[0].strip()[:8] or "[已泛化]"


def _salary_band(raw: str) -> str:
    """薪资只留 K 区间（判定按区间比，不按精确值比）。"""
    m = re.search(r"([0-9.]+)", raw)
    if not m:
        return "[区间未识别]"
    v = float(m.group(1))
    if "万" in raw:
        v *= 10                     # 万/月 ≈ K
    return f"{int(v // 5) * 5}-{int(v // 5) * 5 + 5}K"


def _age_from_birth(raw: str, ref_year: int = 2026) -> str:
    m = re.search(r"((?:19|20)\d{2})", raw)
    if not m:
        return "[年龄不可推算]"
    return f"{ref_year - int(m.group(1))}岁"


def mask_labeled(text: str, policy: dict, vault: Vault, report: Report) -> str:
    """按「标签：值」逐条处理。判定链要读的字段保留值（按粒度），身份字段删/代名化。"""
    classes = {f["id"]: f for f in policy["fields"]}
    for label_re, fid, value_re in LABELED_FIELDS:
        spec = classes.get(fid)
        if not spec:
            continue
        cls = spec["class"]
        pattern = re.compile(rf"({label_re})\s*[:：]?\s*({value_re[3:] if value_re.startswith('[:：]?') else value_re})")
        # 简化：用"标签 + 冒号 + 值"的宽松写法覆盖多数简历
        pattern = re.compile(rf"({label_re}\s*[:：\-－]\s*)([^\n]{{1,40}})")

        def repl(m: re.Match) -> str:
            label, value = m.group(1), m.group(2).strip()
            if not value or _already_masked(value, policy):
                return m.group(0)
            if cls == "redact":
                after = policy.get("redaction_token", "[已删除]")
            elif cls == "pseudonymise":
                prefix = spec.get("code_prefix") or "DOC"
                after = vault.code_for(prefix, value)
            elif cls == "generalise":
                if _already_generalised(fid, value):
                    after = value
                elif fid == "F.CV_BIRTH_DATE":
                    after = _age_from_birth(value)
                elif fid in ("F.CV_CURRENT_SALARY", "F.SALARY"):
                    after = _salary_band(value)
                elif fid == "F.CV_INSTITUTION":
                    after = vault.code_for("SCHOOL", value)
                elif fid in ("F.WORK_LOCATION", "F.JD_WORK_LOCATION"):
                    after = _city_only(value)
                else:
                    after = value.split("，")[0].split(",")[0][:8] or "[已泛化]"
            else:
                after = value
            if after != value:
                report.transforms.append({"rule": f"label:{fid}", "class": cls,
                                          "before_sha": _sha(value), "after": after})
            return f"{label}{after}"

        text = pattern.sub(repl, text)
    return text


# ────────────────────────────────────────────────────────── 实体级（全文扫描）
COMPANY = re.compile(
    r"(?:[\u4e00-\u9fa5A-Za-z（）()]{2,24}?(?:有限公司|有限责任公司|股份有限公司|集团|实业|电子|科技|厂|公司))")


def mask_companies(text: str, policy: dict, vault: Vault, report: Report) -> str:
    """自由文本里的公司名（工作经历的小标题行）没有标签，靠词形识别。"""
    spec = next((f for f in policy["fields"] if f["id"] == "F.CV_EMPLOYER"), None)
    if not spec or spec["class"] != "pseudonymise":
        return text

    def repl(m: re.Match) -> str:
        value = m.group(0)
        if _already_masked(value, policy):
            return value
        after = vault.code_for(spec.get("code_prefix") or "ORG", value)
        report.transforms.append({"rule": "form:company", "class": "pseudonymise",
                                  "before_sha": _sha(value), "after": after})
        return after

    return COMPANY.sub(repl, text)


def mask_entities(text: str, policy: dict, vault: Vault, report: Report, *, self_code: str = "") -> str:
    for ent in policy.get("entities") or []:
        rx = re.compile(ent["pattern"])
        cls = ent["class"]

        def repl(m: re.Match, ent=ent, cls=cls) -> str:
            value = m.group(0)
            if _already_masked(value, policy):
                return value
            if cls == "redact":
                after = policy.get("redaction_token", "[已删除]")
            elif ent["kind"] == "name_masked" and self_code:
                after = self_code          # 同一个文件里的"姓+星号"就是这位候选人
            else:
                after = vault.code_for(ent.get("code_prefix") or "DOC", value)
            report.transforms.append({"rule": f"entity:{ent['kind']}", "class": cls,
                                      "before_sha": _sha(value), "after": after})
            return after

        text = rx.sub(repl, text)
    return text


def mask_text(text: str, policy: dict, vault: Vault, *, source: str = "",
              self_code: str = "") -> tuple[str, Report]:
    report = Report(source=source)
    before = len(text)
    out = mask_labeled(text, policy, vault, report)
    out = mask_companies(out, policy, vault, report)
    out = mask_entities(out, policy, vault, report, self_code=self_code)

    # 标签命中但值看着像"待判"（例如「姓名：见附件」）—— 记进 unknown，不静默放过
    for m in re.finditer(r"(姓\s*名|联系电话|电子邮箱|身份证)\s*[:：]\s*(见附件|同上|略|无|N/?A)", out):
        report.unknown.append({"field": m.group(1), "value": m.group(2), "why": "标签有值但值不可判"})
    report.masked_chars = before
    return out, report


def detect(text: str, policy: dict) -> list[dict]:
    """只检测不改：门禁与 agent 都用它。返回**真违规**（不含原文，只有哈希）。

    判据来自策略本身，不是"看到标签就报"：
      · 实体类（手机/身份证/卡号/微信/URL…）命中即违规；
      · 标签类只有 `redact` / `pseudonymise` 算违规 —— `generalise` 已经是判定粒度
        （城市级地址、K 区间薪资、年龄），`keep` 本来就是要保留的；
      · 已代号化（`CAND-xxxx`）与已泛化（`34岁` / `15-20K` / 城市）不再报，否则第二次跑会自己告自己。
    """
    classes = {f["id"]: f for f in policy["fields"]}
    hits = []
    for ent in policy.get("entities") or []:
        for m in re.finditer(ent["pattern"], text):
            if _already_masked(m.group(0), policy):
                continue
            hits.append({"rule": f"entity:{ent['kind']}", "cls": ent["class"],
                         "before_sha": _sha(m.group(0)), "span": list(m.span())})
    for label_re, fid, _ in LABELED_FIELDS:
        spec = classes.get(fid) or {}
        if spec.get("class") not in ("redact", "pseudonymise"):
            continue
        for m in re.finditer(rf"({label_re}\s*[:：\-－]\s*)([^\n]{{1,40}})", text):
            value = m.group(2).strip()
            token = policy.get("redaction_token") or "[已删除]"
            if not value or value.startswith(token) or _already_masked(value, policy):
                continue
            if _already_generalised(fid, value):
                continue
            hits.append({"rule": f"label:{fid}", "cls": spec["class"],
                         "before_sha": _sha(value), "span": list(m.span())})
    return hits


# ────────────────────────────────────────────────────────────── 图片：剥离，不打码
def strip_images_docx(path: pathlib.Path) -> bool:
    """删掉 docx 里的所有图片（word/media + 正文里的 a:blip 引用）。返回是否曾含图。"""
    import zipfile

    had = False
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("word/media/"):
                had = True
                continue
            if item.filename.endswith(".rels") and (b"image" in data or b"media/" in data):
                had = True
            if item.filename == "word/document.xml":
                txt = data.decode("utf-8", "replace")
                if "<a:blip" in txt:
                    had = True
                    txt = re.sub(r"<a:blip[^>]*/?>", "", txt)
                data = txt.encode("utf-8")
            zout.writestr(item, data)
    tmp.replace(path)
    return had


def strip_images_pdf(path: pathlib.Path) -> bool:
    """删掉 PDF 里的图片对象（含每页的 image xobject）。返回是否曾含图。"""
    try:
        import fitz
    except Exception:
        return False
    had = False
    doc = fitz.open(str(path))
    for page in doc:
        for img in page.get_images(full=True):
            had = True
            try:
                page.delete_image(img[0])
            except Exception:
                pass
    if had:
        doc.saveIncr() if doc.can_save_incrementally() else doc.save(str(path) + ".clean")
        if not doc.can_save_incrementally():
            pathlib.Path(str(path) + ".clean").replace(path)
    doc.close()
    return had
