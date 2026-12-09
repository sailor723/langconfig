#!/usr/bin/env python3
"""生成《ESG · 劳工与人权（制造业）首版》的模拟数据集 `esg_labor`。

故事来源：`work/esg_labor_v1/PLAN.md`（D1–D9 决定、P1–P8 病理）与
`cases/Ecovadis assessment questionnaire.xlsx`（LAB100 / LAB313 / LAB600 三题的逐选项证据要求）。

本数据集不是「把表填满」，而是让 PLAN 的每一条断言都能被 SQL 证伪：

* **答案先定死，数据往下分配。** `work/esg_labor_v1/truth.json` 先写死 12/20 的得分、
  75% 的站点覆盖率、76.92% 的培训覆盖率；本脚本按这些数反推每张表的行。
  「12 个得分」是构造出来的，不是碰巧凑出来的。
* **得分状态是算出来的，不是存的一列。** `v_claim_status` 视图把
  「有页码引证 + 文件在时效内 + 政策有承诺对象 / 培训记录完整 / KPI 有实测值」
  这些规则编译成一个布尔；`dim_claim` 里没有任何 `is_credited` 列。
  手填一列等于把答案写进题目。
* **两种粒度不混表。** 培训的「次数」（program × site × 员别）在 `fact_training`，
  培训的「性质」（课程名、课时、是否有定期复核）在 `dim_program`。
* **病理按设计植入（P1–P8）**：口号式政策、无课程名的签到表、只列危险源的风险表、
  只覆盖 40 人的体检、刚好过期 11 天的政策与刚好在限内的对照、承包商零培训、
  顶到 55 份上限的文件库、只有目标值的 KPI。

时间窗：`as_of = 2026-12-09`（评估日）。政策时效 8 年、报告 2 年。
P5 的两份政策签发日相差 80 天，一份 7 年 11 个月（通过）、一份 8 年 2 个月（失效）——
这是本数据集里唯一一处「差 11 天就翻面」的边界。

用法：
    python backend/scripts/mock/gen_esg_labor.py --reset
    python backend/scripts/mock/gen_esg_labor.py --dry-run          # 只算不写
    python backend/scripts/mock/gen_esg_labor.py --reset --verify   # 造完对着 truth.json 校
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

SEED = 20261209
AS_OF = dt.date(2026, 12, 9)
POLICY_VALIDITY_YEARS = 8
REPORT_VALIDITY_YEARS = 2
DOC_CAP = 55
# 小企业版问卷的总量（评分表事实）：12 题 / 4 主题。本切片只做 3 题 / 1 主题。
QUESTIONNAIRE_QUESTIONS = 12
QUESTIONNAIRE_THEMES = 4

ROOT = pathlib.Path(__file__).resolve().parents[3]
TRUTH = ROOT / "work" / "esg_labor_v1" / "truth.json"

DSN = {
    "host": "127.0.0.1",
    "port": 5433,
    "user": "langconfig",
    "password": "langconfig_dev",
}


# ─────────────────────────────────────────────────────────────── 元数据
COMPANY = (1, "样板半导体设备（苏州）有限公司", "xs", "半导体专用设备制造", 200, 60)

SITES = [
    ("S1", "总部", "hq", 60, 10),
    ("S2", "生产厂区", "plant", 140, 50),
]

# 第五列 = 本切片是否覆盖。**范围本身是数据**，不是看板上的手打文字。
# 后两列 = ESG 分类。**分类本身是数据**：看板按它排章节，不是靠标题里写一段话。
# X = 跨类（General 主题不属于 E/S/G 任何一类，硬塞进 G 会把通用项冒充治理项）。
THEMES = [
    ("T_GEN", "General", "Medium", "通用主题，本切片不含", False, "X", "跨类（通用）"),
    ("T_LAB", "Labor & Human Rights", "High", "本切片主题；主题权重 High", True, "S", "社会"),
    ("T_ENV", "Environment", "Low", "不在本切片", False, "E", "环境"),
    ("T_ETH", "Ethics", "Low", "不在本切片", False, "G", "治理"),
]

QUESTIONS = [
    ("LAB100xs", "T_LAB", "Labor & Human Rights Policies", "High", 4),
    ("LAB313xs", "T_LAB", "Labor & Human Rights Measures", "High", 12),
    ("LAB600xs", "T_LAB", "Labor & Human Rights Reporting", "Medium", 4),
]

# claim_id, question, option_code, 名称, 类型, 证据规则, 证据program
CLAIMS = [
    ("lab100_health_safety",          "LAB100xs", "LAB100#opt-01", "员工健康与安全政策",   "policy", "page_locator",              None),
    ("lab100_working_conditions",     "LAB100xs", "LAB100#opt-02", "工作条件政策",         "policy", "page_locator",              None),
    ("lab100_career_training",        "LAB100xs", "LAB100#opt-03", "职业发展与培训政策",   "policy", "page_locator",              None),
    ("lab100_dei",                    "LAB100xs", "LAB100#opt-04", "多元平等包容政策",     "policy", "page_locator",              None),
    ("lab313_health_care_coverage",   "LAB313xs", "LAB313#opt-01", "员工医疗保险覆盖",     "action", "page_locator",              None),
    ("lab313_flexible_work",          "LAB313xs", "LAB313#opt-02", "弹性工作安排",         "action", "page_locator",              None),
    ("lab313_overtime_comp",          "LAB313xs", "LAB313#opt-03", "超时工作补偿",         "action", "page_locator",              None),
    ("lab313_family_friendly",        "LAB313xs", "LAB313#opt-04", "家庭友好计划",         "action", "page_locator",              None),
    ("lab313_skills_training",        "LAB313xs", "LAB313#opt-05", "技能发展培训",         "action", "complete_training_record",  "SKILL_TRAINING"),
    ("lab313_performance_review",     "LAB313xs", "LAB313#opt-06", "定期个人绩效评估",     "action", "page_locator",              None),
    ("lab313_hs_risk_assessment",     "LAB313xs", "LAB313#opt-07", "职业健康安全风险评估", "action", "complete_risk_assessment",  "HS_RISK_ASSESSMENT"),
    ("lab313_hs_training",            "LAB313xs", "LAB313#opt-08", "全员健康安全培训",     "action", "page_locator",              "HS_TRAINING"),
    ("lab313_health_checkup",         "LAB313xs", "LAB313#opt-09", "定期职业健康体检",     "action", "page_locator",              "HEALTH_CHECKUP"),
    ("lab313_emergency_plan",         "LAB313xs", "LAB313#opt-10", "健康安全应急预案",     "action", "page_locator",              "EMERGENCY_DRILL"),
    ("lab313_dei_training",           "LAB313xs", "LAB313#opt-11", "DE&I 意识培训",        "action", "page_locator",              "DEI_TRAINING"),
    ("lab313_minority_inclusion",     "LAB313xs", "LAB313#opt-12", "少数群体包容行动",     "action", "page_locator",              None),
    ("lab600_hs_kpi",                 "LAB600xs", "LAB600#opt-01", "H&S KPI 披露",         "kpi",    "measured_kpi",              None),
    ("lab600_working_conditions_kpi", "LAB600xs", "LAB600#opt-02", "工作条件 KPI 披露",    "kpi",    "measured_kpi",              None),
    ("lab600_career_training_kpi",    "LAB600xs", "LAB600#opt-03", "培训 KPI 披露",        "kpi",    "measured_kpi",              None),
    ("lab600_dei_kpi",                "LAB600xs", "LAB600#opt-04", "DE&I KPI 披露",        "kpi",    "measured_kpi",              None),
]

# 18 份有意义的文件 + 37 份填充 = 55（顶到上限，P7）
DOCS = [
    ("D01", "员工健康与安全政策",        "policy",    dt.date(2024, 3, 15),  24, None, True),
    ("D02", "工作条件政策",              "policy",    dt.date(2018, 12, 20), 18, None, True),   # 7年11月 → 有效
    ("D03", "员工手册",                  "handbook",  dt.date(2023, 5, 1),   62, None, True),
    ("D04", "多元平等包容政策",          "policy",    dt.date(2018, 10, 1),  12, None, True),   # 8年2月 → 失效
    ("D05", "行为准则",                  "conduct",   dt.date(2025, 1, 10),  28, None, True),   # P7：挂 6 个回答
    ("D06", "2026 年健康与安全培训记录", "record",    dt.date(2026, 11, 30),  6, None, True),
    ("D07", "2026 年技能培训签到表",     "record",    dt.date(2026, 10, 15),  4, None, True),   # P2
    ("D08", "工作场所危险源识别表",      "record",    dt.date(2026, 9, 1),    5, None, True),   # P3
    ("D09", "2026 年员工年度体检报告",   "record",    dt.date(2026, 8, 20),   9, None, True),   # P4
    ("D10", "应急准备与响应程序",        "procedure", dt.date(2025, 6, 30), 16, None, True),
    ("D11", "绩效评估管理办法",          "procedure", dt.date(2024, 11, 11), 11, None, True),
    ("D12", "弹性工作与远程办公规定",    "procedure", dt.date(2025, 3, 3),   8, None, True),
    ("D13", "加班补偿管理办法",          "procedure", dt.date(2023, 8, 8),  10, None, True),
    ("D14", "员工医疗保险方案",          "procedure", dt.date(2025, 1, 20), 14, None, True),
    ("D15", "2026 年 DE&I 意识培训记录", "record",    dt.date(2026, 7, 7),    5, None, True),
    ("D16", "2026 年 H&S KPI 台账",      "report",    dt.date(2026, 12, 1),  12, None, True),
    ("D17", "2026 年员工福利 KPI 台账",  "report",    dt.date(2026, 12, 1),  15, None, True),
    ("D18", "厂区版健康与安全政策",      "policy",    dt.date(2025, 9, 12),  20, "S2", True),
]

# 26 条有意义的引证：20 条主体 + 6 条同一份《行为准则》挂 6 个回答（P7 / D3）
LINKS_CORE = [
    ("lab100_health_safety",        "D01", 12,   "S1"),
    ("lab100_health_safety",        "D18", 8,    "S2"),
    ("lab100_working_conditions",   "D02", 5,    "S1"),   # 只有总部 → 站点覆盖率 3/4
    ("lab100_career_training",      "D03", 31,   "S1"),
    ("lab100_dei",                  "D04", 4,    "S1"),
    ("lab313_health_care_coverage", "D14", 3,    None),
    ("lab313_flexible_work",        "D12", 2,    None),
    ("lab313_overtime_comp",        "D13", 6,    None),
    ("lab313_family_friendly",      "D03", None, None),   # 无页码 → 不得分
    ("lab313_skills_training",      "D07", 2,    None),
    ("lab313_performance_review",   "D11", 4,    None),
    ("lab313_hs_risk_assessment",   "D08", 1,    None),
    ("lab313_hs_training",          "D06", 3,    "S1"),
    ("lab313_hs_training",          "D06", 3,    "S2"),
    ("lab313_health_checkup",       "D09", 2,    None),
    ("lab313_emergency_plan",       "D10", 9,    None),
    ("lab313_dei_training",         "D15", 2,    None),
    ("lab600_hs_kpi",               "D16", 5,    None),
    ("lab600_working_conditions_kpi", "D17", 5,  None),
    ("lab600_career_training_kpi",  "D17", 9,    None),
]
LINKS_COC = [
    ("lab100_health_safety",      "D05", 3, "S1"),
    ("lab100_working_conditions", "D05", 4, "S1"),
    ("lab313_health_care_coverage", "D05", 6, None),
    ("lab313_flexible_work",      "D05", 7, None),
    ("lab313_overtime_comp",      "D05", 8, None),
    ("lab313_performance_review", "D05", 9, None),
]
# 42 条填充引证：只落在「加一条有效页码也不会翻面」的主张上。
# ⚠️ 不要把 lab100_dei 放进来：它唯一的失败理由是「政策签发超过 8 年」（P5），
#    而填充文件都是 2024 年后的有效文件——加一条就会把 P5 整条病理抹掉。
#    同理，任何**靠时效**失败的主张（`lab100_dei`）都不能收填充引证。
FILLER_CLAIMS = [
    "lab100_health_safety", "lab100_career_training",
    "lab313_health_care_coverage", "lab313_flexible_work", "lab313_overtime_comp",
    "lab313_performance_review", "lab313_hs_training", "lab313_health_checkup",
    "lab313_emergency_plan", "lab313_skills_training", "lab313_hs_risk_assessment",
    "lab600_hs_kpi", "lab600_working_conditions_kpi", "lab600_career_training_kpi",
]  # 14 条 × 3 = 42

POLICY_ROWS = [
    ("lab100_health_safety",      "S1", True,  True,  "全体 200 名员工与 60 名承包商"),
    ("lab100_health_safety",      "S2", True,  True,  "生产厂区全体作业人员"),
    ("lab100_working_conditions", "S1", True,  False, "总部办公人员"),          # 只在总部
    ("lab100_career_training",    "S1", False, False, "员工手册第 31 页一句话"),  # P1
    ("lab100_career_training",    "S2", False, False, "员工手册第 31 页一句话"),  # P1 → 断言 2
    ("lab100_dei",                "S1", True,  True,  "全体人员"),
    ("lab100_dei",                "S2", True,  True,  "全体人员"),
]

PROGRAMS = [
    ("HS_TRAINING",        "健康与安全培训",   "岗位健康与安全培训",  4,    True,  True),
    ("SKILL_TRAINING",     "技能提升培训",     None,                  None, True,  True),   # P2
    ("HS_RISK_ASSESSMENT", "工作场所风险评估", None,                  None, False, False),  # P3
    ("DEI_TRAINING",       "DE&I 意识培训",    "多元平等包容意识",    2,    True,  True),
    ("HEALTH_CHECKUP",     "职业健康体检",     None,                  None, True,  True),
    ("EMERGENCY_DRILL",    "应急演练",         "消防与疏散演练",      2,    True,  True),
]

TRAINING = [
    ("HS_TRAINING",    "S1", "employee",   60),
    ("HS_TRAINING",    "S2", "employee",  140),   # 承包商无记录 → P6
    ("SKILL_TRAINING", "S1", "employee",   24),
    ("DEI_TRAINING",   "S1", "employee",   60),
    ("DEI_TRAINING",   "S2", "employee",  140),
]

CHECKUPS = [("S1", "employee", 2026, 40)]   # P4：只覆盖 40 人

KPIS = [
    ("lab600_hs_kpi",                 "LTIFR（百万工时损工事故率）", "2026", 2.50, 3.10, True),
    ("lab600_working_conditions_kpi", "员工满意度（%）",           "2026", 75.00, 71.00, True),
    ("lab600_career_training_kpi",    "人均培训小时",              "2027", 20.00, None, False),  # P8
]


# ─────────────────────────────────────────────────────────────── DDL
DDL = """
CREATE TABLE dim_company (
  company_id       integer PRIMARY KEY,
  name_zh          text NOT NULL,
  size_band        text NOT NULL CHECK (size_band IN ('xs','s','m','l')),
  industry_zh      text NOT NULL,
  employees_total  integer NOT NULL,
  contractors_total integer NOT NULL
);

