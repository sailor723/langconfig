#!/usr/bin/env python3
"""Restructure esg_labor_v1/dashboard.json to follow `cases/ESG Strategic OS-flow.html`.

That document is not a style template — it is a **workflow + four design principles**. The
principles that bear on a dashboard, verbatim from its 要点与索引 block:

    首期边界（Out of Scope）      不做跨项目统一排名；不一次接入全部系统；Agent 不得未经授权确认
    双口径与价值分层              预测价值 / 确认价值 / 已验证价值分开呈现，不混为一谈
                                 缺失数据不默认为 0：返回不可计算/待确认及原因
    退出红线（试点前先定阈值）     关键指标无法与业务事实对账、差异不可解释；指标无法追溯来源

So the board is re-cut around those principles, instead of being cut around E / S / G only:

    ① 结论         S 类评了多少、通过了多少
    ② 政策逐项去向  流程：发文 → 承诺 → 时效 → 通过，以及每项政策各自的去向
    ③ 站点落地      政策 × 站点
    ④ 人员与培训    谁被覆盖了
    ⑤ 未评估与不可计算   缺失数据不默认为零（E / G / 三个按名拒绝）
    ⑥ 首期边界      Out of Scope，含「问卷几题、本版评几题」
    ⑦ 红线与退出条件 阈值在评估前定，且必须声明是假设还是已核定
    ⑧ 评估明细     每个数凭什么

Run: backend/.venv/bin/python work/esg_labor_v1/mk_esg_dashboard_v23.py
"""
import json, pathlib, collections

P = pathlib.Path("backend/features/ontology/profiles/esg_labor_v1/dashboard.json")
d = json.loads(P.read_text(encoding="utf-8"), object_pairs_hook=collections.OrderedDict)

S1 = "① 结论：社会（S）类评了多少、通过了多少"
S2 = "② 政策逐项去向：从发文到通过"
S3 = "③ 政策在各站点的落地"
S4 = "④ 人员与培训：谁被覆盖了"
S5 = "⑤ 未评估与不可计算：缺失数据不默认为零"
S6 = "⑥ 首期边界（Out of Scope）"
S7 = "⑦ 红线与退出条件（阈值须评估前定）"
S8 = "⑧ 评估明细：每个数凭什么"

H1 = (
    "先给结论，再给依据。本版只评了社会（S）类；环境（E）与治理（G）是「未评估」而不是「零分」——这两件事在「未评估与不可计算」一节分开写，因为它们缺的层次不同：环境题没有建成评分项，治理题建成了但没有配额评。")
H2 = (
    "政策要求从发文到通过要过几道关：该站点有没有这项政策 → 政策有没有具体承诺内容 → 支撑文件是否还在时效内。**每道关的数都是编译出来的**，所以漏斗两端必须对得上，对不上就是有数算错了。")
H3 = (
    "同一政策在总部有效、在厂区没有落地版本，是彼此独立的要求——ESG 审核问的不是「集团有没有写这份文件」，而是「该站点是否真的被管住」。")
H4 = (
    "分母口径必须显式可见：承包商是否进分母，会让同一覆盖率变成完全不同的数。把口径藏进聚合里，读者无法判断自己看到的是哪种。")
H5 = (
    "设计文档的原则：**缺失数据不默认成零，要返回「不可计算 / 待确认」及原因**。所以这一节列的是「没有数」：三处按名拒绝（主题分、总分、按人头加权覆盖率），以及 E 与 G 这些未评估的维度。**空白不是零，空白是有理由的空白。**")
H6 = (
    "设计文档要求把「不做的事」写在前面，否则范围会自己长大。这一节说明本版覆盖了问卷的哪几题、哪些题有意不碰——以及为什么不碰。")
H7 = (
    "设计文档：**退出红线要在评估前先定阈值**。阈值是业务决定，所以每条都必须声明它是「假设」还是「已核定」；门禁会逐条重新计算判定，不采信看板自己报的红绿。")
H8 = "这一层给审核与复核用：评分项、判定结论、支撑证据。它不是管理层的第一屏，所以放在最后。"

# ── 章节归属：按设计文档的四条原则重排，不新增指标
SEC = {
 "policy_failure_mix": S1,
 "policy_funnel": S2,
 "policy_flow": S2,
 "policy_site_grid": S3,
 "policy_bubble": S3,
 "workforce_composition": S4,
 "training_gap_grid": S4,
 "env_not_assessed": S5,
 "gov_not_assessed": S5,
 "gov_issue_mix": S5,
 "claims_by_question": S8,
 "credited_by_type": S8,
}
HINTS = {S1: H1, S2: H2, S3: H3, S4: H4, S5: H5, S6: H6, S7: H7, S8: H8}

