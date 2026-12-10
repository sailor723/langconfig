"""生成 esg_os_v1 的 01-structure.ttl 与 02-meaning.ttl。

为什么用脚本而不是手写：19 张表、110 个物理列，手写一遍最容易发生的错不是打错字，而是
**漏一列**或**同一列声明两次**——两种都让 check_structure 红在一句难懂的话上。列清单只写
一次，TTL 由它生成；改数据模型时改清单，TTL 不会漂。

跑法：
    backend/.venv/bin/python work/esg_os_v1/mk_structure_ttl.py
"""
from __future__ import annotations

import pathlib

OUT = pathlib.Path("backend/features/ontology/profiles/esg_os_v1/ontology")

HEADER = '''# ESG 战略 OS · 项目经营（半导体智能装备）—— 对象与物理列（S1 结构层）
#
# 事实来源：`esg_labor`（127.0.0.1:5433, user langconfig）实测 2027-09-30 生成后逐表核对；
# 数据集由 `backend/scripts/mock/gen_esg_labor.py` 确定性生成（SEED=20261209，无随机）。
#
# 这一份本体和 `esg_labor_v1` **读同一个库、问不同的问题**：
#   esg_labor_v1 问「我们合规上能得几分」（EcoVadis 20 个可得分主张 / 站点覆盖率 / 文件配额）；
#   esg_os_v1    问「这个项目现在能不能继续，凭什么」（阶段 / 门禁 / 双口径 / 价值三层 / 退出红线）。
# 两个看板并存不是重复建模：同一份业务事实，一个给评分口径看，一个给经营决策看。
#
# 节点、阶段、边、首期边界、退出红线**逐字来自** `cases/ESG Strategic OS-flow.html`；
# 有出处的东西带 :source，没出处的（阈值、状态、金额）一律带 `mock` 字样，不许读成事实。
#
# 刻意**没有**建模的（点名，使任何人都不会以为它被覆盖）：
#   · OC 分的计算公式：流程图只给了结果 69/100 · Red · 暂缓立项，没给权重 → 存成判定行，不造公式。
#   · 阶段之间的时间排期：图是流程不是甘特，排期是编的。
#   · 行业包里的其他企业：首期只做了三个样本，扩样本是下一期的事。

@prefix : <https://cube.local/ontology/esg_os_v1#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

'''