CREATE TABLE dim_site (
  site_id        text PRIMARY KEY,
  site_name_zh   text NOT NULL,
  site_type      text NOT NULL CHECK (site_type IN ('hq','plant')),
  employees      integer NOT NULL,
  contractors    integer NOT NULL
);

CREATE TABLE dim_workforce (
  site_id         text NOT NULL REFERENCES dim_site(site_id),
  workforce_type  text NOT NULL CHECK (workforce_type IN ('employee','contractor')),
  headcount       integer NOT NULL,
  PRIMARY KEY (site_id, workforce_type)
);

CREATE TABLE dim_theme (
  theme_id           text PRIMARY KEY,
  theme_name_zh      text NOT NULL,
  theme_weight_code  text NOT NULL CHECK (theme_weight_code IN ('High','Medium','Low')),
  theme_weight_note_zh text NOT NULL,
  is_in_scope        boolean NOT NULL,
  esg_category       text NOT NULL CHECK (esg_category IN ('E','S','G','X')),
  esg_category_zh    text NOT NULL
);

CREATE TABLE dim_question (
  question_code      text PRIMARY KEY,
  theme_id           text NOT NULL REFERENCES dim_theme(theme_id),
  question_name_zh   text NOT NULL,
  indicator_impact   text NOT NULL CHECK (indicator_impact IN ('High','Medium','Low')),
  creditable_claims  integer NOT NULL
);

