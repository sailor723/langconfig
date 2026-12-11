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
    # G 的 8 条主张**是建了的**（见 CLAIMS），但不计入本次计分总体：
    # 文书配额 55/55 已被 S 用完，一份治理文书都提交不了。所以 is_in_scope 仍是 False，
    # 而每条 G 主张带 is_required=false —— 「建模了」与「评了」是两件事，别混。
    ("T_ETH", "Ethics", "Low", "G 已建模 8 条主张，因文书配额耗尽未计入计分总体", False, "G", "治理"),
]

# 第五列 = 该题的可计分主张数。FBP100xs: 3 行选项 − 1 逃生行 = 2；
# FB330xs: 8 行选项 − 「Other actions」−「No actions yet」= 6。与 LAB 三题同一把尺子。
QUESTIONS = [
    ("LAB100xs", "T_LAB", "Labor & Human Rights Policies", "High", 4),
    ("LAB313xs", "T_LAB", "Labor & Human Rights Measures", "High", 12),
    ("LAB600xs", "T_LAB", "Labor & Human Rights Reporting", "Medium", 4),
    ("FBP100xs", "T_ETH", "Ethics Policies", "High", 2),
    ("FB330xs",  "T_ETH", "Ethics Measures", "High", 6),
]

# claim_id, question, option_code, 名称, 类型, 证据规则, 证据program, 是否计入计分总体
#
# 第八列 `is_required` 的含义只有一个：**这条主张是否进入本次评估的计分总体**。
# 它是所有率的固定分母的那张单子（requiredClaims = count WHERE is_required）。
# 题目本身是不是必答，不是这一列的事——那是问卷的事。
CLAIMS = [
    ("lab100_health_safety",          "LAB100xs", "LAB100#opt-01", "员工健康与安全政策",   "policy", "page_locator",              None, True),
    ("lab100_working_conditions",     "LAB100xs", "LAB100#opt-02", "工作条件政策",         "policy", "page_locator",              None, True),
    ("lab100_career_training",        "LAB100xs", "LAB100#opt-03", "职业发展与培训政策",   "policy", "page_locator",              None, True),
    ("lab100_dei",                    "LAB100xs", "LAB100#opt-04", "多元平等包容政策",     "policy", "page_locator",              None, True),
    ("lab313_health_care_coverage",   "LAB313xs", "LAB313#opt-01", "员工医疗保险覆盖",     "action", "page_locator",              None, True),
    ("lab313_flexible_work",          "LAB313xs", "LAB313#opt-02", "弹性工作安排",         "action", "page_locator",              None, True),
    ("lab313_overtime_comp",          "LAB313xs", "LAB313#opt-03", "超时工作补偿",         "action", "page_locator",              None, True),
    ("lab313_family_friendly",        "LAB313xs", "LAB313#opt-04", "家庭友好计划",         "action", "page_locator",              None, True),
    ("lab313_skills_training",        "LAB313xs", "LAB313#opt-05", "技能发展培训",         "action", "complete_training_record",  "SKILL_TRAINING", True),
    ("lab313_performance_review",     "LAB313xs", "LAB313#opt-06", "定期个人绩效评估",     "action", "page_locator",              None, True),
    ("lab313_hs_risk_assessment",     "LAB313xs", "LAB313#opt-07", "职业健康安全风险评估", "action", "complete_risk_assessment",  "HS_RISK_ASSESSMENT", True),
    ("lab313_hs_training",            "LAB313xs", "LAB313#opt-08", "全员健康安全培训",     "action", "page_locator",              "HS_TRAINING", True),
    ("lab313_health_checkup",         "LAB313xs", "LAB313#opt-09", "定期职业健康体检",     "action", "page_locator",              "HEALTH_CHECKUP", True),
    ("lab313_emergency_plan",         "LAB313xs", "LAB313#opt-10", "健康安全应急预案",     "action", "page_locator",              "EMERGENCY_DRILL", True),
    ("lab313_dei_training",           "LAB313xs", "LAB313#opt-11", "DE&I 意识培训",        "action", "page_locator",              "DEI_TRAINING", True),
    ("lab313_minority_inclusion",     "LAB313xs", "LAB313#opt-12", "少数群体包容行动",     "action", "page_locator",              None, True),
    ("lab600_hs_kpi",                 "LAB600xs", "LAB600#opt-01", "H&S KPI 披露",         "kpi",    "measured_kpi",              None, True),
    ("lab600_working_conditions_kpi", "LAB600xs", "LAB600#opt-02", "工作条件 KPI 披露",    "kpi",    "measured_kpi",              None, True),
    ("lab600_career_training_kpi",    "LAB600xs", "LAB600#opt-03", "培训 KPI 披露",        "kpi",    "measured_kpi",              None, True),
    ("lab600_dei_kpi",                "LAB600xs", "LAB600#opt-04", "DE&I KPI 披露",        "kpi",    "measured_kpi",              None, True),

    # ── G：8 条主张建了，但**全部不计入计分总体**（is_required=false）。 ──
    # 两题都混装「反腐败」与「信息安全」两个小议题，`option_code` 是唯一的切分依据
    # （它同时是 ontology 的 :source 锚点，所以过滤条件与来源是同一个字符串）。
    # 证据规则按原文取：政策与程序 = page_locator；两条培训要求「培训执行证据」=
    # complete_training_record，但对应的程序还没有课程名与课时，所以规则天然不可满足。
    # 两条举报程序原文要求「三项齐备」（保密承诺 / 不报复承诺 / 专用渠道），
    # 白名单里没有这条规则 —— 按名记录为 page_locator 并在注记里声明该缺口，
    # **不为它造一个代理数**。
    ("fbp100_corruption",   "FBP100xs", "FBP100#opt-01", "反腐败政策",         "policy", "page_locator",              None, False),
    ("fbp100_info_mgmt",    "FBP100xs", "FBP100#opt-02", "负责任信息管理政策", "policy", "page_locator",              None, False),
    ("fb330_sensitive_approval", "FB330xs", "FB330#opt-01", "敏感交易专用审批程序", "action", "page_locator",            None, False),
    ("fb330_corruption_training", "FB330xs", "FB330#opt-02", "反腐败意识培训",       "action", "complete_training_record", "ETHICS_TRAINING", False),
    ("fb330_corruption_whistle",  "FB330xs", "FB330#opt-03", "腐败举报渠道",         "action", "page_locator",            None, False),
    ("fb330_third_party_data",    "FB330xs", "FB330#opt-04", "第三方数据保护措施",   "action", "page_locator",            None, False),
    ("fb330_infosec_training",    "FB330xs", "FB330#opt-05", "信息安全意识培训",     "action", "complete_training_record", "INFOSEC_TRAINING", False),
    ("fb330_infosec_whistle",     "FB330xs", "FB330#opt-06", "信息安全举报渠道",     "action", "page_locator",            None, False),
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
    # G 的两项培训要求：**只有「要求」，没有任何台账要素**（无课程名、无课时、
    # 无定期复查、无改进计划）。这不是造了假数据，是把「要求登记在册、执行无据可查」
    # 这件事如实落成两行；complete_training_record 因此天然不可满足。
    ("ETHICS_TRAINING",    "反腐败意识培训",   None,                  None, False, False),
    ("INFOSEC_TRAINING",   "信息安全意识培训", None,                  None, False, False),
]

TRAINING = [
    ("HS_TRAINING",    "S1", "employee",   60),
    ("HS_TRAINING",    "S2", "employee",  140),   # 承包商无记录 → P6
    ("SKILL_TRAINING", "S1", "employee",   24),
    ("DEI_TRAINING",   "S1", "employee",   60),
    ("DEI_TRAINING",   "S2", "employee",  140),
]