# (类名, 标签, 物理表, 主键, 类注释, [(属性, 标签, 列, 'dt'|'op', 目标类或None, 注释)])
CLASSES = [
    ("Phase", "阶段", "os_phase", "phase_code",
     "6 行 = 流程图上的 5 个阶段 + 治理与决策（EX）。EX 不是第五阶段之后的一段时间，而是横跨全程的两道门——"
     "所以它的 order_index 排在最后，但它管的东西在前四个阶段就开始起作用。",
     [
         ("phaseCode", "阶段编号", "phase_code", "dt", None, "主键。01–05 与 EX。"),
         ("phaseLabel", "阶段名称", "phase_label", "dt", None, "逐字取自流程图：战略与商业 / 产品与研发 / 数据与 AI / 试点执行 / 确认与价值 / 治理与决策。"),
         ("phaseOrder", "阶段顺序", "order_index", "dt", None, "看板排序用，不参与任何聚合。"),
     ]),

    ("Sample", "试点样本", "os_sample", "sample_id",
     "3 行 = 首期收敛定的三个样本（流程图：项目经营 × ESG 价值 · 2–3 样本）。一个样本 = 一家客户企业的一摊生意，"
     "全部指标都以它为单位。**首期不做横向排名**（见首期边界 B1）：样本未校准前比优劣，比的是谁的数据更齐。",
     [
         ("sampleId", "样本编号", "sample_id", "dt", None, "主键 A/B/C。"),
         ("sampleName", "样本名称", "sample_name", "dt", None, "看板上显示的名字（含厂别），不是客户工商全称。"),
         ("sampleIndustry", "所属行业", "industry_zh", "dt", None, "三个样本同属半导体智能装备——行业包就是按行业复制的。"),
         ("sampleInScope", "是否在首期范围", "in_scope", "dt", None, "首期三个样本都在范围内；扩样本是下一期的事。"),
     ]),

    ("OsNode", "流程节点", "os_node", "node_id",
     "13 行 —— 流程图上的节点，逐字（含副标题）。一行 = 一个可交付的动作或一道门。"
     "**节点不是「任务」**：它有一个责任人角色、一个副标题（说明这一步要交出什么）、属于一个阶段。"
     "看板要回答的「走到哪一步了」就是这 13 行的状态分布。",
     [
         ("nodeId", "节点编号", "node_id", "dt", None, "主键。与流程图 SVG 的 data-node-id 同值，可逐字对上那张图。"),
         ("nodeLabel", "节点名称", "node_label", "dt", None, "逐字取自流程图节点标签。"),
         ("nodeSublabel", "节点副标题", "node_sublabel", "dt", None, "逐字取自流程图副标题——它写明这一步要交出什么（例如「Sponsor · Owner · 涉密规则」）。"),
         ("nodePhase", "所属阶段", "phase_code", "op", "Phase", "→ Phase.phase_code。**关系用它**：阶段分布走声明的关系，不手写 join。"),
         ("nodeOrder", "节点顺序", "order_index", "dt", None, "流程图上的书写顺序。"),
         ("nodeOwnerRole", "责任人角色", "owner_role", "dt", None, "角色而不是人名：人是会换的，角色不会。首期样本里只到角色这一层。"),
     ]),

    ("OsEdge", "流程连线", "os_edge", "edge_id",
     "15 行 —— 流程图上的有向边，逐字（含连线标签）。一行 = 「上一步交出什么，下一步才能开始」。"
     "**边是流程的约束，不是装饰**：`dod → pilot` 的标签是「DoD 通过」，意思是门禁没过就不该进试点；"
     "把它画成一条虚线装饰，等于把这条约束丢掉。",
     [
         ("edgeId", "连线编号", "edge_id", "dt", None, "主键 e01–e15。"),
         ("edgeFrom", "起点节点", "from_node", "op", "OsNode", "→ OsNode.node_id。"),
         ("edgeTo", "终点节点", "to_node", "op", "OsNode", "→ OsNode.node_id。"),
         ("edgeLabel", "连线标签", "edge_label", "dt", None, "逐字取自流程图：收敛首期 / 定契约 / 指标口径 / 按契约开发 / 口径驱动 / 门禁校验 / P0 可试点 / 数据就绪 / DoD 通过 / 异常与假设 / 提交确认 / 改善建议 / 确认后行动 / 前后对比 / 带证据决策。"),
     ]),

    ("Precondition", "立项前置", "os_precondition", "precondition_id",
     "3 行 = 「试点立项 + Baseline」副标题上的三项：Sponsor / Owner / 涉密规则。"
     "**它们是立项的门票，不是愿望清单**：三项没有全部确认就立项，后面所有的确认责任都会空转（见退出红线 R5）。",
     [
         ("preconditionId", "前置编号", "precondition_id", "dt", None, "主键 PC1–PC3。"),
         ("preconditionNode", "所属节点", "node_id", "op", "OsNode", "→ OsNode.node_id（都挂在试点立项上）。"),
         ("preconditionLabel", "前置条件", "label_zh", "dt", None, "逐字取自流程图副标题展开。"),
         ("preconditionStatus", "确认状态", "status_zh", "dt", None, "已确认 / 待确认。**未确认的前置不许被算成已确认**——这一列就是 R5 红线的分子。"),
         ("preconditionOwner", "确认人角色", "owner_role", "dt", None, "谁签的字。"),
     ]),

    ("NodeState", "节点状态", "os_node_state", "node_id",
     "13 行，as_of 2027-09-30 的快照。**状态与进度分开存**：状态说的是「这一步能不能往下走」，"
     "进度说的是「走到几成」。一个节点可以进度 100% 却仍是「进行中」（还差确认），也可以 0% 就「已完成」（不需要做）。",
     [
         ("stateNode", "对应节点", "node_id", "op", "OsNode", "→ OsNode.node_id（一对一）。"),
         ("nodeStatus", "节点状态", "status_zh", "dt", None, "已完成 / 进行中 / 未开始 / 阻塞。"),
         ("nodeProgress", "进度百分比", "progress_pct", "dt", None, "0–100。**它是说明，不是证据**：真正决定能不能往下走的是门禁与红线。"),
         ("nodeBlocker", "阻塞原因", "blocked_reason", "dt", None, "可空。**「为什么停」比「停了多少」重要**：只有原因才能派活。"),
         ("stateAsOf", "快照日期", "as_of_date", "dt", None, "状态是时点的，不是永恒的。看板必须能回答「这是哪天的状态」。"),
     ]),

    ("Gate", "门禁", "os_gate", "gate_id",
     "2 行 = 质量门禁 DoD（拦试点）与复盘决策门（拦价值）。**门禁的意义在于它能拦住东西**："
     "一个永远通过的门禁等于没有门禁，所以门禁旁边必须有「它拦住了什么」的证据。",
     [
         ("gateId", "门禁编号", "gate_id", "dt", None, "主键 dod / decide。"),
         ("gateLabel", "门禁名称", "gate_label", "dt", None, "质量门禁 DoD / 复盘决策门。"),
         ("gateKind", "门禁类别", "gate_kind", "dt", None, "质量门禁 / 决策门。"),
         ("gateBlocks", "拦住的节点", "blocks_node", "op", "OsNode", "→ OsNode.node_id。过了这道门才允许进入的节点。"),
     ]),

    ("GateCheck", "门禁检查项", "os_gate_check", "check_id",
     "4 行 = DoD 的四项检查（流程图副标题：测试 · 审计 · 权限 · 版本）。"
     "**四项是「与」不是「或」**：任何一项未过，DoD 未过。把它算成四项的平均值，等于允许用三项满分换一项不过。",
     [
         ("checkId", "检查编号", "check_id", "dt", None, "主键 DC1–DC4。"),
         ("checkGate", "所属门禁", "gate_id", "op", "Gate", "→ Gate.gate_id。"),
         ("checkLabel", "检查项", "check_label", "dt", None, "测试 / 审计 / 权限 / 版本四项，各自写明检查什么。"),
         ("checkResult", "检查结果", "result_zh", "dt", None, "通过 / 未过 / 未执行。**「未执行」不等于通过**——这一列存在就是为了不让它被读成通过。"),
         ("checkEvidence", "证据引用", "evidence_ref", "dt", None, "可空。可复跑的用例或留痕编号。"),
     ]),

    ("Decision", "决策结论", "os_decision", "outcome_zh",
     "4 行 = 复盘决策门的四个候选结论（继续 / 调整 / 暂停 / 退出）。**四选一，不许多选**："
     "is_chosen 恰好一行 true。允许「还没开过门」= 四行全 false，但那时必须能说出理由。",
     [
         ("decisionOutcome", "结论", "outcome_zh", "dt", None, "继续 / 调整 / 暂停 / 退出，逐字取自流程图。"),
         ("decisionChosen", "是否已选", "is_chosen", "dt", None, "恰好一行 true；四行全 false = 门还没开。"),
         ("decisionOn", "决策日期", "decided_on", "dt", None, "可空。"),
         ("decisionRationale", "结论理由", "rationale_zh", "dt", None, "可空。**结论必须带理由**，否则下个月没人知道当时为什么这么定。"),
     ]),

    ("GpCaliber", "双口径毛利", "os_gp_caliber", "sample_id",
     "3 行 = 每个样本一行：财务口径毛利、管理口径毛利、以及两者为什么不同。**这是首期边界 B2 的落地**："
     "两个口径不是谁对谁错，是两套规则；混成一个数，等于把差异藏起来。",
     [
         ("gpSample", "样本", "sample_id", "op", "Sample", "→ Sample.sample_id（一对一）。"),
         ("gpRevenueType", "收入类型", "revenue_type_zh", "dt", None, "分字段记录收入类型——差异几乎都从「哪些算收入」开始。"),
         ("gpRuleVersion", "规则版本", "rule_version", "dt", None, "口径是有版本的。换了版本却不记版本号，历史对比就是假的。"),
         ("financeGp", "财务口径毛利", "finance_gp", "dt", None, "财务确认过的数。"),
         ("mgmtGp", "管理口径毛利", "mgmt_gp", "dt", None, "管理会计口径的数。"),
         ("gpDiffReason", "差异原因", "diff_reason_zh", "dt", None, "可空。**空着不是没有差异，是差异还没解释**——它直接连着退出红线 R2。"),
         ("gpReconciled", "是否已对账", "reconciled", "dt", None, "布尔。未对账的样本不许进「确认价值」。"),
     ]),

    ("LaborCost", "人工成本两口径", "os_labor_cost", "sample_id",
     "3 行 = 实际人工成本 vs 标准工时成本（首期边界 B2 的另一半）。"
     "**标准工时成本 ≠ 财务实际成本**：前者是「按工时折算应该花多少」，后者是「账上花了多少」，"
     "两者差额本身是结论（效率差），不是误差。",
     [
         ("laborSample", "样本", "sample_id", "op", "Sample", "→ Sample.sample_id（一对一）。"),
         ("laborRateVersion", "费率版本", "rate_version", "dt", None, "历史计算绑定费率版本；不绑版本，跨期对比会把调价读成效率变化。"),
         ("actualCost", "实际人工成本", "actual_cost", "dt", None, "账上口径。"),
         ("standardCost", "标准工时成本", "standard_hours_cost", "dt", None, "按标准工时 × 费率折算。"),
     ]),

    ("ValueRecord", "价值记录", "os_value", "value_id",
     "4 行 = 三个样本的预测价值 + 样本 A 的确认价值。**三层价值绝不加总**："
     "预测是推算，确认是财务签过字的，已验证是客户侧也认了。把三层加成一个「总价值」，是这份方法论里最容易被误用的一条。",
     [
         ("valueId", "价值记录编号", "value_id", "dt", None, "主键。"),
         ("valueSample", "样本", "sample_id", "op", "Sample", "→ Sample.sample_id。"),
         ("valueTier", "价值层", "value_tier", "dt", None, "预测 / 确认 / 已验证。**一层一行，不许跨层加总**。"),
         ("valueAmount", "金额", "amount_rmb", "dt", None, "人民币元。"),
         ("valueCaliber", "值怎么来的", "caliber_zh", "dt", None, "这一层凭什么成立：影子计算 + 基线外推 / 财务 BP 审核通过 / 中心确认。"),
         ("valueAsOf", "口径日期", "as_of_date", "dt", None, "价值是时点的。"),
     ]),

    ("ValueGap", "价值缺口", "os_value_gap", "gap_id",
     "5 行 = 哪一层价值**没有**，以及为什么没有。**缺失数据不默认为零**（首期边界 B2 末条）："
     "「这层还没成立」与「这层是零」是两件完全不同的事，前者要派活，后者是结论。",
     [
         ("gapId", "缺口编号", "gap_id", "dt", None, "主键。"),
         ("gapSample", "样本", "sample_id", "op", "Sample", "→ Sample.sample_id。"),
         ("gapTier", "缺的是哪层", "value_tier", "dt", None, "预测 / 确认 / 已验证。"),
         ("gapReason", "为什么没有", "gap_reason_zh", "dt", None, "必须写原因，并且原因要能指向下一步动作（谁、做什么）。"),
     ]),

    ("P0Item", "P0 切片指标", "os_p0_item", "item_code",
     "9 行 = X01–X09（流程图：「X01–X09 · 双口径 · 证据链」）。一行 = 一个首期必须做出来的指标，"
     "带证据等级（L1/L2/L3）、有没有版本、追不追溯得回去。**P0 切片是范围承诺**：不在这 9 行里的指标，"
     "首期不做，别在报告里顺手加一个。",
     [
         ("p0Code", "指标编号", "item_code", "dt", None, "主键 X01–X09，与流程图逐字对上。"),
         ("p0Label", "指标名称", "item_label", "dt", None, "业务名，不是字段名。"),
         ("p0Level", "证据等级", "level_zh", "dt", None, "L1 原始单据 / L2 系统留痕 / L3 估算或折算。**等级不是分数**：L3 的指标也能用，但必须标明它是折算来的。"),
         ("p0HasVersion", "有没有版本", "has_version", "dt", None, "布尔。指标定义改过就必须有版本。"),
         ("p0HasTrace", "追不追溯得回去", "has_trace", "dt", None, "布尔。**追溯不到来源 / 规则 / 版本，就是退出红线 R3**。"),
     ]),

    ("Redline", "退出红线", "os_redline", "redline_id",
     "6 行 = 流程图上的六条退出红线，逐字。**阈值必须存在**（流程图原话：「退出红线：试点前先定阈值」）："
     "没有阈值的红线只是口号，谁都可以说「还没到那一步」。"
     "`basis_zh` 把「文档声明的」与「mock 假设、试点前须 Sponsor 签字确认的」分开——"
     "阈值是我给的，不是文档给的，这件事必须写在数据里。",
     [
         ("redlineId", "红线编号", "redline_id", "dt", None, "主键 R1–R6。"),
         ("redlineLabel", "红线内容", "label_zh", "dt", None, "逐字取自流程图。"),
         ("redlineThreshold", "阈值（可读）", "threshold_zh", "dt", None, "给人读的那一版，含方向与单位。"),
         ("thresholdKind", "阈值方向", "threshold_kind", "dt", None, "max（越小越好）/ min（越大越好）。**方向搞反，红线的判断就整个反了**。"),
         ("thresholdValue", "阈值", "threshold_value", "dt", None, "可比的数。"),
         ("observedValue", "实测值", "observed_value", "dt", None, "as_of 时的实测。"),
         ("redlineStatus", "状态", "status_zh", "dt", None, "未触发 / 已触发。**触发不等于项目立刻停**：触发是「必须有人处理」，停不停是复盘决策门的事。"),
         ("redlineOwner", "责任人", "owner_role", "dt", None, "触发的那条必须有责任人，否则触发没人接。"),
         ("redlineBasis", "阈值依据", "basis_zh", "dt", None, "文档声明的 / mock 假设（试点前须 Sponsor 确认）。**这一列不许空**。"),
     ]),

    ("Boundary", "首期边界", "os_boundary", "boundary_id",
     "5 行 = 首期不做的事，逐字取自流程图 Out of Scope。**把边界写进库里，而不是只写在方案里**："
     "评审时第一个要问的就是「这个数你是不是顺手也做了」，边界不在数据里，就没人能当场回答。",
     [
         ("boundaryId", "边界编号", "boundary_id", "dt", None, "主键 B1–B5。"),
         ("boundaryLabel", "边界内容", "label_zh", "dt", None, "逐字取自流程图。"),
     ]),

    ("FeePath", "复制与付费路径", "os_fee", "fee_id",
     "7 行 = 两条复制路径（样板 → 行业包 → 同类企业复制）与四项付费构成（诊断试点 / 平台许可 / 实施集成 / 年度运营）。"
     "**它是这件事怎么变成生意的那部分**：只讲方法论不讲付费构成，试点结束就没有下一步。",
     [
         ("feeId", "编号", "fee_id", "dt", None, "主键。"),
         ("feeLabel", "名称", "label_zh", "dt", None, "逐字取自流程图。"),
         ("feeKind", "类别", "kind_zh", "dt", None, "复制路径 / 付费构成。"),
         ("feeOrder", "顺序", "order_index", "dt", None, "复制路径有先后（样板 → 行业包 → 复制），付费构成没有。"),
     ]),

    ("AgentFinding", "Agent 诊断条目", "os_agent_finding", "finding_id",
     "6 行 = Agent 诊断的三分法（流程图：事实 / 假设 / 待核实）。**三者不许混**："
     "把假设写成事实，是这个方法论最贵的错误；把待核实的写成事实，是第二贵的。"
     "每一条都带来源，来源为空的那条要么补，要么降到待核实。",
     [
         ("findingId", "编号", "finding_id", "dt", None, "主键。"),
         ("findingKind", "类别", "kind_zh", "dt", None, "事实 / 假设 / 待核实。"),
         ("findingStatement", "结论", "statement_zh", "dt", None, "一句话说清。"),
         ("findingSource", "来源", "source_zh", "dt", None, "可空。**事实必须有来源**。"),
     ]),

    ("Opportunity", "机会诊断判定", "dim_os_opportunity", "opportunity_id",
     "1 行 = 流程图开头的判定：OC 69/100 · Red · 暂缓立项。**这一行不是公式的结果，是图给的结果**："
     "流程图没有给出 OC 的组成权重，所以这里存判定、不存计算过程。想让它可解释，"
     "下一步是把评估维度加进来——那需要评估方法，不是猜。",
     [
         ("opportunityId", "诊断编号", "opportunity_id", "dt", None, "主键。"),
         ("opportunityScope", "诊断范围", "scope_zh", "dt", None, "半导体智能装备 · ESG 战略 OS 首期。"),
         ("ocScore", "OC 得分", "score", "dt", None, "69。"),
         ("ocMax", "OC 满分", "max_score", "dt", None, "100。分数与满分分开存，是因为「69 分」在满分 100 与满分 200 下含义完全不同。"),
         ("ocBand", "色带", "band_zh", "dt", None, "Red。**色带是判定，不是插值**：band 的边界不在这份文档里，所以它是一列文本，不是一个算出来的数。"),
         ("ocVerdict", "结论", "verdict_zh", "dt", None, "暂缓立项。四个字比一个分数更能推动动作。"),
         ("ocAssessedOn", "判定日期", "assessed_on", "dt", None, "判定是时点的。"),
     ]),
]