CREATE TABLE dim_claim (
  claim_id         text PRIMARY KEY,
  question_code    text NOT NULL REFERENCES dim_question(question_code),
  option_code      text NOT NULL UNIQUE,
  claim_name_zh    text NOT NULL,
  claim_type       text NOT NULL CHECK (claim_type IN ('policy','action','kpi')),
  evidence_rule    text NOT NULL CHECK (evidence_rule IN
                     ('page_locator','complete_training_record','complete_risk_assessment','measured_kpi')),
  evidence_program text NULL REFERENCES dim_program(program_code),
  is_required      boolean NOT NULL DEFAULT true
);

CREATE TABLE dim_document (
  document_id   text PRIMARY KEY,
  doc_name      text NOT NULL,
  doc_type      text NOT NULL CHECK (doc_type IN ('policy','procedure','record','report','handbook','conduct')),
  issued_on     date NOT NULL,
  page_count    integer NOT NULL,
  site_id       text NULL REFERENCES dim_site(site_id),
  is_published  boolean NOT NULL DEFAULT true
);

CREATE TABLE fact_policy (
  claim_id         text NOT NULL REFERENCES dim_claim(claim_id),
  site_id          text NOT NULL REFERENCES dim_site(site_id),
  has_objectives   boolean NOT NULL,
  has_quant_target boolean NOT NULL,
  scope_text       text NOT NULL,
  PRIMARY KEY (claim_id, site_id)
);