CHECKUPS = [("S1", "employee", 2026, 40)]   # P4：只覆盖 40 人

# (claim_id, 名称, 期间, 目标, 实测, 是否实测, 方向, 标准码)
KPIS = [
    ("lab600_hs_kpi",                 "LTIFR（百万工时损工事故率）", "2026", 2.50, 3.10, True,
     "越低越好", "hs_ltifr"),
    ("lab600_working_conditions_kpi", "员工满意度（%）",           "2026", 75.00, 71.00, True,
     "越高越好", "wc_satisfaction"),
    ("lab600_career_training_kpi",    "人均培训小时",              "2027", 20.00, None, False,   # P8
     "越高越好", "ct_training_hours"),
]

# KPI 的月度序列（2027-01 … 2027-12）。**终点要与 fact_kpi 的实测值一致**，否则同一个数
# 在「最新一期」与「月度序列末月」会打架（cream 的 L21 就是这类错）。
# LTIFR 越低越好：从 4.20 一路降到 3.10；满意度越高越好：从 64 升到 71；人均培训小时从头到尾没测。
KPI_MONTHS = [
    ("lab600_hs_kpi", 4.20, 4.05, 3.90, 3.72, 3.55, 3.41, 3.30, 3.24, 3.19, 3.16, 3.12, 3.10),
    ("lab600_working_conditions_kpi", 64.0, 65.0, 66.0, 67.5, 68.0, 69.0, 69.5, 70.0, 70.5, 71.0, 71.0, 71.0),
    ("lab600_career_training_kpi", None, None, None, None, None, None, None, None, None, None, None, None),
]

# 改进建议：每条挂一个 rdfs 指标（moves_metric），并写清「拿什么证据复核」。
KPI_ACTIONS = [
    ("A1", "hs_ltifr", "把厂区高处作业的工装检查并入日常点检（事故集中在厂区）",
     "LTIFR 月度实测", "目标：年底前回到 2.50 以下", "点检记录按月留痕 + 事故台账", "EHS 负责人", "2027-06"),
    ("A2", "hs_trained", "对承包商补 H&S 培训（承包商人头全数为零）",
     "培训覆盖率（含承包商）", "目标：承包商受训人数从零到全覆盖", "培训签到表（含课程名与课时）", "HR + EHS", "2027-03"),
    ("A3", "wc_satisfaction", "把加班补偿与弹性工作写进厂区制度并公示",
     "员工满意度", "目标：满意度回到 75 以上", "制度文件 + 满意度调查报告", "HR 负责人", "2027-09"),
    ("A4", "ct_training_hours", "补齐培训台账的人均小时实测值（现在只有目标）",
     "人均培训小时实测值", "目标：从「未实测」变成「已实测」", "培训记录含课时与参加人", "HR 培训专员", "2027-01"),
]

# KPI 标准登记（逐条带出处）。11 条来自问卷 LAB600 的四段 Document guidelines + 我们补的 LTIFR。
# data_state 三态：可算（库里有行、能直接算）/ 可加（数据在，声明还没写）/ 缺数据（缺列，要 HR/EHS 补）。
KPI_STANDARDS = [
    ("hs_ltifr", "LTIFR（百万工时损工事故率）", "健康与安全",
     "公司目标", "内部目标（问卷未点名此指标，是我们补的）", "max", 2.50, "公司目标（2026）",
     "可算", "fact_kpi.measured_value", "问卷 LAB600 只要求「在报 H&S KPI」，具体报哪个由企业定"),
    ("hs_trained", "受训人数（H&S）", "健康与安全",
     "EcoVadis", "LAB600 · Employee Health & Safety（such as number of employees trained on health and safety issues）",
     "none", None, "无数值门槛", "可算", "fact_training + dim_workforce",
     "评分看「有没有在报」，不设合格值；本库已由 :trainingCoverage 等指标算出"),
    ("hs_absenteeism", "缺席率", "健康与安全",
     "EcoVadis", "LAB600 · Employee Health & Safety（such as absenteeism rate）", "none", None, "无数值门槛",
     "缺数据", "缺「考勤/出勤天数」列，需 HR 考勤系统", "缺席率要「缺勤工时 ÷ 应出勤工时」，本库两列都没有"),
    ("hs_risk_assess", "H&S 风险评估次数", "健康与安全",
     "EcoVadis", "LAB600 · Employee Health & Safety（number of employee health and safety risk assessments conducted）",
     "none", None, "无数值门槛", "缺数据", "dim_program 只有「有没有定期复核/纠正计划」，没有「次数」",
     "数「做了几次」需要 EHS 台账；现在只能判「有没有」"),
    ("hs_checkup", "体检覆盖人数", "健康与安全",
     "EcoVadis", "LAB600 · Employee Health & Safety（needs KPIs；体检为评分表 LAB313 指定行动）", "none", None,
     "无数值门槛", "可算", "fact_health_checkup（已由 :healthCheckupCoverage 算出）",
     "本库只覆盖 40 人 → 覆盖率 15.38%，是病理 P4"),
    ("wc_satisfaction", "员工满意度率", "工作条件",
     "EcoVadis", "LAB600 · Working Conditions（such as employees satisfaction rate）", "min", 75.00, "公司目标（2026）",
     "可算", "fact_kpi.measured_value", "实测 71% < 目标 75%"),
    ("wc_healthcare", "healthcare 覆盖人数", "工作条件",
     "EcoVadis", "LAB600 · Working Conditions（number of employees covered with healthcare）", "none", None, "无数值门槛",
     "缺数据", "缺「福利/医保参保」表，需 HR 福利系统", ""),
    ("ct_training_hours", "人均培训小时", "职业发展与培训",
     "EcoVadis", "LAB600 · Career Management & Training（needs KPIs；人均小时为常见口径）", "min", 20.00, "公司目标（2027）",
     "可算", "fact_kpi（只有目标，无实测 → 判定为未实测）", "病理 P8：只写目标不写实测值，评分表不给分"),
    ("ct_skills_training_count", "技能培训次数", "职业发展与培训",
     "EcoVadis", "LAB600 · Career Management & Training（number of skills trainings provided）", "none", None, "无数值门槛",
     "缺数据", "dim_program 有课程名与课时，没有「场次/次数」列", ""),
    ("ct_development_plans", "有个人发展计划的人数", "职业发展与培训",
     "EcoVadis", "LAB600 · Career Management & Training（number of employees with personal development plans）",
     "none", None, "无数值门槛", "缺数据", "缺「个人发展计划」表，需 HR 人才系统", ""),
    ("ct_internal_mobility", "内部流动案例数", "职业发展与培训",
     "EcoVadis", "LAB600 · Career Management & Training（number of internal mobility cases）", "none", None,
     "无数值门槛", "缺数据", "缺「内部调动/晋升」事件表", ""),
    ("dei_trained", "受训人数（反歧视 / DE&I）", "多元平等包容",
     "EcoVadis", "LAB600 · Diversity, Equity & Inclusion（number of employees trained on prevention of discrimination and harassment or on promotion of DE&I）",
     "none", None, "无数值门槛", "可算", "fact_training（program_code='DEI_TRAINING'）经 :trainedOnDEI 算出",
     "本轮已把「可加」补成「可算」：补一条声明，比向 HR 要新报表便宜得多"),
    ("dei_female_share", "女性员工占比", "多元平等包容",
     "EcoVadis", "LAB600 · Diversity, Equity & Inclusion（percentage of female employees）", "none", None,
     "无数值门槛", "缺数据", "dim_workforce 只有 headcount，没有性别列", "占比算不出来是因为没有分子分母，不是不会算"),
]