# ── 报表颗粒度的视图类 ────────────────────────────────────────────────────────────────────────────
#
# 与基表**并存**建模（不是取代）：基表回答「这个数从哪张表、哪一列来」，视图回答「看板一格
# 是什么」。两句都要，缺一句就有一半说不清——cream_pilot 的教训：只有基表时，分组键会是
# `01`、`A` 这种码值，图上读者看到的却是「战略与商业」「样本 A · 前道设备厂」。
#
# 属性名必须全局唯一（S1d），所以视图里的列加一个视图前缀；同名列在基表上仍归基表类。
VIEW_CLASSES = [
    ("NodeProgress", "节点进度（报表颗粒度）", "v_os_node_progress", "node_id", "nodeProgressPrefix",
     "13 行，一族节点一行。看板上「十三个节点走到哪一步」读的就是这张视图：它把节点、阶段、状态、"
     "进度、阻塞原因、责任人拼在同一行，所以分组键是业务文字而不是码值。",
     [("progressNodeId", "节点编号", "node_id", "主键。"),
      ("progressNodeLabel", "节点名称", "node_label", "流程图节点标签。"),
      ("nodeDisplay", "节点与责任人", "node_display", "「机会诊断 · 战略负责人」——图上显示的那一行字。"),
      ("progressNodeSublabel", "节点副标题", "node_sublabel", "这一步要交出什么。"),
      ("progressPhaseCode", "阶段编号", "phase_code", "01–05 / EX。"),
      ("phaseDisplay", "阶段名称", "phase_display", "「战略与商业 · 01」。**排序用 phase_order，显示用这一列**。"),
      ("progressPhaseOrder", "阶段顺序", "phase_order", "排序键。"),
      ("progressNodeOrder", "节点顺序", "node_order", "流程图的书写顺序。"),
      ("stateStatus", "节点状态", "status_zh", "已完成 / 进行中 / 未开始 / 阻塞。"),
      ("stateProgress", "进度百分比", "progress_pct", "0–100。"),
      ("stateBlocker", "阻塞原因", "blocked_reason", "可空。「为什么停」比「停了多少」重要。"),
      ("progressAsOf", "快照日期", "as_of_date", "这是哪天的状态。"),
      ("stateOwner", "责任人角色", "owner_role", "角色而不是人名。")]),

    ("PhaseStatus", "阶段 × 状态（报表颗粒度）", "v_os_phase_status", "phase_display, status_zh",
     "phaseStatusPrefix",
     "8 行 = 有节点的「阶段 × 状态」组合。**没有节点的格子不补 0**：六阶段 × 四状态共 24 个格子，"
     "只出现有节点的 8 个——补 0 会把「这一阶段没有这类节点」画成「这一阶段这类节点为零」。",
     [("phaseStatusPhase", "阶段名称", "phase_display", "「战略与商业 · 01」。"),
      ("phaseStatusOrder", "阶段顺序", "phase_order", "排序键。"),
      ("phaseStatusStatus", "节点状态", "status_zh", "已完成 / 进行中 / 未开始 / 阻塞。"),
      ("phaseStatusNodes", "节点数", "n_nodes", "该阶段处于该状态的节点数。")]),

    ("GateCheckView", "门禁检查（报表颗粒度）", "v_os_gate_check", "gate_label, check_label",
     "gateCheckPrefix",
     "4 行 = DoD 的四项检查。**「未执行」必须能与「通过」并列出现**，否则门禁的红线与绿灯分不开。",
     [("gateCheckGate", "门禁", "gate_label", "质量门禁 DoD / 复盘决策门。"),
      ("gateCheckKind", "门禁类别", "gate_kind", "质量门禁 / 决策门。"),
      ("gateCheckLabel", "检查项", "check_label", "测试 / 审计 / 权限 / 版本。"),
      ("gateCheckResult", "检查结果", "result_zh", "通过 / 未过 / 未执行。"),
      ("gateCheckEvidence", "证据引用", "evidence_ref", "可复跑的用例或留痕编号。")]),

    ("GpBridge", "双口径桥接（报表颗粒度）", "v_os_gp_bridge", "sample_display", "gpBridgePrefix",
     "3 行 = 一个样本一行：财务口径、管理口径、差额与差额率。**差额是派生列**（管理 − 财务），"
     "不独立取整——三个数各自四舍五入再相减，差额会漏出几分钱，而图上注记写着「两者之差」（见 lessons L22）。",
     [("gpBridgeSample", "样本", "sample_display", "「样本 A · 前道设备厂」。"),
      ("gpBridgeRevenueType", "收入类型", "revenue_type_zh", "差异几乎都从「哪些算收入」开始。"),
      ("gpBridgeRuleVersion", "规则版本", "rule_version", "口径有版本。"),
      ("gpBridgeFinance", "财务口径毛利", "finance_gp", "财务确认过的数。"),
      ("gpBridgeMgmt", "管理口径毛利", "mgmt_gp", "管理会计口径的数。"),
      ("gpBridgeDiff", "差额", "diff_amount", "管理 − 财务（派生列）。"),
      ("gpBridgeDiffPct", "差额率", "diff_pct", "差额 ÷ 财务口径，百分比。"),
      ("gpBridgeReconciled", "是否已对账", "reconciled", "未对账的样本不许进「确认价值」。"),
      ("gpBridgeReason", "差异原因", "diff_reason_zh", "可空。空着不是没有差异，是差异还没解释。")]),

    ("LaborView", "人工成本两口径（报表颗粒度）", "v_os_labor", "sample_display", "laborViewPrefix",
     "3 行 = 一个样本一行：实际人工成本、标准工时成本、差额。**差额是结论不是误差**："
     "它能被解释成效率差，才算这份数据有用。",
     [("laborViewSample", "样本", "sample_display", "「样本 A · 前道设备厂」。"),
      ("laborViewRateVersion", "费率版本", "rate_version", "历史计算绑定费率版本。"),
      ("laborViewActual", "实际人工成本", "actual_cost", "账上口径。"),
      ("laborViewStandard", "标准工时成本", "standard_hours_cost", "按标准工时 × 费率折算。"),
      ("laborViewDiff", "差额", "diff_amount", "实际 − 标准（派生列）。")]),

    ("ValueTierView", "价值分层（报表颗粒度）", "v_os_value_tier", "sample_display, value_tier",
     "valueTierPrefix",
     "4 行 = 真实存在的「样本 × 层」。**三层不许加总**：预测是推算，确认是财务签过字的，已验证是客户也认了。"
     "把三层加成一个「总价值」，是这份方法论最容易被误用的一条。",
     [("valueTierSample", "样本", "sample_display", "「样本 A · 前道设备厂」。"),
      ("valueTierTier", "价值层", "value_tier", "预测 / 确认 / 已验证。"),
      ("valueTierAmount", "金额", "amount_rmb", "人民币元。"),
      ("valueTierRecords", "记录数", "n_records", "该样本该层有几条价值记录。")]),

    ("ValueGapView", "价值缺口（报表颗粒度）", "v_os_value_gap", "gap_id", "valueGapPrefix",
     "5 行 = 哪一层价值没有、为什么没有。**缺失不默认为零**：这一行的存在就是「这里不是 0，是还没有」。",
     [("valueGapId", "缺口编号", "gap_id", "主键。"),
      ("valueGapSample", "样本", "sample_display", "「样本 A · 前道设备厂」。"),
      ("valueGapTier", "缺的是哪层", "value_tier", "预测 / 确认 / 已验证。"),
      ("valueGapDisplay", "缺口", "gap_display", "「已验证 · 无此层」。"),
      ("valueGapReason", "为什么没有", "gap_reason_zh", "必须能指向下一步动作。")]),

    ("P0Chain", "P0 证据链（报表颗粒度）", "v_os_p0_chain", "item_code", "p0ChainPrefix",
     "9 行 = X01–X09 各自的证据等级与两个布尔（有没有版本、追不追溯得回去）。"
     "**追溯那个布尔就是退出红线 R3 的分子**：追不回去的指标不是「差一点」，是不能用。",
     [("p0ChainCode", "指标编号", "item_code", "X01–X09。"),
      ("p0ChainDisplay", "指标", "item_display", "「X02 · 毛利（财务口径）」。"),
      ("p0ChainLabel", "指标名称", "item_label", "业务名。"),
      ("p0ChainLevel", "证据等级", "level_zh", "L1 / L2 / L3。"),
      ("p0ChainVersioned", "有没有版本", "has_version", "布尔。"),
      ("p0ChainTraced", "追不追溯得回去", "has_trace", "布尔。")]),

    ("RedlineView", "退出红线（报表颗粒度）", "v_os_redline", "redline_id", "redlineViewPrefix",
     "6 行 = 一条红线一行，带阈值、实测、状态、责任人与阈值依据。"
     "**阈值依据这一列不许空**：阈值是我给的就得写「mock 假设」，是文档给的就写「文档声明」。",
     [("redlineViewId", "红线编号", "redline_id", "R1–R6。"),
      ("redlineViewDisplay", "红线", "redline_display", "「R2 · 关键指标无法与业务事实对账…」。"),
      ("redlineViewLabel", "红线内容", "label_zh", "逐字取自流程图。"),
      ("redlineViewThreshold", "阈值（可读）", "threshold_zh", "含方向与单位。"),
      ("redlineViewThresholdKind", "阈值方向", "threshold_kind", "max（越小越好）/ min（越大越好）。"),
      ("redlineViewThresholdValue", "阈值", "threshold_value", "可比的数。"),
      ("redlineViewObserved", "实测值", "observed_value", "as_of 时的实测。"),
      ("redlineViewStatus", "状态", "status_zh", "未触发 / 已触发。"),
      ("redlineViewOwner", "责任人", "owner_role", "触发的那条必须有责任人。"),
      ("redlineViewBasis", "阈值依据", "basis_zh", "文档声明 / mock 假设（试点前须 Sponsor 确认）。")]),

    ("OpportunityView", "机会诊断（报表颗粒度）", "v_os_opportunity", "opportunity_id",
     "opportunityViewPrefix",
     "1 行 = 流程图开头那个判定。`score_pct` 是派生列（得分 ÷ 满分），但 **band 不是插值来的**："
     "色带边界不在这份文档里，所以它是一列文本。",
     [("opportunityViewId", "诊断编号", "opportunity_id", "主键。"),
      ("opportunityViewScope", "诊断范围", "scope_zh", "半导体智能装备 · ESG 战略 OS 首期。"),
      ("opportunityViewScore", "OC 得分", "score", "69。"),
      ("opportunityViewMax", "OC 满分", "max_score", "100。"),
      ("opportunityViewPct", "OC 得分率", "score_pct", "得分 ÷ 满分，百分比（派生列）。"),
      ("opportunityViewBand", "色带", "band_zh", "Red。**判定，不是插值**。"),
      ("opportunityViewVerdict", "结论", "verdict_zh", "暂缓立项。"),
      ("opportunityViewOn", "判定日期", "assessed_on", "判定是时点的。")]),
]