CREATE TABLE fact_evidence_link (
  link_id      integer PRIMARY KEY,
  claim_id     text NOT NULL REFERENCES dim_claim(claim_id),
  document_id  text NOT NULL REFERENCES dim_document(document_id),
  page_no      integer NULL,
  site_id      text NULL REFERENCES dim_site(site_id)
);

CREATE TABLE fact_training (
  program_code   text NOT NULL REFERENCES dim_program(program_code),
  site_id        text NOT NULL REFERENCES dim_site(site_id),
  workforce_type text NOT NULL CHECK (workforce_type IN ('employee','contractor')),
  trained_count  integer NOT NULL,
  PRIMARY KEY (program_code, site_id, workforce_type)
);

CREATE TABLE fact_health_checkup (
  site_id        text NOT NULL REFERENCES dim_site(site_id),
  workforce_type text NOT NULL,
  exam_year      integer NOT NULL,
  examined_count integer NOT NULL,
  PRIMARY KEY (site_id, workforce_type, exam_year)
);

CREATE TABLE fact_kpi (
  claim_id       text NOT NULL REFERENCES dim_claim(claim_id),
  kpi_name_zh    text NOT NULL,
  period         text NOT NULL,
  target_value   numeric(12,2) NULL,
  measured_value numeric(12,2) NULL,
  is_measured    boolean NOT NULL,
  PRIMARY KEY (claim_id, period)
);
"""

DDL_BUDGET = """
CREATE TABLE dim_assessment_budget (
  assessment_id        text PRIMARY KEY,
  document_cap         integer NOT NULL,
  policy_validity_years integer NOT NULL,
  report_validity_years integer NOT NULL,
  as_of_date           date NOT NULL,
  questionnaire_questions integer NOT NULL,
  questionnaire_themes    integer NOT NULL
);
"""

# 三个物化视图：把「跨 grain / 聚合乘法」变成同 grain 的一列。
# 仓库的原则是「指标只在视图里，不在表里」——派生量就该落在这里，而不是写成一条假装能编的 formula。
VIEWS = """
-- 培训覆盖率的槽位：把「分子在 fact_training、分母在 dim_workforce」拉平成同一 grain
-- (site × workforce_type)，没有培训记录的员别补 0（承包商的 0 是事实，不是缺失）。
CREATE VIEW v_hs_training_coverage AS
SELECT w.site_id,
       w.workforce_type,
       COALESCE(t.trained_count, 0) AS trained_count,
       w.headcount