for p in d["panels"]:
    if p["id"] in SEC:
        p["section"] = SEC[p["id"]]
        p["section_hint"] = HINTS[SEC[p["id"]]]

# ── 新增两节：首期边界 / 红线（各需要一个面板承载）
d["panels"].insert(len(d["panels"]) - 2, collections.OrderedDict([
  ("id", "scope_size"), ("kind", "kpi"), ("section", S6), ("section_hint", H6),
  ("title", "本版覆盖了问卷的哪几题"), ("question", "问卷一共几题，本版评了几题？"),
  ("metric", "questionsInScope"),
  ("hovertip", "其余题目有意不碰，理由见下方注记"),
  ("note", "小企业版问卷共 {questionnaireQuestions} 题，本版覆盖 {questionsInScope} 题（社会类的政策、措施、披露三题，加治理两题）。"
           "**有意不碰的有：环境那几题**——它们要求样本覆盖几乎全部运营，比社会类的覆盖率题更难，不在首期范围；"
           "**治理两题建了主张但没有配额评**，见上一节。按设计文档的边界原则：不做跨项目排名、不在首期接入全部系统、"
           "Agent 不得未经授权确认对外披露数据——这些本版都守住了。")]))

d["panels"].insert(len(d["panels"]) - 2, collections.OrderedDict([
  ("id", "quota_state"), ("kind", "kpi"), ("section", S7), ("section_hint", H7),
  ("title", "文书配额：已用尽，新增主张前必须先腾配额"), ("question", "还能提交几份文件？"),
  ("metric", "documentsRemaining"),
  ("hovertip", "这是评分表的硬上限，不是假设；红得对"),
  ("note", "评分表给每次评估的文件上限是 {documentCap} 份，社会维度已经用掉 {documentsUsed} 份，余量 {documentsRemaining} 份。"
           "**这条不是风险提示，是已经发生的状态**：配额见底意味着任何新增主张都只能靠换文件、不能靠加文件，"
           "治理（G）之所以只能是「未评估」，根子就在这里。")]))

# ── 红线：设计文档要求阈值在评估前定，且必须声明性质
d["policy"] = [
  collections.OrderedDict([("id", "credit_floor"), ("label", "主张得分率下限"),
    ("metric", "claimCreditRate"), ("op", "<"), ("value", 50), ("assumed", True),
    ("why", "设计文档要求「退出红线在评估前先定阈值」。这个下限是本会话的假设（见本条 value）："
            "主张得分率低于它，说明这批证据不足以支撑可比较的结论；真要对外用，须由 ESG 负责人核定。")]),
  collections.OrderedDict([("id", "coverage_floor"), ("label", "站点覆盖率下限"),
    ("metric", "siteCoverage"), ("op", "<"), ("value", 60), ("assumed", True),
    ("why", "同样是本会话假设（见本条 value）。覆盖率按「政策 × 站点」的槽位数，不是按人头加权——"
            "加权版会落到 Coverage 档位的边界上，而边界未公布，所以加权覆盖率按名拒绝。")]),
  collections.OrderedDict([("id", "quota_exhausted"), ("label", "文书配额已用尽"),
    ("metric", "documentsRemaining"), ("op", "=="), ("value", 0), ("confirmed", True),
    ("why", "这不是假设，是评分表的硬上限：文件上限 {documentCap} 份，已用 {documentsUsed} 份。"
            "红线落在「用尽」上，是因为余量为零之后任何新增主张都要靠换文件而不是加文件——"
            "治理（G）未评估的直接原因就在这里。")]),
]