def _camel(col: str) -> str:
    head, *rest = col.split("_")
    return head + "".join(w[:1].upper() + w[1:] for w in rest)


def ttl_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def build():
    out = [HEADER, "# ================================================================ 对象类（20 张表）\n"]
    for cls, label, table, pk, comment, props in CLASSES:
        out.append(f':{cls} a owl:Class ; rdfs:label "{label}" ; :physicalTable "{table}" ; '
                   f':primaryKey "{pk}" ;')
        out.append(f'    rdfs:comment "{ttl_escape(comment)}" .')
        out.append("")
        for name, plabel, col, kind, target, pcomment in props:
            if kind == "op":
                out.append(f':{name} a owl:ObjectProperty ; rdfs:label "{plabel}" ; rdfs:domain :{cls} ; '
                           f':physicalColumn "{col}" ;')
                out.append(f'    :references :{target} ;')
                out.append(f'    rdfs:comment "{ttl_escape(pcomment)}" .')
            else:
                out.append(f':{name} a owl:DatatypeProperty ; rdfs:label "{plabel}" ; rdfs:domain :{cls} ; '
                           f':physicalColumn "{col}" ;')
                out.append(f'    rdfs:comment "{ttl_escape(pcomment)}" .')
            out.append("")
        out.append("")
    # ── 视图类：属性名 = 视图前缀 + 列名驼峰，保证与基表属性名不撞（S1d 的硬要求）
    out.append("# ================================================ 报表颗粒度的视图类（10 张视图）\n")
    seen = {p[0] for _c, _l, _t, _pk, _cm, props in CLASSES for p in props}
    for cls, label, table, pk, prefix, comment, props in VIEW_CLASSES:
        out.append(f':{cls} a owl:Class ; rdfs:label "{label}" ; :physicalTable "{table}" ; '
                   f':primaryKey "{pk}" ;')
        out.append(f'    rdfs:comment "{ttl_escape(comment)}" .')
        out.append("")
        for pname, plabel, col, pcomment in props:
            name = pname                      # 显式名已经全局唯一（下面是断言，不是信任）
            assert name not in seen, f"属性名撞车: {name}"
            seen.add(name)
            out.append(f':{name} a owl:DatatypeProperty ; rdfs:label "{plabel}" ; rdfs:domain :{cls} ; '
                       f':physicalColumn "{col}" ;')
            out.append(f'    rdfs:comment "{ttl_escape(pcomment)}" .')
            out.append("")
        out.append("")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "01-structure.ttl").write_text("\n".join(out), encoding="utf-8")

    import rdflib
    g = rdflib.Graph()
    g.parse(data="\n".join(out), format="turtle")
    print(f"01-structure.ttl: {len(g)} 三元组 · {len(CLASSES)} 个基表类 + {len(VIEW_CLASSES)} 个视图类 · "
          f"{sum(len(c[5]) for c in CLASSES) + sum(len(c[6]) for c in VIEW_CLASSES)} 个属性")


if __name__ == "__main__":
    build()