FROM dim_workforce w
LEFT JOIN fact_training t
       ON t.site_id = w.site_id
      AND t.workforce_type = w.workforce_type
      AND t.program_code = 'HS_TRAINING';

-- 站点覆盖率的槽位：(已得分政策主张 × 全部站点) 的笛卡尔积，预先落成一个布尔。
-- 分母 4 行、分子 3 行 —— 分母不再需要「聚合层乘法」。
CREATE VIEW v_policy_claim_site_slot AS
SELECT c.claim_id,
       s.site_id,
       (l.claim_id IS NOT NULL) AS is_covered,
       l.document_id,
       l.page_no
FROM dim_claim c
CROSS JOIN dim_site s
LEFT JOIN (
    -- 一个 (主张 × 站点) 可能有多条引证；槽位的粒度是「对」，不是「引证」，所以先聚到一行。
    --
    -- 公司级证据（site_id IS NULL）**覆盖全部站点**：集团发文按定义在每个站点都适用。原版用
    -- `el.site_id IS NOT NULL` 把它们排除在外，于是「有没有证据」这道题两个视图给出两个答案
    -- （v_policy_coverage_reason 认公司级、槽位视图不认；实测 lab100_career_training 是 2 比 0）。
    -- 现在两边同一语义：站点级或公司级都算覆盖；「这个站点有没有部署这项政策」是 fact_policy 的事，
    -- 不是证据的事——两件事不要混。
    SELECT claim_id, site_id,
           min(document_id) AS document_id, min(page_no) AS page_no
    FROM (
        SELECT el.claim_id,
               -- 公司级行展开成「对该主张的每个站点都成立」
               COALESCE(el.site_id, s2.site_id) AS site_id,
               el.document_id, el.page_no
        FROM fact_evidence_link el
        JOIN dim_document d ON d.document_id = el.document_id
        CROSS JOIN dim_site s2
        WHERE el.page_no IS NOT NULL AND d.is_published
          AND (el.site_id IS NULL OR el.site_id = s2.site_id)
    ) spread
    GROUP BY claim_id, site_id
) l ON l.claim_id = c.claim_id AND l.site_id = s.site_id
WHERE c.claim_type = 'policy'
  AND EXISTS (SELECT 1 FROM fact_evidence_link el2
              JOIN dim_document d2 ON d2.document_id = el2.document_id
              WHERE el2.claim_id = c.claim_id AND el2.page_no IS NOT NULL
                AND d2.is_published AND d2.issued_on >= DATE '2018-12-09')
  AND EXISTS (SELECT 1 FROM fact_policy fp
              WHERE fp.claim_id = c.claim_id AND fp.has_objectives);

-- 政策覆盖：主题 × 站点，8 个格子。**这是 ESG 读者真正要看的表**——不是「问卷几题」，
-- 而是「哪一项政策在哪个站点落地、有没有被认」。
CREATE VIEW v_policy_coverage AS
SELECT c.claim_id,
       c.claim_name_zh AS topic_zh,
       s.site_id,
       s.site_name_zh AS site_zh,
       (fp.claim_id IS NOT NULL) AS has_policy,
       COALESCE(fp.has_objectives, false) AS has_objectives,
       EXISTS (SELECT 1 FROM fact_evidence_link el
               JOIN dim_document d ON d.document_id = el.document_id
               WHERE el.claim_id = c.claim_id AND el.page_no IS NOT NULL AND d.is_published
                 AND d.issued_on >= DATE '2018-12-09'
                 AND (el.site_id = s.site_id OR el.site_id IS NULL)) AS has_valid_evidence