# ── KPI 分组：按新章节
GROUP = {
 "claimCreditRate": ("结论", "主张得分率", "{creditedClaims} ÷ {requiredClaims}。分母是全部必答主张，不是「被检查过的那部分」。"),
 "policyEffectiveRate": ("结论", "政策要求通过率", "{policyEffectiveCells} ÷ {policyGridCells}：按「政策 × 站点」逐项判定之后，真正通过的槽位占比。"),
 "policyWrittenRate": ("结论", "政策要求写入率", "找得到政策文件的槽位占比。它与通过率的差就是「有文件」与「管得住」的差距。"),
 "siteCoverage": ("结论", "站点覆盖率", "{coveredPolicySlotCount} ÷ {policySlotCount} 个政策槽位。按槽位数计，不按人头加权。"),
 "policyEffectiveCells": ("结论", "通过的政策要求项数", "逐项判定的结果，单位是「政策 × 站点」。"),
 "hsPolCoverage": ("政策逐项", "员工健康与安全", "该项政策在 {hsPolSites} 个站点要求里有 {hsPolOkSites} 个通过。"),
 "wcPolCoverage": ("政策逐项", "工作条件", "该项政策在 {wcPolSites} 个站点要求里有 {wcPolOkSites} 个通过——厂区没有落地版本。"),
 "ctPolCoverage": ("政策逐项", "职业发展与培训", "该项政策在 {ctPolSites} 个站点要求里只有 {ctPolOkSites} 个通过：有文件但缺具体承诺内容。"),
 "deiPolCoverage": ("政策逐项", "多元平等包容", "该项政策在 {deiPolSites} 个站点要求里只有 {deiPolOkSites} 个通过：签发超出时效窗口，证据不成立。"),
 "trainingCoverage": ("人员与培训", "健康与安全培训覆盖", "分母含承包商。只算员工时同一覆盖率会高很多。"),
 "hsEmployeeTrained": ("人员与培训", "员工受训人数", "应训人数与受训人数的差就是缺口。"),
 "hsContractorTrained": ("人员与培训", "承包商受训人数", "承包商是真实劳动力，不是边角料；这一列是零的时候要能看见。"),
 "claimsSocCount": ("未评估", "社会类评分项", "本版实际评估的类别。"),
 "claimsEnvCount": ("未评估", "环境类评分项", "零的含义是「没建成评分项」，不是「表现好」。"),
 "claimsGovCount": ("未评估", "治理计入计分项", "零的含义是「没有配额去评」，不是「表现差」。"),
 "govClaimsModeled": ("未评估", "治理已建评分项", "治理两题一共建成多少条主张——建了，但没计入计分总体。"),
 "govClaimsWithoutEvidence": ("未评估", "治理无证据项", "这一组数就是「未评估」的证据，不是一句自述。"),
 "questionsInScope": ("首期边界", "本版覆盖题目数", "问卷共几题、本版评几题。范围本身是数据。"),
 "questionnaireQuestions": ("首期边界", "问卷题目总数", "小企业版问卷的题目总数，来自评分表事实。"),
 "documentsRemaining": ("红线", "文书余量", "余量为零是已发生的状态，不是风险提示。"),
}
newkpis = []
for k in d["kpis"]:
    m = k["metric"]
    if m in GROUP:
        g, label, note = GROUP.pop(m)
        newkpis.append(collections.OrderedDict([("metric", m), ("group", g), ("label", label), ("note", note)]))
    else:
        newkpis.append(k)
for m, (g, label, note) in GROUP.items():
    newkpis.append(collections.OrderedDict([("metric", m), ("group", g), ("label", label), ("note", note)]))
order = ["结论", "政策逐项", "站点落地", "人员与培训", "未评估", "首期边界", "红线"]
newkpis.sort(key=lambda k: order.index(k["group"]) if k["group"] in order else 99)
d["kpis"] = newkpis

# 章节顺序由面板顺序决定（payload 按首次出现取序），所以这里显式按 ①…⑧ 排一遍，
# 而不是依赖插入位置——插在 len-2 会让第五节跑到最前面。
SEC_ORDER = [S1, S2, S3, S4, S5, S6, S7, S8]
d["panels"].sort(key=lambda p: SEC_ORDER.index(p["section"]) if p["section"] in SEC_ORDER else 99)

d["version"] = (d.get("version") or 0) + 1
d["subtitle"] = "社会（S）类已评估 ｜ 环境（E）与治理（G）未评估 ｜ 两个站点 ｜ 一个评估周期 ｜ 结论、边界、红线与明细分开写"
d["_doc"] = ("esg_labor_v1 看板。章节照 `cases/ESG Strategic OS-flow.html` 的四条设计原则重排："
             "结论先行、逐项去向、未评估不默认为零、首期边界、红线阈值须评估前定、明细可复核。"
             "每个上屏数字都是已编译指标的占位符，散文里没有手打数字。")
P.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("esg dashboard v" + str(d["version"]), "— panels", len(d["panels"]), "kpis", len(d["kpis"]),
      "policies", len(d["policy"]))