# 两张 KPI 表在插入数据之前建（VIEWS 串在插入之后才执行，放那里会 UndefinedTable）
DDL_KPI = """
-- KPI 的月度序列：一行 = 一个 KPI 主张一个月。**目标按月摊、实测按月给**，
-- 这样「下个月拿同一套指标复查」才有第二个月可比，而不是每次都只看一个快照。
CREATE TABLE fact_kpi_month (
  claim_id       text NOT NULL REFERENCES dim_claim(claim_id),
  month_id       date NOT NULL,
  target_value   numeric(12,2) NOT NULL,
  measured_value numeric(12,2) NULL,
  PRIMARY KEY (claim_id, month_id)
);

-- 改进建议：一行 = 一条能推动某个 KPI 的动作。**每条必须挂一个指标**（kpi_code），
-- 否则「加强管理」这种话无法在下次复查时被证伪。
CREATE TABLE dim_kpi_action (
  action_id      text PRIMARY KEY,
  kpi_code       text NOT NULL REFERENCES dim_kpi_standard(kpi_code),
  action_zh      text NOT NULL,
  moves_metric   text NOT NULL,
  expected_zh    text NOT NULL,
  evidence_zh    text NOT NULL,
  owner_role     text NOT NULL,
  due_zh         text NOT NULL
);
"""


# KPI 标准登记表在 fact_kpi **之前**建（fact_kpi.kpi_code 有外键指向它）
DDL_STANDARDS = """
CREATE TABLE dim_kpi_standard (

  kpi_code        text PRIMARY KEY,
  kpi_name_zh     text NOT NULL,
  theme_zh        text NOT NULL,
  standard_body   text NOT NULL,
  standard_ref    text NOT NULL,
  threshold_kind  text NOT NULL CHECK (threshold_kind IN ('min','max','none')),
  threshold_value numeric(12,4) NULL,
  basis_zh        text NOT NULL,
  data_state_zh   text NOT NULL CHECK (data_state_zh IN ('可算','可加','缺数据')),
  data_source_zh  text NOT NULL,
  note_zh         text
);
"""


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
  workforce_label_zh text NOT NULL,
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
  -- 显示键物化：看板上写「LAB313xs · 劳工与人权措施」；题目原文（英文）只留在 question_name_zh。
  question_display   text NOT NULL,
  indicator_impact   text NOT NULL CHECK (indicator_impact IN ('High','Medium','Low')),
  creditable_claims  integer NOT NULL
);