FROM dim_claim c
CROSS JOIN dim_site s
LEFT JOIN fact_policy fp ON fp.claim_id = c.claim_id AND fp.site_id = s.site_id
WHERE c.claim_type = 'policy';

-- 政策主题：一条政策一行（4 行）。有了它，「政策有几项」才是可编译的数——
-- 没有这张表，简介里说「四项政策 × 两个站点」时，那个「四」只能是手打的中文数字。
CREATE VIEW v_policy_topic AS
SELECT DISTINCT c.claim_id, c.claim_name_zh AS topic_zh
FROM dim_claim c
WHERE c.claim_type = 'policy';

-- 失效原因：每格一个（互斥、穷尽），4 类之和 = 8 格。
-- 这张视图让「为什么掉」从散文变成一次分组——ESG 读者第一个要问的就是这个。
CREATE OR REPLACE VIEW v_policy_coverage_reason AS
SELECT claim_id, topic_zh, site_id, site_zh, has_policy, has_objectives, has_valid_evidence,
       CASE
         WHEN NOT has_policy                          THEN 'unwritten'
         WHEN has_policy AND NOT has_objectives       THEN 'no_objectives'
         WHEN has_policy AND has_objectives AND NOT has_valid_evidence THEN 'evidence_expired'
         ELSE 'effective'
       END AS result_code,
       CASE
         WHEN NOT has_policy                          THEN '站点未部署'
         WHEN has_policy AND NOT has_objectives       THEN '无承诺对象'
         WHEN has_policy AND has_objectives AND NOT has_valid_evidence THEN '证据失效'
         ELSE '有效'
       END AS result_zh
FROM v_policy_coverage;

-- 培训覆盖：程序 × 员别（跨站点合计），6 行。**承包商那一列是不是 0，是制造业 S 维度的核心问题**。
CREATE VIEW v_training_by_program_workforce AS
SELECT p.program_code, p.program_name_zh, w.workforce_type,
       COALESCE(sum(t.trained_count), 0) AS trained_count,
       sum(w.headcount) AS headcount
FROM (SELECT DISTINCT program_code, program_name_zh FROM dim_program) p
CROSS JOIN dim_workforce w
LEFT JOIN fact_training t
       ON t.program_code = p.program_code
      AND t.site_id = w.site_id
      AND t.workforce_type = w.workforce_type
GROUP BY p.program_code, p.program_name_zh, w.workforce_type;

-- 主张的判定结果落成一张表：Sankey 的流量与 Treemap 的两维分组都要把「得分/未得分」
-- 当成一列，而它不是 dim_claim 里的列（状态是算出来的）。
CREATE VIEW v_claim_outcome AS
SELECT c.claim_id,
       c.question_code,
       c.claim_type,
       CASE WHEN v.credit_rule_satisfied THEN 'credited' ELSE 'not_credited' END AS outcome
FROM dim_claim c
JOIN v_claim_status v USING (claim_id);

-- 文件预算：上限来自 dim_assessment_budget（评分表事实），余量是派生量。
CREATE VIEW v_document_budget AS
SELECT b.assessment_id,
       b.document_cap,
       (SELECT count(*) FROM dim_document) AS documents_used,
       b.document_cap - (SELECT count(*) FROM dim_document) AS documents_remaining
FROM dim_assessment_budget b;
"""

# dim_program 必须先建，因为 dim_claim.evidence_program 引用它
DDL_PROGRAM = """
CREATE TABLE dim_program (
  program_code        text PRIMARY KEY,
  program_name_zh     text NOT NULL,
  course_name         text NULL,
  hours               integer NULL,
  has_periodic_review boolean NOT NULL DEFAULT true,
  has_action_plan     boolean NOT NULL DEFAULT true
);
"""

VIEW = """
CREATE VIEW v_claim_status AS
SELECT
  c.claim_id,
  c.question_code,
  c.option_code,
  c.claim_name_zh,
  c.claim_type,
  c.evidence_rule,
  c.is_required,
  CASE
    WHEN c.evidence_rule = 'measured_kpi' THEN
      EXISTS (SELECT 1 FROM fact_kpi k WHERE k.claim_id = c.claim_id AND k.is_measured)
    WHEN c.evidence_rule = 'complete_training_record' THEN
      EXISTS (SELECT 1 FROM fact_evidence_link l
              JOIN dim_document d USING (document_id)
              WHERE l.claim_id = c.claim_id AND l.page_no IS NOT NULL AND d.is_published)
      AND EXISTS (SELECT 1 FROM dim_program p
                  WHERE p.program_code = c.evidence_program
                    AND p.course_name IS NOT NULL AND p.hours IS NOT NULL)
    WHEN c.evidence_rule = 'complete_risk_assessment' THEN
      EXISTS (SELECT 1 FROM fact_evidence_link l
              JOIN dim_document d USING (document_id)
              WHERE l.claim_id = c.claim_id AND l.page_no IS NOT NULL AND d.is_published)
      AND EXISTS (SELECT 1 FROM dim_program p
                  WHERE p.program_code = c.evidence_program
                    AND p.has_periodic_review AND p.has_action_plan)
    WHEN c.claim_type = 'policy' THEN
      EXISTS (SELECT 1 FROM fact_evidence_link l
              JOIN dim_document d USING (document_id)
              WHERE l.claim_id = c.claim_id AND l.page_no IS NOT NULL AND d.is_published
                AND d.issued_on >= DATE '2026-12-09' - INTERVAL '8 years')
      AND EXISTS (SELECT 1 FROM fact_policy fp
                  WHERE fp.claim_id = c.claim_id AND fp.has_objectives)
    ELSE
      EXISTS (SELECT 1 FROM fact_evidence_link l
              JOIN dim_document d USING (document_id)
              WHERE l.claim_id = c.claim_id AND l.page_no IS NOT NULL AND d.is_published)
  END AS credit_rule_satisfied
