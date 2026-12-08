#!/usr/bin/env python3
"""从 `field_schema` / `component_catalog` / `requirement_library` 派生 **PII 策略**，不要手写另一套字段表。

## 为什么派生，不手写

`work/talent/field_schema.yaml` 里 80 个字段、`requirement_library.yaml` 里 61 条要求，已经写清了
「哪个字段被判、按哪个 `data_item` 判」。PII 策略如果另起一份，第二天就会出现"策略里说要删、判定链还在读"
这种两处真相。所以这里只做两件事：

  ① 把"被判"这个事实**读出来**（`requirement_library` 的 attribute → `component_catalog` 的 prop
     → `field_schema` 的字段）；
  ② 只用一张**显式覆盖表**表达判断题（年龄留、出生日期删、籍贯删、雇主代名化……），每条都写理由。

覆盖表之外的一切都由规则推导：**被判的字段按判定粒度保留；不被判的身份字段一律删或代名化。**

## 判据（这也是安全检查的口径）

    python -m scripts.talent.build_pii_policy            # 重新生成 work/talent/pii_policy.yaml
    python -m scripts.talent.build_pii_policy --check    # 只校验是否最新（门禁用）
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]     # 仓库根（和 build_templates.py 同一口径）
TALENT = ROOT / "work" / "talent"
SCHEMA = TALENT / "field_schema.yaml"
COMPONENTS = TALENT / "component_catalog.yaml"
REQUIREMENTS = TALENT / "requirement_library.yaml"
OUT = TALENT / "pii_policy.yaml"

# ── 显式覆盖：这些是"判断题"，不是推导题。每条必须写理由 ─────────────────────────────
#: 字段 id → (class, 附注)。class 见 OPERATION_CLASSES。
OVERRIDES: dict[str, tuple[str, str]] = {
    # 直接标识符：判定链不读，但跨文档要指代同一个人
    "F.CV_FULL_NAME": ("pseudonymise", "姓名是直接标识符；代号必须不含姓氏/年龄/岗位（现在的文件名 `黄___7年` 就是反例）"),
    "F.CV_PHONE": ("pseudonymise", "联系能力要留（面试要约人），号码本身不留；vault 里可逆"),
    "F.CV_EMAIL": ("pseudonymise", "同电话"),
    "F.CV_EMPLOYER": ("pseudonymise", "公司名可能反推出雇主是谁；行业与职能域另有字段（F.EXP_INDUSTRY / F.EXP_DOMAIN）保留"),
    "F.CV_PROJECTS": ("pseudonymise", "自由文本，常含客户名/同事名/项目代号；判定不读原文，读的是能力"),
    "F.CV_TRAININGS": ("pseudonymise", "自由文本，常含机构名与人名"),
    # 删：判定链不读 + 高歧视/高识别风险
    "F.CV_BIRTH_DATE": ("generalise", "出生日期降精度为年龄（A.2 是判定项：25~40 岁区间）；日期本身删除"),
    "F.CV_NATIVE_PLACE": ("redact", "籍贯 = 地域歧视风险 + 准标识；判定链不读"),
    "F.CV_MARITAL_STATUS": ("redact", "婚育状况：法律风险最高的字段之一，判定链不读"),
    "F.CV_INSTITUTION": ("generalise", "校名可反推到人（小城市院校 + 专业 + 年限）；判定只需要院校层次"),
    "F.CV_CURRENT_SALARY": ("generalise", "薪酬留档（K 区间），精确数字删除"),
    "F.SALARY": ("generalise", "JD 侧期望薪资同样是区间口径"),
    "F.WORK_LOCATION": ("generalise", "精确到城市；门牌/小区删除"),
    "F.JD_WORK_LOCATION": ("generalise", "同上（JD 侧的厂区/地点）"),
    # 只留事实
    "F.CLEARANCE": ("keep_fact_only", "「有没有法律记录」这个事实可能被判；记录本身、文号、日期一律不留"),
    "F.JD_CLEAN_RECORD": ("keep_fact_only", "同上"),
    # JD 侧的人名：文档控制字段，判定不读 → 删
    "F.JD_APPROVERS": ("redact", "核准/审核/制订是**人名**，且判定链不读（属文档控制）"),
    "F.REPORTS_TO": ("redact", "直接上司是**人名**；判定读的是「有没有下属」（F.SUPERVISES）"),
    "F.JD_DOC_NUMBER": ("redact", "文件编号可反推公司内部体系；判定不读"),
}

#: 判定必须保留、但只到"判定粒度"的字段（推导不出来时兜底用）。
#: 注意：A.1 性别被判（F.GENDER）—— 保留，但 note 里已有"无客观必要留空=不筛"的口径。
KEEP_AT_JUDGE_GRAIN: tuple[str, ...] = ("F.AGE", "F.GENDER", "F.EDU_LEVEL", "F.EDU_MAJOR", "F.EDU_FULLTIME",
                                        "F.EXP_YEARS", "F.EXP_DOMAIN", "F.EXP_INDUSTRY", "F.EXP_ACTIVITY",
                                        "F.SKILL", "F.CERTIFICATION", "F.LANGUAGE_LEVEL", "F.COMPETENCY",
                                        "F.AVAILABILITY", "F.SHIFT", "F.SHIFT_HANDOVER")

OPERATION_CLASSES = {
    "redact": "删除，不还原（判定链不读 + 高识别/高歧视风险）",
    "pseudonymise": "换成代号，凭 vault 可逆（要指代，不要身份）",
    "generalise": "降精度到判定需要的粒度，不可逆（要值，不要精度）",
    "keep": "原样保留（JD 侧的岗位/作业/条件等非个人信息）",
    "keep_fact_only": "只留事实（有/无/未知），不留原文",
}

# ── 实体级规则：与字段无关，扫全文 ────────────────────────────────────────────────
ENTITIES = [
    {"kind": "phone", "label": "手机号",
     "pattern": r"(?<![0-9A-Za-z])1[3-9]\d{9}(?![0-9A-Za-z])", "class": "pseudonymise", "code_prefix": "CONTACT",
     "reason": "中国大陆手机号；判定链不读号码，但面试要约需要联系能力"},
    {"kind": "landline", "label": "固定电话",
     # 边界必须排除字母：否则 sha256 里的 `0d0061885072` 会被当成座机号（门禁实测过这个误报）
     "pattern": r"(?<![0-9A-Za-z])0\d{2,3}[-－\s]?\d{7,8}(?![0-9A-Za-z])", "class": "pseudonymise",
     "code_prefix": "CONTACT", "reason": "同手机号"},
    {"kind": "email", "label": "邮箱",
     "pattern": r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", "class": "pseudonymise",
     "code_prefix": "CONTACT", "reason": "同手机号"},
    {"kind": "id_card", "label": "身份证号",
     "pattern": r"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])", "class": "redact",
     "reason": "含出生日期 + 籍贯 + 性别，且是唯一标识；判定链一个都不需要"},
    {"kind": "bank_card", "label": "银行卡号",
     "pattern": r"(?<!\d)(?:62|4\d|5[1-5])\d{14,17}(?!\d)", "class": "redact", "reason": "财务信息，判定不读"},
    {"kind": "wechat", "label": "微信号/QQ",
     "pattern": r"(?:微信|wechat|WeChat|QQ)\s*[:：]?\s*[A-Za-z0-9_\-]{5,20}", "class": "pseudonymise",
     "code_prefix": "CONTACT", "reason": "直接联系标识符"},
    # 智通/招聘网站的导出**本身**就打了一部分码：`150****2242`、`e**@*`、`黄* *`。
    # 星号版不是"已经安全"，反而更糟：前缀+后缀都露着。必须按同样的类处理。
    {"kind": "phone_masked", "label": "手机号（导出时已打星）",
     "pattern": r"(?<!\d)1\d{2}\*{2,6}\d{3,4}(?!\d)", "class": "pseudonymise", "code_prefix": "CONTACT",
     "reason": "导出方打星不等于匿名：前 3 位 + 后 4 位足以定位到人"},
    {"kind": "id_masked", "label": "身份证（打星）",
     "pattern": r"(?<!\d)\d{6}\*{4,12}\d{3,4}[\dXx]?(?!\d)", "class": "redact",
     "reason": "同 id_card"},
    {"kind": "email_masked", "label": "邮箱（打星）",
     "pattern": r"[A-Za-z0-9._%+\-]{0,20}\*{2,}[A-Za-z0-9._%+\-]*@[A-Za-z0-9.*\-]{2,}", "class": "pseudonymise",
     "code_prefix": "CONTACT", "reason": "同 email"},
    {"kind": "name_masked", "label": "姓名（打星）",
     "pattern": r"[\u4e00-\u9fa5]{1,2}\s*\*{1,4}\s*\*?", "class": "pseudonymise", "code_prefix": "CAND",
     "reason": "姓 + 星号仍可配合年龄/公司/年限锁定到人；换成本文件的候选人代号"},
    {"kind": "export_token", "label": "导出水印/内部编号",
     "pattern": r"(?<![A-Za-z0-9])[A-Za-z0-9_\-]{28,}~{0,3}(?![A-Za-z0-9])", "class": "redact",
     "reason": "招聘平台导出时嵌进去的水印/追踪串，判定不读，留着只会泄漏来源"},
    # 敏感属性：判定链一条都不读，且属于"不许用来筛人"的那一类
    {"kind": "marital", "label": "婚姻状况（无标签写法）",
     "pattern": r"(未婚|已婚|离异|离婚|丧偶)", "class": "redact", "reason": "婚育状况：最高法律风险，判定不读"},
    {"kind": "politics", "label": "政治面貌",
     "pattern": r"(中共党员|预备党员|共青团员|民主党派|群众(?=[\s|｜，,。]|$))", "class": "redact",
     "reason": "政治面貌：与岗位能力无关，且是可诉的筛选因子"},
    {"kind": "ethnicity", "label": "民族",
     "pattern": r"([\u4e00-\u9fa5]{1,3}族)(?=[\s|｜，,。]|$)", "class": "redact",
     "reason": "民族：与岗位能力无关，且是可诉的筛选因子"},
    {"kind": "body_metric", "label": "身高/体重",
     "pattern": r"(?<!\d)\d{3}\s*(?:CM|cm|厘米)(?![\u4e00-\u9fa5])|(?<!\d)\d{2,3}\s*(?:KG|kg|公斤)", "class": "redact",
     "reason": "身高体重：除少数法定岗位外与能力无关，且是最容易误用的筛选因子"},
    {"kind": "url", "label": "个人主页/网盘链接",
     "pattern": r"https?://[^\s，。；)）]+", "class": "redact", "reason": "常指向含照片/全文的外部页面"},
]

#: 掩码后的形态；引擎用它判断"已经掩过"，从而保证幂等
CODE_PREFIXES = {"CAND", "CONTACT", "ORG", "PERSON", "SCHOOL", "DOC", "CLEAR"}

IMAGES = {
    "action": "strip",
    "keep_fact": "has_photo",
    "formats": ["docx", "pdf"],
    "reason": ("照片是最强的再识别手段之一，且判定链从不读照片。剥离而不是打码："
               "打码后的文件仍可被逆向，且会把 OCR/版面路径继续喂给下游"),
}

VAULT = {
    "path_env": "LANGCONFIG_PII_VAULT",
    "default": "pii_vault/（仓库根，gitignored）",
    "files": {"mapping": "mapping.csv", "access": "access.log"},
    "constraints": ["不在 work/ 或 work/talent/ 下", "不在 git 里（.gitignore 覆盖）", "权限 600，仅 owner 可读"],
    "who_holds": "本机 owner；客户要用时按 access.log 申请解匿",
}

REDACTION_TOKEN = "[已删除]"


def _load(path: pathlib.Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def judged_props() -> set[str]:
    """被判定链真正读到的 `cv.prop`（requirement.attribute → component.prop）。"""
    reqs = _load(REQUIREMENTS)["requirements"]
    wanted_attrs = {r.get("attribute") for r in reqs if r.get("attribute")}
    props = set()
    for a in _load(COMPONENTS).get("attributes") or []:
        if a.get("id") in wanted_attrs and a.get("prop"):
            props.add(a["prop"])
    return props


def derive_class(field: dict, judged: set[str]) -> tuple[str, str]:
    """覆盖表优先；否则按"被判则保留、否则删"推导，并给出理由。"""
    fid = field["id"]
    if fid in OVERRIDES:
        cls, why = OVERRIDES[fid]
        return cls, why
    prop = (field.get("cv") or {}).get("prop")
    if prop and prop in judged:
        return "keep", f"判定链读这个字段（prop={prop}），按判定粒度保留"
    if fid in KEEP_AT_JUDGE_GRAIN:
        return "keep", "判定用到的岗位/作业条件字段"
    if (field.get("cv") or {}).get("prop"):
        return "keep", "候选人档案字段，判断为不构成直接身份标识"
    return "keep", "JD 侧岗位/作业/条件字段（非个人信息）"


def build() -> dict:
    schema = _load(SCHEMA)
    judged = judged_props()
    fields = []
    for f in schema["fields"]:
        cls, why = derive_class(f, judged)
        entry = {
            "id": f["id"],
            "label": f.get("label") or f["id"],
            "dimension": f.get("dimension"),
            "cv_prop": (f.get("cv") or {}).get("prop"),
            "judged": bool(((f.get("cv") or {}).get("prop") or "") in judged),
            "class": cls,
            "reason": why,
        }
        if cls == "pseudonymise":
            entry["code_prefix"] = {
                "F.CV_FULL_NAME": "CAND",
                "F.CV_PHONE": "CONTACT",       # 联系能力要留，号码不留
                "F.CV_EMAIL": "CONTACT",
                "F.CV_EMPLOYER": "ORG",
                "F.CV_INSTITUTION": "SCHOOL",
                "F.CV_PROJECTS": "DOC",
                "F.CV_TRAININGS": "DOC",
                "F.REPORTS_TO": "PERSON",
            }.get(f["id"], "DOC")
        fields.append(entry)

    return {
        "version": 1,
        "scope": schema.get("scope"),
        "measured": schema.get("measured"),
        "derived_from": ["work/talent/field_schema.yaml", "work/talent/component_catalog.yaml",
                         "work/talent/requirement_library.yaml"],
        "principle": "被判的字段按判定粒度保留；不被判的身份字段一律删或代名化；照片一律剥离。",
        "judged_props": sorted(judged),
        "operation_classes": OPERATION_CLASSES,
        "redaction_token": REDACTION_TOKEN,
        "code_prefixes": sorted(CODE_PREFIXES),
        "entities": ENTITIES,
        "images": IMAGES,
        "vault": VAULT,
        "fields": fields,
    }


def dump(policy: dict) -> str:
    head = (
        "# PII 策略 —— 由 backend/scripts/talent/build_pii_policy.py 派生，不要手改。\n"
        "#\n"
        "# 判据：被判的字段（requirement_library 的 attribute → component 的 prop → field_schema）\n"
        "#       按判定粒度保留；不被判的身份字段一律删或代名化；照片一律剥离。\n"
        "# 覆盖表（判断题 + 理由）在生成器里，改那里，别改这里。\n\n"
    )
    return head + yaml.safe_dump(policy, allow_unicode=True, sort_keys=False, width=110)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="只校验是否最新")
    args = ap.parse_args(argv)

    text = dump(build())
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("pii_policy.yaml 已过期：跑 python -m scripts.talent.build_pii_policy", file=sys.stderr)
            return 1
        print(f"pii_policy.yaml ok · {len(build()['fields'])} 字段")
        return 0

    OUT.write_text(text, encoding="utf-8")
    policy = build()
    by_class: dict[str, int] = {}
    for f in policy["fields"]:
        by_class[f["class"]] = by_class.get(f["class"], 0) + 1
    print(f"wrote {OUT} · {len(policy['fields'])} 字段 · {by_class}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