CREATE TABLE dim_claim (
  claim_id         text PRIMARY KEY,
  question_code    text NOT NULL REFERENCES dim_question(question_code),
  option_code      text NOT NULL UNIQUE,
  claim_name_zh    text NOT NULL,
  claim_type       text NOT NULL CHECK (claim_type IN ('policy','action','kpi')),
  -- 显示键物化：policy / action / kpi 是码值，看板与报告上写的是「政策 / 行动 / KPI 披露」。
  claim_type_zh    text NOT NULL,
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
  -- 方向：'越低越好'（事故率）/ '越高越好'（满意度、培训小时）。没有这一列就算不出「差距是正是负」，
  -- 而缺失不许默认为 0：NULL 表示「还没定方向」，不是「越高越好」。
  direction_zh   text NULL CHECK (direction_zh IN ('越高越好','越低越好')),
  -- 这条 KPI 依据哪条标准（→ dim_kpi_standard）。可空：没有登记标准的 KPI 不许假装有。
  kpi_code       text NULL REFERENCES dim_kpi_standard(kpi_code),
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
  -- is_required：本视图的口径**只有一个**——本次评估的计分总体。G 的 8 条主张建了但不计分，
  -- 不加这一句它们会悄悄挤进分母（8 格变 12 格、4 项变 6 项），而看板上一个数都看不出来。
  AND c.is_required
  AND EXISTS (SELECT 1 FROM fact_evidence_link el2
              JOIN dim_document d2 ON d2.document_id = el2.document_id
              WHERE el2.claim_id = c.claim_id AND el2.page_no IS NOT NULL
                AND d2.is_published AND d2.issued_on >= DATE '2018-12-09')
  -- 门槛是 **OR**，不是只认定性目标：题干写 "qualitative objectives AND quantitative
  -- targets"，但两段 Document guidelines 都写 "can include either qualitative objectives
  -- or quantitatve targets **or both**"——原文把 and 界定成「至少一类」。只卡 has_objectives
  -- 比原文更严，会把「只写了定量指标、没写定性目标」的政策错判为无承诺。当前数据里没有这样的
  -- 行（career_training 是 f/f、working_conditions 是 t/f），所以改成 OR 一条数字都不变。
  AND EXISTS (SELECT 1 FROM fact_policy fp
              WHERE fp.claim_id = c.claim_id
                AND (fp.has_objectives OR fp.has_quant_target));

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
WHERE c.claim_type = 'policy' AND c.is_required;

-- 政策主题：一条政策一行（4 行）。有了它，「政策有几项」才是可编译的数——
-- 没有这张表，简介里说「四项政策 × 两个站点」时，那个「四」只能是手打的中文数字。
CREATE VIEW v_policy_topic AS
SELECT DISTINCT c.claim_id, c.claim_name_zh AS topic_zh
FROM dim_claim c
WHERE c.claim_type = 'policy' AND c.is_required;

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
       -- 显示键物化：'employee' / 'contractor' 是码值，报告与看板上要出现的是中文员别。
       CASE w.workforce_type WHEN 'employee' THEN '员工' ELSE '承包商' END AS workforce_label_zh,
       COALESCE(sum(t.trained_count), 0) AS trained_count,
       sum(w.headcount) AS headcount
FROM (SELECT DISTINCT p.program_code, p.program_name_zh
      FROM dim_program p
      -- 只收「计分总体里的主张所引用的程序」。G 的两项培训要求也登记在 dim_program，
      -- 但它们的主张 is_required=false，不该混进这张 S 侧的培训矩阵：
      -- 矩阵回答的是「本评估范围内的程序，谁受训、谁没受训」，不是「公司登记过几个程序」。
      WHERE EXISTS (SELECT 1 FROM dim_claim c
                    WHERE c.evidence_program = p.program_code AND c.is_required)) p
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
       q.question_display,
       c.claim_type,
       c.claim_type_zh,
       CASE WHEN v.credit_rule_satisfied THEN 'credited' ELSE 'not_credited' END AS outcome,
       -- 显示键物化：'credited' / 'not_credited' 是码值，图上要写「已得分 / 未得分」。
       CASE WHEN v.credit_rule_satisfied THEN '已得分' ELSE '未得分' END AS outcome_zh
FROM dim_claim c
JOIN v_claim_status v USING (claim_id)
JOIN dim_question q ON q.question_code = c.question_code
WHERE c.is_required;

-- 治理（G）八条主张的逐条台账。**这一张视图解决的是「小议题」这个维度**：
-- 问卷的两道 G 题各自混装「反腐败」与「信息安全」两个小议题（FBP100 的 opt-01 是腐败、
-- opt-02 是负责任信息管理；FB330 的 opt-01/02/03 是反腐败、opt-04/05/06 是信息安全），
-- 而 dim_claim 没有 sub-issue 列。切分依据只能是 option_code —— 它同时是 ontology 的
-- :source 锚点，所以「过滤条件」和「来源」是同一个字符串，可以逐字复核。
-- 本视图同时把「有没有证据」算成一列，于是「8 条主张、0 条有证据」是一个可编译的数。
CREATE VIEW v_gov_claim_review AS
SELECT c.claim_id,
       c.question_code,
       c.option_code,
       c.claim_name_zh,
       c.claim_type,
       c.is_required,
       CASE
         WHEN c.option_code IN ('FBP100#opt-01', 'FB330#opt-01',
                                'FB330#opt-02', 'FB330#opt-03') THEN '反腐败'
         ELSE '信息安全'
       END AS issue_zh,
       CASE
         WHEN EXISTS (SELECT 1 FROM fact_evidence_link el
                      JOIN dim_document d ON d.document_id = el.document_id
                      WHERE el.claim_id = c.claim_id AND el.page_no IS NOT NULL
                        AND d.is_published) THEN '有证据'
         ELSE '无证据'
       END AS evidence_status_zh
FROM dim_claim c
WHERE c.question_code IN ('FBP100xs', 'FB330xs');

-- 月度判定视图：状态 / 归一化差距 / 达成分，按月给（口径与 v_kpi_status 同源）
CREATE VIEW v_kpi_month AS
SELECT m.claim_id,
       m.month_id,
       to_char(m.month_id, 'YYYY-MM') AS month_label,
       k.kpi_name_zh,
       k.direction_zh,
       k.kpi_code,
       m.target_value,
       m.measured_value,
       CASE WHEN m.measured_value IS NULL THEN '未实测'
            WHEN k.direction_zh = '越低越好'
                 THEN CASE WHEN m.measured_value <= m.target_value THEN '已达标' ELSE '未达标' END
            ELSE CASE WHEN m.measured_value >= m.target_value THEN '已达标' ELSE '未达标' END
       END AS status_zh,
       CASE WHEN m.measured_value IS NULL THEN NULL
            WHEN k.direction_zh = '越低越好' THEN m.measured_value - m.target_value
            ELSE m.target_value - m.measured_value
       END AS gap_to_target,
       -- 达成分（0–100，封顶）：**跨 KPI 唯一可比的量**。事故率与满意度的原始值量级差三十倍，
       -- 换成「离达标还有多远」的百分比之后，两条线才能画在同一根轴上。
       CASE WHEN m.measured_value IS NULL OR m.measured_value = 0 THEN NULL
            WHEN k.direction_zh = '越低越好'
                 THEN LEAST(100, m.target_value * 100.0 / m.measured_value)
            ELSE LEAST(100, m.measured_value * 100.0 / m.target_value)
       END AS score
FROM fact_kpi_month m
JOIN fact_kpi k USING (claim_id);

-- KPI 的判定视图：一行 = 一个主张一个期间，带三列派生值。
-- 为什么在视图里算而不在指标里算：
--   · 「状态」要按方向分三档（已达标 / 未达标 / 未实测），而指标层只能聚合列，不能凭空造列；
--   · 「归一化差距」与「达成分」是同一批输入的两个派生量，放在一处算，两条口径就不会漂。
CREATE VIEW v_kpi_status AS
SELECT k.claim_id,
       k.kpi_name_zh,
       k.period,
       k.target_value,
       k.measured_value,
       k.direction_zh,
       k.kpi_code,
       s.theme_zh,
       s.standard_body,
       s.standard_ref,
       s.threshold_kind,
       s.threshold_value,
       s.basis_zh,
       s.data_state_zh,
       -- 状态三档，互斥且穷尽。未实测单独一档：它既不是达标也不是不达标。
       CASE WHEN k.measured_value IS NULL THEN '未实测'
            WHEN k.direction_zh IS NULL THEN '未定方向'
            WHEN k.direction_zh = '越低越好'
                 THEN CASE WHEN k.measured_value <= k.target_value THEN '已达标' ELSE '未达标' END
            ELSE CASE WHEN k.measured_value >= k.target_value THEN '已达标' ELSE '未达标' END
       END AS status_zh,
       -- 方向归一化差距：正数 = 离达标还差多少；NULL = 算不出来（没实测）
       CASE WHEN k.measured_value IS NULL OR k.target_value IS NULL THEN NULL
            WHEN k.direction_zh = '越低越好' THEN k.measured_value - k.target_value
            ELSE k.target_value - k.measured_value
       END AS gap_to_target,
       -- 达成分：实际 ÷ 目标（越低越好的取倒数），封顶 100
       CASE WHEN k.measured_value IS NULL OR k.target_value IS NULL OR k.measured_value = 0 THEN NULL
            WHEN k.direction_zh = '越低越好'
                 THEN LEAST(100, k.target_value * 100.0 / k.measured_value)
            ELSE LEAST(100, k.measured_value * 100.0 / k.target_value)
       END AS score
FROM fact_kpi k
LEFT JOIN dim_kpi_standard s USING (kpi_code);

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
                  WHERE fp.claim_id = c.claim_id
                    AND (fp.has_objectives OR fp.has_quant_target))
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
    cur.execute(DDL_STANDARDS)      # 先于 fact_kpi（外键）
    cur.executemany(
        "INSERT INTO dim_kpi_standard (kpi_code, kpi_name_zh, theme_zh, standard_body, standard_ref,"
        " threshold_kind, threshold_value, basis_zh, data_state_zh, data_source_zh, note_zh)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", KPI_STANDARDS)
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
        cur.execute("INSERT INTO dim_workforce VALUES (%s,%s,%s,%s)",
                    (site_id, "employee", emp, "员工"))
        cur.execute("INSERT INTO dim_workforce VALUES (%s,%s,%s,%s)",
                    (site_id, "contractor", con, "承包商"))

    cur.executemany("INSERT INTO dim_theme VALUES (%s,%s,%s,%s,%s,%s,%s)", THEMES)
    _Q_ZH = {"LAB100xs": "劳工与人权政策", "LAB313xs": "劳工与人权措施",
             "LAB600xs": "劳工与人权披露", "FBP100xs": "商业道德政策", "FB330xs": "商业道德措施"}
    cur.executemany(
        "INSERT INTO dim_question (question_code, theme_id, question_name_zh, question_display,"
        " indicator_impact, creditable_claims) VALUES (%s,%s,%s,%s,%s,%s)",
        [(q[0], q[1], q[2], f"{q[0]} · {_Q_ZH.get(q[0], q[2])}", q[3], q[4]) for q in QUESTIONS])
    _TYPE_ZH = {"policy": "政策", "action": "行动", "kpi": "KPI 披露"}
    cur.executemany(
        "INSERT INTO dim_claim (claim_id, question_code, option_code, claim_name_zh,"
        " claim_type, claim_type_zh, evidence_rule, evidence_program, is_required)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        [(c[0], c[1], c[2], c[3], c[4], _TYPE_ZH[c[4]], c[5], c[6], c[7]) for c in CLAIMS])

    cur.executemany("INSERT INTO dim_document VALUES (%s,%s,%s,%s,%s,%s,%s)", all_docs)
    cur.executemany("INSERT INTO fact_policy VALUES (%s,%s,%s,%s,%s)", POLICY_ROWS)

    cur.executemany(
        "INSERT INTO fact_evidence_link (link_id, claim_id, document_id, page_no, site_id)"
        " VALUES (%s,%s,%s,%s,%s)",
        [(i + 1, c, d, p, s) for i, (c, d, p, s) in enumerate(links)])

    cur.executemany("INSERT INTO fact_training VALUES (%s,%s,%s,%s)", TRAINING)
    cur.executemany("INSERT INTO fact_health_checkup VALUES (%s,%s,%s,%s)", CHECKUPS)
    cur.executemany(
        "INSERT INTO fact_kpi (claim_id, kpi_name_zh, period, target_value, measured_value,"
        " is_measured, direction_zh, kpi_code) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", KPIS)

    cur.execute(DDL_BUDGET)
    cur.execute("INSERT INTO dim_assessment_budget VALUES (%s,%s,%s,%s,%s,%s,%s)",
                ("ESA-2026-LAB", DOC_CAP, POLICY_VALIDITY_YEARS, REPORT_VALIDITY_YEARS, AS_OF,
                 QUESTIONNAIRE_QUESTIONS, QUESTIONNAIRE_THEMES))

    # KPI 月度序列 + 改进建议（先建表：v_kpi_month 在 VIEWS 里、插入在这之前）
    cur.execute(DDL_KPI)
    _months = [dt.date(2027, m, 1) for m in range(1, 13)]
    rows = []
    for claim, *vals in KPI_MONTHS:
        target = {"lab600_hs_kpi": 2.50, "lab600_working_conditions_kpi": 75.00,
                  "lab600_career_training_kpi": 20.00}[claim]
        for mon, v in zip(_months, vals):
            rows.append((claim, mon, target, v))
    cur.executemany("INSERT INTO fact_kpi_month VALUES (%s,%s,%s,%s)", rows)
    cur.executemany("INSERT INTO dim_kpi_action VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", KPI_ACTIONS)

    cur.execute(VIEW)
    for stmt in [s.strip() for s in VIEWS.split(";") if s.strip()]:
        cur.execute(stmt)

    # ── 项目 OS 层（同一家企业的项目经营视角；两个看板读同一个库） ──────────────
    for stmt in [s.strip() for s in DDL_OS.split(";") if s.strip()]:
        cur.execute(stmt)
    insert_os(cur)
    for stmt in [s.strip() for s in DDL_OS_VIEWS.split(";") if s.strip()]:
        cur.execute(stmt)
    conn.commit()

    print("\n  表行数：")
    for t in ["dim_company", "dim_site", "dim_workforce", "dim_theme", "dim_question",
              "dim_claim", "dim_document", "dim_program", "fact_policy",
              "fact_evidence_link", "fact_training", "fact_health_checkup", "fact_kpi"] \
            + OS_ROWCOUNT_TABLES:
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



# ═══════════════════════════════════════════════════════════════════════════════════════════════
# 项目 OS 层（cases/ESG Strategic OS-flow.html）
#
# 上半部这份库是**合规评估**（EcoVadis 20 个可得分主张）。这一段是同一家企业在同一段业务上
# 的**项目经营**视角：机会诊断 → 首期收敛 → 契约 → P0 切片 → 证据链 → 试点 → 影子计算 →
# 财务确认 → 价值验证 → 复盘决策。两个看板读同一个库：一页问「我们合规上得了几分」，
# 一页问「这个项目现在能不能继续，凭什么」。
#
# 节点、阶段、边、边界、红线**逐字来自那张流程图**（13 节点 / 6 阶段 / 15 条边 / 5 条边界 /
# 6 条红线）。图里没有的东西这里也不造：
#   · 图给了 OC 69/100 · Red · 暂缓立项 —— 那是一个判定，不是一个公式，所以存成判定行，
#     不假装知道它怎么算出来的（同 D8 的精神：宁可按名说不知道，不编权重）。
#   · 图说「退出红线：试点前先定阈值」但没有给阈值 —— 阈值这一列必须存在，否则「红线」只是
#     一句口号；所以每条红线带一列 `basis_zh`，把「文档声明的」与「mock 假设、试点前须由
#     Sponsor 签字的」分开，谁都不会把假设读成事实。
#   · 图说「预测 / 确认 / 已验证 分开呈现」—— 所以价值是三张分层的事实，不是一列加总；
#     没有的那一层不是 0，是一条「无此层 + 原因」的缺口行（缺失数据不默认为 0）。
# ═══════════════════════════════════════════════════════════════════════════════════════════════
AS_OF_OS = dt.date(2027, 9, 30)

OS_PHASES = [
    ("01", "战略与商业", 1),
    ("02", "产品与研发", 2),
    ("03", "数据与 AI",  3),
    ("04", "试点执行",   4),
    ("05", "确认与价值", 5),
    ("EX", "治理与决策", 6),
]

OS_SAMPLES = [
    ("A", "样本 A · 前道设备厂", "半导体智能装备", True),
    ("B", "样本 B · 后道封装厂", "半导体智能装备", True),
    ("C", "样本 C · 零部件厂",   "半导体智能装备", True),
]

# (node_id, label, sublabel, phase, order, owner_role) —— 子标签逐字取自流程图的副标题
OS_NODES = [
    ("opc",     "机会诊断",              "OC 69/100 · Red · 暂缓立项",        "01",  1, "战略负责人"),
    ("scope",   "首期收敛",              "项目经营 × ESG 价值 · 2–3 样本",    "01",  2, "项目总监"),
    ("onto",    "M01/M02 契约",          "本体 · 指标 · 公式 · 因子",         "02",  3, "数据架构师"),
    ("p0",      "P0 切片",               "X01–X09 · 双口径 · 证据链",         "02",  4, "交付负责人"),
    ("metric",  "指标与证据链",          "L1/L2/L3 · 版本 · 追溯",            "03",  5, "数据工程师"),
    ("agent",   "Agent 诊断",            "事实 / 假设 / 待核实",              "03",  6, "数据工程师"),
    ("pilot",   "试点立项 + Baseline",   "Sponsor · Owner · 涉密规则",        "04",  7, "项目总监"),
    ("shadow",  "数据治理 + 影子计算",   "编码映射 · 质量报告 · 对账",        "04",  8, "数据工程师"),
    ("improve", "改善行动",              "责任人 · 期限 · 证据",              "04",  9, "业务负责人"),
    ("approve", "财务审核 + 中心确认",   "毛利审批 · 差异桥接",               "05", 10, "财务 BP"),
    ("value",   "价值验证",              "预测 / 确认 / 已验证",              "05", 11, "项目总监"),
    ("dod",     "质量门禁 DoD",          "测试 · 审计 · 权限 · 版本",         "EX", 12, "质量负责人"),
    ("decide",  "复盘决策门",            "继续 / 调整 / 暂停 / 退出",         "EX", 13, "Sponsor"),
]

# (edge_id, from, to, label) —— 15 条有向边，逐字取自流程图
OS_EDGES = [
    ("e01", "opc",     "scope",   "收敛首期"),
    ("e02", "scope",   "onto",    "定契约"),
    ("e03", "onto",    "metric",  "指标口径"),
    ("e04", "onto",    "p0",      "按契约开发"),
    ("e05", "metric",  "p0",      "口径驱动"),
    ("e06", "p0",      "dod",     "门禁校验"),
    ("e07", "p0",      "pilot",   "P0 可试点"),
    ("e08", "pilot",   "shadow",  "数据就绪"),
    ("e09", "dod",     "pilot",   "DoD 通过"),
    ("e10", "shadow",  "agent",   "异常与假设"),
    ("e11", "shadow",  "approve", "提交确认"),
    ("e12", "agent",   "improve", "改善建议"),
    ("e13", "approve", "improve", "确认后行动"),
    ("e14", "improve", "value",   "前后对比"),
    ("e15", "value",   "decide",  "带证据决策"),
]

# 立项前置三项（图里写在「试点立项 + Baseline」的副标题上）
OS_PRECONDITIONS = [
    ("PC1", "pilot", "Sponsor 已指定（含预算否决权）", "已确认", "集团 CFO"),
    ("PC2", "pilot", "Owner 已指定（对结果负责，不是协调人）", "已确认", "运营副总"),
    ("PC3", "pilot", "涉密规则已定（薪酬、客户名单、报价）",   "已确认", "法务"),
]

# 节点状态：as_of 2027-09-30。01/02/03 走完，04 进行中，05 起步，EX 门禁已过一道
OS_NODE_STATE = [
    ("opc",     "已完成", 100.00, None,                                    AS_OF_OS),
    ("scope",   "已完成", 100.00, None,                                    AS_OF_OS),
    ("onto",    "已完成", 100.00, None,                                    AS_OF_OS),
    ("p0",      "已完成", 100.00, None,                                    AS_OF_OS),
    ("metric",  "已完成", 100.00, None,                                    AS_OF_OS),
    ("agent",   "已完成", 100.00, None,                                    AS_OF_OS),
    ("pilot",   "已完成", 100.00, None,                                    AS_OF_OS),
    ("shadow",  "进行中",  66.67, "样本 C 的工商登记与能耗口径尚未映射到客户主数据", AS_OF_OS),
    ("improve", "进行中",  40.00, "两条改善行动等责任人签字",               AS_OF_OS),
    ("approve", "进行中",  33.33, "样本 B 的毛利差异尚未解释，财务不批",     AS_OF_OS),
    ("value",   "进行中",  20.00, "已验证价值为零：中心确认未完成，不提前宣布", AS_OF_OS),
    ("dod",     "已完成", 100.00, None,                                    AS_OF_OS),
    ("decide",  "进行中",  25.00, "中期复盘已开一次（结论「调整」），终评门等价值验证", AS_OF_OS),
]

OS_GATES = [
    ("dod",    "质量门禁 DoD", "质量门禁", "dod"),
    ("decide", "复盘决策门",   "决策门",   "decide"),
]

# DoD 四项（图里副标题：测试 · 审计 · 权限 · 版本）
OS_GATE_CHECKS = [
    ("DC1", "dod", "测试：口径用例与回归通过",       "通过", "cases/口径回归-2027Q3"),
    ("DC2", "dod", "审计：取数留痕、可复现",         "通过", "审计留痕-2027Q3"),
    ("DC3", "dod", "权限：涉密字段按角色收敛",       "通过", "权限矩阵-v3"),
    ("DC4", "dod", "版本：指标与规则版本一致",       "通过", "版本清单-v2.1"),
]

# 复盘决策门：四选一，中期复盘选了「调整」
OS_DECISIONS = [
    ("继续", False, None,               None),
    ("调整", True,  dt.date(2027, 6, 30), "样本 C 的客户窗口未到，延后到下一期；A/B 按原计划推进"),
    ("暂停", False, None,               None),
    ("退出", False, None,               None),
]

# 双口径毛利：财务口径 vs 管理口径（收入类型 + 规则版本）
OS_GP_CALIBER = [
    ("A", "设备 + 服务（含质保金分摊）", "R-v2.1", 3120000.00, 3410000.00,
     "质保金按管理口径计入当期，财务口径递延", True),
    ("B", "设备 + 备件 + 服务",         "R-v2.1", 2880000.00, 3050000.00,
     "备件收入归类不一致，尚未解释", False),
    ("C", "设备 + 工装",                "R-v2.1", 1540000.00, 1545000.00,
     "工装按项目归集，两口径一致", True),
]

# 实际人工成本 vs 标准工时成本（费率版本）
OS_LABOR = [
    ("A", "RT-v3", 980000.00,  1040000.00),
    ("B", "RT-v3", 1260000.00, 1200000.00),
    ("C", "RT-v2", 640000.00,  650000.00),
]

# 价值三层：预测 / 确认 / 已验证。**没有的那层不写 0**，写进 os_value_gap。
OS_VALUES = [
    ("A", "预测", 1850000.00, "影子计算 + 基线外推"),
    ("A", "确认", 1720000.00, "财务 BP 审核通过"),
    ("B", "预测", 2340000.00, "影子计算 + 基线外推"),
    ("C", "预测", 1120000.00, "影子计算 + 基线外推"),
]

OS_VALUE_GAPS = [
    ("A", "已验证", "中心确认未完成：确认会排在下一期"),
    ("B", "确认",   "财务不批：毛利差异未解释（见双口径）"),
    ("B", "已验证", "前置未完成：确认价值尚未成立"),
    ("C", "确认",   "客户窗口未到：中期复盘已把样本 C 延后"),
    ("C", "已验证", "前置未完成：确认价值尚未成立"),
]

# P0 切片 X01–X09（图里写「X01–X09 · 双口径 · 证据链」）
OS_P0 = [
    ("X01", "收入（按收入类型分字段）",  "L1", True,  True),
    ("X02", "毛利（财务口径）",          "L2", True,  True),
    ("X03", "毛利（管理口径）",          "L2", True,  True),
    ("X04", "实际人工成本",              "L2", True,  True),
    ("X05", "标准工时成本（绑费率版本）", "L3", True,  True),
    ("X06", "客户与项目主数据",          "L1", True,  True),
    ("X07", "质量报告与对账结果",        "L2", True,  False),
    ("X08", "ESG 合规主张与证据",        "L2", True,  True),
    ("X09", "涉密字段与权限矩阵",        "L3", True,  True),
]

# 退出红线六条（图里六条的文字），阈值列必须存在否则「红线」只是口号
OS_REDLINES = [
    ("R1", "核心项目数据无法合法取得或形成可信映射", "不可映射字段占比 ≤ 2%", "max", 2.0000,
     0.8000,  "未触发", "数据架构师", "mock 假设阈值（试点前须 Sponsor 确认）"),
    ("R2", "关键指标无法与业务事实对账、差异不可解释", "未解释差异样本数 = 0", "max", 0.0000,
     1.0000,  "已触发", "财务 BP",   "mock 假设阈值（试点前须 Sponsor 确认）"),
    ("R3", "指标无法追溯来源 / 规则 / 版本",         "未追溯指标数 ≤ 0",    "max", 0.0000,
     1.0000,  "已触发", "数据工程师", "mock 假设阈值（试点前须 Sponsor 确认）"),
    ("R4", "涉密越权、个人薪酬泄露或未授权数据出域", "事件数 = 0",          "max", 0.0000,
     0.0000,  "未触发", "法务",       "mock 假设阈值（试点前须 Sponsor 确认）"),
    ("R5", "无人承担确认责任，Sponsor 无法推动",     "确认责任人空缺数 = 0", "max", 0.0000,
     0.0000,  "未触发", "集团 CFO",   "mock 假设阈值（试点前须 Sponsor 确认）"),
    ("R6", "用户不采用、改善不执行，投入超过可验证价值", "已验证价值 / 累计投入 ≥ 1.0", "min", 1.0000,
     0.0000,  "已触发", "项目总监",   "mock 假设阈值（试点前须 Sponsor 确认）"),
]

# 首期边界五条（图里 Out of Scope 五条，逐字）
OS_BOUNDARIES = [
    ("B1", "不做跨项目统一排名：样本未校准前不横向比优劣"),
    ("B2", "标准工时成本 ≠ 财务实际成本，AI 估算 ≠ 正式财务数据"),
    ("B3", "不自动覆盖已确认的预算、毛利、指标与计算结果"),
    ("B4", "不一次性接入全部 ERP/MES/HR/采购/EHS 系统"),
    ("B5", "Agent 不得未经授权确认财务、薪酬与对外披露数据"),
]

# 复制与付费路径（图里两条路径 + 四项付费构成）
OS_FEES = [
    ("CP1", "Xx 公司样板",             "复制路径", 1),
    ("CP2", "半导体智能装备行业包",     "复制路径", 2),
    ("CP3", "同类企业复制",             "复制路径", 3),
    ("PB1", "诊断试点",                 "付费构成", 1),
    ("PB2", "平台许可",                 "付费构成", 2),
    ("PB3", "实施集成",                 "付费构成", 3),
    ("PB4", "年度运营",                 "付费构成", 4),
]

# Agent 诊断的三分法（图里「事实 / 假设 / 待核实」）
OS_FINDINGS = [
    ("F1", "事实",   "样本 A 的收入可按收入类型分字段还原",       "M01 契约 + 收入主数据"),
    ("F2", "事实",   "财务口径与管理口径的毛利差异可桥接到收入类型", "差异桥接表"),
    ("F3", "假设",   "标准工时成本能代表该客户的实际人工投入",     "基于 RT-v3 费率表"),
    ("F4", "假设",   "样本 B 的备件收入归类与财务一致",            "待财务 BP 确认"),
    ("F5", "待核实", "样本 C 的工商登记口径与客户主数据能否一一对上", "工商登记 vs 客户主数据"),
    ("F6", "待核实", "能耗数据是否属于 ESG 边界内（当前不在 P0 切片）", "EHS 系统"),
]


# ─────────────────────────────────────────────────────────────── DDL（项目 OS 层）
DDL_OS = """
CREATE TABLE os_phase (
  phase_code   text PRIMARY KEY,
  phase_label  text NOT NULL,
  order_index  integer NOT NULL
);

CREATE TABLE os_sample (
  sample_id    text PRIMARY KEY,
  sample_name  text NOT NULL,
  industry_zh  text NOT NULL,
  in_scope     boolean NOT NULL
);

CREATE TABLE os_node (
  node_id       text PRIMARY KEY,
  node_label    text NOT NULL,
  node_sublabel text NOT NULL,
  phase_code    text NOT NULL REFERENCES os_phase(phase_code),
  order_index   integer NOT NULL,
  owner_role    text NOT NULL
);

CREATE TABLE os_edge (
  edge_id    text PRIMARY KEY,
  from_node  text NOT NULL REFERENCES os_node(node_id),
  to_node    text NOT NULL REFERENCES os_node(node_id),
  edge_label text NOT NULL
);

CREATE TABLE os_precondition (
  precondition_id text PRIMARY KEY,
  node_id         text NOT NULL REFERENCES os_node(node_id),
  label_zh        text NOT NULL,
  status_zh       text NOT NULL CHECK (status_zh IN ('已确认','待确认')),
  owner_role      text NOT NULL
);

CREATE TABLE os_node_state (
  node_id        text PRIMARY KEY REFERENCES os_node(node_id),
  status_zh      text NOT NULL CHECK (status_zh IN ('已完成','进行中','未开始','阻塞')),
  progress_pct   numeric(5,2) NOT NULL,
  blocked_reason text,
  as_of_date     date NOT NULL
);

CREATE TABLE os_gate (
  gate_id     text PRIMARY KEY,
  gate_label  text NOT NULL,
  gate_kind   text NOT NULL,
  blocks_node text NOT NULL REFERENCES os_node(node_id)
);

CREATE TABLE os_gate_check (
  check_id     text PRIMARY KEY,
  gate_id      text NOT NULL REFERENCES os_gate(gate_id),
  check_label  text NOT NULL,
  result_zh    text NOT NULL CHECK (result_zh IN ('通过','未过','未执行')),
  evidence_ref text
);

CREATE TABLE os_decision (
  outcome_zh   text PRIMARY KEY,
  is_chosen    boolean NOT NULL,
  decided_on   date,
  rationale_zh text
);

CREATE TABLE os_gp_caliber (
  sample_id       text PRIMARY KEY REFERENCES os_sample(sample_id),
  revenue_type_zh text NOT NULL,
  rule_version    text NOT NULL,
  finance_gp      numeric(14,2),
  mgmt_gp         numeric(14,2),
  diff_reason_zh  text,
  reconciled      boolean NOT NULL
);

CREATE TABLE os_labor_cost (
  sample_id           text PRIMARY KEY REFERENCES os_sample(sample_id),
  rate_version        text NOT NULL,
  actual_cost         numeric(14,2),
  standard_hours_cost numeric(14,2)
);

CREATE TABLE os_value (
  value_id     text PRIMARY KEY,
  sample_id    text NOT NULL REFERENCES os_sample(sample_id),
  value_tier   text NOT NULL CHECK (value_tier IN ('预测','确认','已验证')),
  amount_rmb   numeric(14,2) NOT NULL,
  caliber_zh   text NOT NULL,
  as_of_date   date NOT NULL
);

CREATE TABLE os_value_gap (
  gap_id       text PRIMARY KEY,
  sample_id    text NOT NULL REFERENCES os_sample(sample_id),
  value_tier   text NOT NULL CHECK (value_tier IN ('预测','确认','已验证')),
  gap_reason_zh text NOT NULL
);

CREATE TABLE os_p0_item (
  item_code   text PRIMARY KEY,
  item_label  text NOT NULL,
  level_zh    text NOT NULL CHECK (level_zh IN ('L1','L2','L3')),
  has_version boolean NOT NULL,
  has_trace   boolean NOT NULL
);

CREATE TABLE os_redline (
  redline_id      text PRIMARY KEY,
  label_zh        text NOT NULL,
  threshold_zh    text NOT NULL,
  threshold_kind  text NOT NULL CHECK (threshold_kind IN ('max','min')),
  threshold_value numeric(14,4) NOT NULL,
  observed_value  numeric(14,4) NOT NULL,
  status_zh       text NOT NULL CHECK (status_zh IN ('未触发','已触发')),
  owner_role      text NOT NULL,
  basis_zh        text NOT NULL
);

CREATE TABLE os_boundary (
  boundary_id text PRIMARY KEY,
  label_zh    text NOT NULL
);

CREATE TABLE os_fee (
  fee_id    text PRIMARY KEY,
  label_zh  text NOT NULL,
  kind_zh   text NOT NULL CHECK (kind_zh IN ('复制路径','付费构成')),
  order_index integer NOT NULL
);

CREATE TABLE os_agent_finding (
  finding_id   text PRIMARY KEY,
  kind_zh      text NOT NULL CHECK (kind_zh IN ('事实','假设','待核实')),
  statement_zh text NOT NULL,
  source_zh    text
);

CREATE TABLE dim_os_opportunity (
  opportunity_id text PRIMARY KEY,
  scope_zh       text NOT NULL,
  score          numeric(6,2) NOT NULL,
  max_score      numeric(6,2) NOT NULL,
  band_zh        text NOT NULL,
  verdict_zh     text NOT NULL,
  assessed_on    date NOT NULL
);
"""


DDL_OS_VIEWS = """
-- 节点进度：状态、进度、阻塞原因与责任人落在同一行（13 行）
CREATE VIEW v_os_node_progress AS
SELECT n.node_id,
       n.node_label,
       n.node_label || ' · ' || n.owner_role          AS node_display,
       n.node_sublabel,
       p.phase_code,
       p.phase_label || ' · ' || p.phase_code         AS phase_display,
       p.order_index                                  AS phase_order,
       n.order_index                                  AS node_order,
       s.status_zh,
       s.progress_pct,
       s.blocked_reason,
       s.as_of_date,
       n.owner_role
FROM os_node n
JOIN os_phase p      ON p.phase_code = n.phase_code
JOIN os_node_state s ON s.node_id = n.node_id;

-- 阶段 × 状态：给堆叠柱用。**六阶段 × 四状态的空格不补 0**——没有节点的格子不该出现。
CREATE VIEW v_os_phase_status AS
SELECT p.phase_label || ' · ' || p.phase_code AS phase_display,
       p.order_index                          AS phase_order,
       s.status_zh,
       count(*)                               AS n_nodes
FROM os_node n
JOIN os_phase p      ON p.phase_code = n.phase_code
JOIN os_node_state s ON s.node_id = n.node_id
GROUP BY 1, 2, 3;

-- 门禁检查：一道门一行检查，结果就是要看的那个数
CREATE VIEW v_os_gate_check AS
SELECT g.gate_label, g.gate_kind, c.check_label, c.result_zh, c.evidence_ref
FROM os_gate_check c
JOIN os_gate g ON g.gate_id = c.gate_id;

-- 双口径毛利：差异是**派生列**（管理 − 财务），不独立取整，见 lessons L22
CREATE VIEW v_os_gp_bridge AS
SELECT s.sample_name                              AS sample_display,
       g.revenue_type_zh,
       g.rule_version,
       g.finance_gp,
       g.mgmt_gp,
       g.mgmt_gp - g.finance_gp                   AS diff_amount,
       round(100 * (g.mgmt_gp - g.finance_gp) / NULLIF(g.finance_gp, 0), 2) AS diff_pct,
       g.reconciled,
       g.diff_reason_zh
FROM os_gp_caliber g
JOIN os_sample s ON s.sample_id = g.sample_id;

-- 实际 vs 标准工时：差额同样是派生列
CREATE VIEW v_os_labor AS
SELECT s.sample_name                    AS sample_display,
       l.rate_version,
       l.actual_cost,
       l.standard_hours_cost,
       l.actual_cost - l.standard_hours_cost AS diff_amount
FROM os_labor_cost l
JOIN os_sample s ON s.sample_id = l.sample_id;

-- 价值三层：**只出真实存在的那几层**；缺的那层去 v_os_value_gap 里找原因
CREATE VIEW v_os_value_tier AS
SELECT s.sample_name                AS sample_display,
       v.value_tier,
       sum(v.amount_rmb)            AS amount_rmb,
       count(*)                     AS n_records
FROM os_value v
JOIN os_sample s ON s.sample_id = v.sample_id
GROUP BY 1, 2;

-- 价值缺口：缺失的一层**带原因**出现，不是 0
CREATE VIEW v_os_value_gap AS
SELECT g.gap_id,
       s.sample_name                        AS sample_display,
       g.value_tier,
       g.value_tier || ' · 无此层'           AS gap_display,
       g.gap_reason_zh
FROM os_value_gap g
JOIN os_sample s ON s.sample_id = g.sample_id;

-- 证据链：X01–X09 × L1/L2/L3，两列布尔就是「有没有版本」「追不追得回去」
CREATE VIEW v_os_p0_chain AS
SELECT item_code,
       item_code || ' · ' || item_label     AS item_display,
       item_label,
       level_zh,
       has_version,
       has_trace
FROM os_p0_item;

-- 红线台账：阈值、实测、状态一行说清
CREATE VIEW v_os_redline AS
SELECT redline_id,
       redline_id || ' · ' || label_zh AS redline_display,
       label_zh, threshold_zh, threshold_kind, threshold_value,
       observed_value, status_zh, owner_role, basis_zh
FROM os_redline;

-- 机会诊断：一行判定
CREATE VIEW v_os_opportunity AS
SELECT opportunity_id,
       scope_zh,
       score,
       max_score,
       round(100 * score / NULLIF(max_score, 0), 2) AS score_pct,
       band_zh,
       verdict_zh,
       assessed_on
FROM dim_os_opportunity;

-- 立项前置：三项，已确认几项
CREATE VIEW v_os_precondition AS
SELECT precondition_id, node_id, label_zh, status_zh, owner_role
FROM os_precondition;

-- 复制路径与付费构成
CREATE VIEW v_os_fee AS
SELECT fee_id, label_zh, kind_zh, order_index FROM os_fee;
"""


OS_ROWCOUNT_TABLES = [
    "os_phase", "os_sample", "os_node", "os_edge", "os_precondition", "os_node_state",
    "os_gate", "os_gate_check", "os_decision", "os_gp_caliber", "os_labor_cost",
    "os_value", "os_value_gap", "os_p0_item", "os_redline", "os_boundary", "os_fee",
    "os_agent_finding", "dim_os_opportunity",
]


def insert_os(cur):
    """灌项目 OS 层。顺序按外键：phase → sample → node → 其余。"""
    cur.executemany("INSERT INTO os_phase VALUES (%s,%s,%s)", OS_PHASES)
    cur.executemany("INSERT INTO os_sample VALUES (%s,%s,%s,%s)", OS_SAMPLES)
    cur.executemany(
        "INSERT INTO os_node (node_id, node_label, node_sublabel, phase_code, order_index,"
        " owner_role) VALUES (%s,%s,%s,%s,%s,%s)", OS_NODES)
    cur.executemany("INSERT INTO os_edge VALUES (%s,%s,%s,%s)", OS_EDGES)
    cur.executemany("INSERT INTO os_precondition VALUES (%s,%s,%s,%s,%s)", OS_PRECONDITIONS)
    cur.executemany(
        "INSERT INTO os_node_state (node_id, status_zh, progress_pct, blocked_reason, as_of_date)"
        " VALUES (%s,%s,%s,%s,%s)", OS_NODE_STATE)
    cur.executemany("INSERT INTO os_gate VALUES (%s,%s,%s,%s)", OS_GATES)
    cur.executemany("INSERT INTO os_gate_check VALUES (%s,%s,%s,%s,%s)", OS_GATE_CHECKS)
    cur.executemany("INSERT INTO os_decision VALUES (%s,%s,%s,%s)", OS_DECISIONS)
    cur.executemany(
        "INSERT INTO os_gp_caliber (sample_id, revenue_type_zh, rule_version, finance_gp,"
        " mgmt_gp, diff_reason_zh, reconciled) VALUES (%s,%s,%s,%s,%s,%s,%s)", OS_GP_CALIBER)
    cur.executemany(
        "INSERT INTO os_labor_cost (sample_id, rate_version, actual_cost, standard_hours_cost)"
        " VALUES (%s,%s,%s,%s)", OS_LABOR)
    cur.executemany(
        "INSERT INTO os_value (value_id, sample_id, value_tier, amount_rmb, caliber_zh, as_of_date)"
        " VALUES (%s,%s,%s,%s,%s,%s)",
        [(f"V{i + 1:02d}", sid, tier, amt, cal, AS_OF_OS)
         for i, (sid, tier, amt, cal) in enumerate(OS_VALUES)])
    cur.executemany(
        "INSERT INTO os_value_gap (gap_id, sample_id, value_tier, gap_reason_zh)"
        " VALUES (%s,%s,%s,%s)",
        [(f"G{i + 1:02d}", sid, tier, reason)
         for i, (sid, tier, reason) in enumerate(OS_VALUE_GAPS)])
    cur.executemany("INSERT INTO os_p0_item VALUES (%s,%s,%s,%s,%s)", OS_P0)
    cur.executemany(
        "INSERT INTO os_redline (redline_id, label_zh, threshold_zh, threshold_kind,"
        " threshold_value, observed_value, status_zh, owner_role, basis_zh)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", OS_REDLINES)
    cur.executemany("INSERT INTO os_boundary VALUES (%s,%s)", OS_BOUNDARIES)
    cur.executemany("INSERT INTO os_fee VALUES (%s,%s,%s,%s)", OS_FEES)
    cur.executemany("INSERT INTO os_agent_finding VALUES (%s,%s,%s,%s)", OS_FINDINGS)
    cur.execute("INSERT INTO dim_os_opportunity VALUES (%s,%s,%s,%s,%s,%s,%s)",
                ("OC-2027-SEMI", "半导体智能装备 · ESG 战略 OS 首期",
                 69.00, 100.00, "Red", "暂缓立项", AS_OF_OS))

if __name__ == "__main__":
    sys.exit(main())