FROM dim_claim c;
"""


def filler_docs():
    """37 份填充文件，日期都在 2024 之后（不碰 P5 的过期判定），站点轮转。"""
    types = ["procedure", "record", "report", "policy", "handbook"]
    out = []
    for i in range(19, 56):
        n = i - 19
        out.append((
            f"D{i:02d}",
            f"补充证据材料-{n + 1:02d}",
            types[n % len(types)],
            dt.date(2024, 6, 1) + dt.timedelta(days=(n * 17) % 900),
            6 + (n * 3) % 24,
            "S2" if n % 4 == 3 else None,
            True,
        ))
    return out


def build_links(all_docs):
    """68 条引证：20 主体 + 6 行为准则 + 42 填充。填充只落在不会翻面的主张上。"""
    links = []
    for c, d, p, s in LINKS_CORE:
        links.append((c, d, p, s))
    for c, d, p, s in LINKS_COC:
        links.append((c, d, p, s))
    filler_doc_ids = [d[0] for d in all_docs if int(d[0][1:]) >= 19]
    k = 0
    for claim in FILLER_CLAIMS:
        for j in range(3):
            doc = filler_doc_ids[(k * 7 + j) % len(filler_doc_ids)]
            page = 2 + (k * 3 + j) % 18
            # 主张 1（政策）可以落在 S1/S2；其余用 NULL，避免碰到站点覆盖率的 3/4
            site = "S1" if (claim == "lab100_health_safety" and j % 2 == 0) else None
            links.append((claim, doc, page, site))
            k += 1
    return links


def verify(cur, truth):
    """对着 truth.json 的 independent_sql / headline / invariants 逐条校。"""
    bad = []

    def run(sql):
        cur.execute(sql)
        return cur.fetchone()[0]

    for name, sql in truth["independent_sql"].items():
        if name.startswith("_"):
            continue
        got = run(sql)
        want = truth["headline"][name]
        if isinstance(want, float):
            ok = abs(float(got) - want) < 0.005
        else:
            ok = int(got) == int(want)
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {name:34} got={got!s:<12} want={want}")
        if not ok:
            bad.append(name)

    print("\n  ── invar iants ──")
    for inv in truth["invariants"]:
        got = run(inv["sql"])
        ok = int(got) == int(inv["expect"])
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {inv['id']:24} got={got!s:<8} want={inv['expect']:<8} — {inv['why'][:44]}")
        if not ok:
            bad.append(inv["id"])

    print("\n  ── 病理 P1–P8 ──")
    for p in truth["pathologies"]:
        got = run(p["assert_sql"])
        ok = int(got) == int(p["assert_value"])
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {p['id']} {p['kind']:26} got={got!s:<8} want={p['assert_value']}")
        if not ok:
            bad.append(p["id"])

    print("\n  ── 逐个主张的期望状态 ──")
    cur.execute("SELECT claim_id, credit_rule_satisfied FROM v_claim_status")
    actual = {r[0]: "credited" if r[1] else "not_credited" for r in cur.fetchall()}
    for cid, want in truth["claims"].items():
        if cid.startswith("_"):
            continue
        got = actual.get(cid)
        ok = got == want
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {cid:32} {got:<14} want={want}")
        if not ok:
            bad.append(cid)

    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbname", default="esg_labor")
    ap.add_argument("--reset", action="store_true", help="DROP 后重建（会删掉同名库）")
    ap.add_argument("--dry-run", action="store_true", help="只算不写")
    ap.add_argument("--verify", action="store_true", help="造完对着 truth.json 校")
    args = ap.parse_args()

    truth = json.loads(TRUTH.read_text(encoding="utf-8")) if TRUTH.is_file() else None
    all_docs = DOCS + filler_docs()
    links = build_links(all_docs)

    print(f"生成计划：documents={len(all_docs)}  evidence_links={len(links)}  "
          f"claims={len(CLAIMS)}  sites={len(SITES)}")

    if args.dry_run:
        print("\n[dry-run] 不写库。")
        return 0

    admin = psycopg2.connect(dbname="postgres", **DSN)
    admin.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    with admin.cursor() as cur:
        if args.reset:
            cur.execute(f'DROP DATABASE IF EXISTS "{args.dbname}"')
            print(f"  dropped  {args.dbname}")
        cur.execute(f'CREATE DATABASE "{args.dbname}"')
    admin.close()
    print(f"  created  {args.dbname}")

    conn = psycopg2.connect(dbname=args.dbname, **DSN)
    cur = conn.cursor()

    cur.execute(DDL_PROGRAM)
    # dim_program 先灌，因为 dim_claim 引用它
    cur.executemany(
        "INSERT INTO dim_program (program_code, program_name_zh, course_name, hours,"
        " has_periodic_review, has_action_plan) VALUES (%s,%s,%s,%s,%s,%s)", PROGRAMS)

    for stmt in [s.strip() for s in DDL.split(";") if s.strip()]:
        # 只跳过 dim_program 本身（它已由 DDL_PROGRAM 建好）。
        # 不能按 "dim_program 出现在语句里" 判断：dim_claim 与 fact_training 都以 FK
        # 形式引用它，那样会把这两张表一起跳过（实测：dim_claim 未建 → 后续 UndefinedTable）。
        if stmt.startswith("CREATE TABLE dim_program"):
            continue
        cur.execute(stmt)

    cur.execute("INSERT INTO dim_company VALUES (%s,%s,%s,%s,%s,%s)", COMPANY)
    cur.executemany("INSERT INTO dim_site VALUES (%s,%s,%s,%s,%s)", SITES)
    for site_id, _name, _t, emp, con in SITES:
        cur.execute("INSERT INTO dim_workforce VALUES (%s,%s,%s)", (site_id, "employee", emp))
        cur.execute("INSERT INTO dim_workforce VALUES (%s,%s,%s)", (site_id, "contractor", con))

    cur.executemany("INSERT INTO dim_theme VALUES (%s,%s,%s,%s,%s,%s,%s)", THEMES)
    cur.executemany("INSERT INTO dim_question VALUES (%s,%s,%s,%s,%s)", QUESTIONS)
    cur.executemany(
        "INSERT INTO dim_claim (claim_id, question_code, option_code, claim_name_zh,"
        " claim_type, evidence_rule, evidence_program, is_required)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,true)", CLAIMS)

    cur.executemany("INSERT INTO dim_document VALUES (%s,%s,%s,%s,%s,%s,%s)", all_docs)
    cur.executemany("INSERT INTO fact_policy VALUES (%s,%s,%s,%s,%s)", POLICY_ROWS)

    cur.executemany(
        "INSERT INTO fact_evidence_link (link_id, claim_id, document_id, page_no, site_id)"
        " VALUES (%s,%s,%s,%s,%s)",
        [(i + 1, c, d, p, s) for i, (c, d, p, s) in enumerate(links)])

    cur.executemany("INSERT INTO fact_training VALUES (%s,%s,%s,%s)", TRAINING)
    cur.executemany("INSERT INTO fact_health_checkup VALUES (%s,%s,%s,%s)", CHECKUPS)
    cur.executemany("INSERT INTO fact_kpi VALUES (%s,%s,%s,%s,%s,%s)", KPIS)

    cur.execute(DDL_BUDGET)
    cur.execute("INSERT INTO dim_assessment_budget VALUES (%s,%s,%s,%s,%s,%s,%s)",
                ("ESA-2026-LAB", DOC_CAP, POLICY_VALIDITY_YEARS, REPORT_VALIDITY_YEARS, AS_OF,
                 QUESTIONNAIRE_QUESTIONS, QUESTIONNAIRE_THEMES))

    cur.execute(VIEW)
    for stmt in [s.strip() for s in VIEWS.split(";") if s.strip()]:
        cur.execute(stmt)
    conn.commit()

    print("\n  表行数：")
    for t in ["dim_company", "dim_site", "dim_workforce", "dim_theme", "dim_question",
              "dim_claim", "dim_document", "dim_program", "fact_policy",
              "fact_evidence_link", "fact_training", "fact_health_checkup", "fact_kpi"]:
        cur.execute(f"SELECT count(*) FROM {t}")
        print(f"    {t:22} {cur.fetchone()[0]:>5}")

    rc = 0
    if args.verify and truth:
        print("\n══ 对着 truth.json 校 ══")
        bad = verify(cur, truth)
        if bad:
            print(f"\n  ❌ {len(bad)} 条不符：{bad}")
            rc = 1
        else:
            print("\n  ✅ 全绿：数据与 truth.json 逐条一致")

    cur.close()
    conn.close()
    return rc


if __name__ == "__main__":
    sys.exit(main())
