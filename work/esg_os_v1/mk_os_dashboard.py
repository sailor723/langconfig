"""生成 esg_os_v1 的 dashboard.json（项目经营看板）。

为什么是脚本：看板是**声明**，不是手写的 JSON。声明里最容易犯的错是「散文里出现手打数字」——
D7b/D7c 会红（阿拉伯数字、中文数字 + 量词都算）。这把**所有散文里的数都写成占位符** `{metric}`，
由编译器填；改口径时改这里，dashboard.json 不会漂。

散文的写法约束（本板开了 strict_numbers）：
  · 不许出现阿拉伯数字（唯一例外：`L1`/`X01` 这类与字母相连的代码——但本板连它们也避开了，
    改用「原始单据 / 系统留痕 / 估算折算」这样的词）。
  · 不许出现「中文数字 + 量词」（三项、两条、一家……）。要数就用占位符。
  · 每个 `{metric}` 都必须能编译出值；分组指标不能直接引用（缺键），要用标量版本。

跑法：
    backend/.venv/bin/python work/esg_os_v1/mk_os_dashboard.py
"""
from __future__ import annotations

import collections
import json
import pathlib

PROFILE = pathlib.Path("backend/features/ontology/profiles/esg_os_v1")
OUT = PROFILE / "dashboard.json"

S1 = "① 判定：这个项目该不该继续"
S2 = "② 范围：首期做多大、不做什么"
S3 = "③ 进度：阶段 · 节点 · 卡点"
S4 = "④ 证据链：P0 切片的等级与可追溯性"
S5 = "⑤ 门禁：DoD 与复盘决策门"
S6 = "⑥ 双口径与价值分层"
S7 = "⑦ 治理、复制与诊断"

H1 = ("流程图开篇的格子是机会诊断：OC {ocScore}/{ocMaxScore} · Red · 暂缓立项。"
      "**看板的开场必须回答「这个项目该不该继续」**，而不是先给一堆指标。"
      "所以这一节只放这几样：判定得分、立项前置、以及结论。OC 的组成权重不在文档里，"
      "所以这里给的是判定本身，不是算法。")
H2 = ("首期范围是收敛出来的：项目经营 × ESG 价值、{sampleCount} 个样本。范围的两端都要写清——"
      "**做几个样本**（少到能做深，多到能看出差异）与**不做什么**（首期边界 {boundaryCount} 条）。"
      "边界不在数据里，评审时第一句就会问「这个数你是不是顺手也做了」。")
H3 = ("{nodeCount} 个节点分在 {phaseCount} 个阶段里，治理与决策是横跨全程的门。"
      "这一节回答「走到哪一步」：**阶段 × 状态的分布**说明整体推进，**节点进度**说明哪一步在拖，"
      "**阻塞原因**说明该派谁去。进度是说明，不是证据——能不能往下走，看的是门禁与红线。")
H4 = ("P0 切片是首期的范围承诺：{p0ItemCount} 个指标、三级证据（原始单据 / 系统留痕 / 估算折算）、"
      "以及两件布尔事实（有没有版本、追不追溯得回去）。**等级不是分数**：估算折算出来的指标也能用，"
      "但必须标明它是折算来的；**追溯不是可选项**：追不回去的指标不能进结论。")
H5 = ("门禁的意义在于它**能拦住东西**。DoD 的检查项是「与」不是「或」——只要有一处未过就是未过；"
      "复盘决策门的候选结论是继续 / 调整 / 暂停 / 退出，四选一。这里同时给出「过了什么」与"
      "「拦住了什么」——只有前者，读者分不清「门禁很严」与「门禁没在看」。")
H6 = ("这一节是这份方法论的骨架：**同一笔钱在两套口径下是多少**、**同一份人工在两套算法下差多少**、"
      "**价值处在哪一层确认状态**。这几件事各自成立、互不替代，任何一处被加总或取平均，结论都会反。"
      "缺的那一层不在数值里，在缺口里。")
H7 = ("最后一段是这件事怎么变成生意、以及机器自己觉得哪些还不确定。"
      "复制路径有先后，付费构成没有；Agent 诊断的三分法（事实 / 假设 / 待核实）不许混。"
      "**假设不是错误**，假设是还没被验证的判断——把它摆出来是为了被验证，不是为了被隐藏。")

PANELS = [
    # ── ① 判定
    dict(id="verdict", kind="kpi", section=S1, section_hint=H1,
         title="机会诊断：得分率与结论",
         question="这个机会值不值得立项？结论是什么？",
         metric="ocScorePct",
         details=[{"metric": "ocScore", "label": "判定得分"},
                  {"metric": "ocMaxScore", "label": "满分"}],
         hovertip="得分率 = 判定得分 ÷ 满分；色带与结论是判定，不是插值",
         note="**结论是「暂缓立项」，色带是 Red。** 这几组数一起读：得分 {ocScore}、满分 {ocMaxScore}、"
              "得分率 {ocScorePct}%。看板不隐藏这个结论——把红的说成黄的看板，比没有看板更贵。"),
    dict(id="preconditions", kind="composition", section=S1, section_hint=H1,
         title="立项前置：门票的确认状态",
         question="立项要的几件事确认了几件？",
         metric="preconditionStatusSplit",
         hovertip="Sponsor / Owner / 涉密规则；确认状态之和 = 前置项数",
         note="流程图把这几项写在「试点立项 + Baseline」的副标题上：Sponsor、Owner、涉密规则。"
              "**它们是门票不是愿望清单**：没有全部确认就立项，后面所有的确认责任都会空转——"
              "那正是退出红线「无人承担确认责任」的成因。悬停在色块上看各状态项数。"),

    # ── ② 范围
    dict(id="scope", kind="kpi", section=S2, section_hint=H2,
         title="首期样本数：范围收敛的结果",
         question="首期做几个样本？",
         metric="sampleCount",
         hovertip="流程图把范围写成样本区间，本库取上限那一路",
         note="**样本数是首期边界的一部分**：样本一多就想排名，而首期明确不做跨项目排名"
              "（样本未校准前比优劣，比的是谁的数据更齐）。所以取 {sampleCount} 个同行业样本，"
              "做深而不做宽。"),
    dict(id="boundaries", kind="table", section=S2, section_hint=H2,
         title="首期边界：这一版点明不做的事",
         question="哪些事这一版明确不做？",
         metric="boundaryLedger",
         limit=8,
         details=[{"metric": "boundaryCount", "label": "首期边界条数"}],
         hovertip="按边界逐条列出，逐字取自流程图的不做清单",
         note="**边界写进库里而不是只写在方案里**：评审时最先被问的就是「这个数你是不是顺手也做了」，"
              "边界不在数据里，就没人能当场回答。清单里每条都对应「不会出现在本板上的数」——"
              "这不是遗漏，是承诺。"),

    # ── ③ 进度
    dict(id="phase_status", kind="stacked", section=S3, section_hint=H3,
         title="阶段 × 状态：节点的分布",
         question="每个阶段推进到哪一步？哪一阶段还在跑？",
         metric="nodePhaseSplit",
         stacked_by="nodePhaseStatusSplit",
         details=[{"metric": "phaseCount", "label": "阶段数"}],
         hovertip="柱高 = 该阶段节点数；段高 = 该阶段各状态的节点数",
         note="**柱高是该阶段的节点总数，段是该阶段的状态构成**：柱子的高度与段的长度必须自洽，"
              "门禁复算这条。这把图能说明一件饼图说明不了的事——同样是「进行中」，"
              "在早期阶段意味着刚开始，在末期阶段意味着快好了。"),
    dict(id="node_progress", kind="bar", section=S3, section_hint=H3,
         title="节点进度：哪一步在拖",
         question="每个节点各自做到几成？",
         metric="nodeProgressPerNode",
         limit=13,
         hovertip="每节点一行；进度是说明，不是证据",
         note="**进度条最容易被当成结论**，所以这张图旁边必须是门禁与红线。"
              "某个「进行中 · 进度很高」的节点，如果它的阻塞原因写着「等财务确认」，那它离完成还很远。"
              "条形按节点名列、标签带责任人角色——读者要知道该找谁。"),
    dict(id="nodes_done", kind="kpi", section=S3, section_hint=H3,
         title="已完成节点：几步走完了",
         question="一共几步、完成几步、几个卡住？",
         metric="completedNodeCount",
         details=[{"metric": "nodeCount", "label": "节点总数"},
                  {"metric": "blockedNodeCount", "label": "有阻塞原因的节点"}],
         hovertip="已完成 + 进行中 + 未开始 + 阻塞 = 节点总数",
         note="这几组数一起读：节点总数 {nodeCount}、已完成 {completedNodeCount}、有阻塞原因 {blockedNodeCount}。"
              "**「进行中」不带阻塞原因，多半是没人认领**；带原因的才叫卡点。"
              "所以这里把「卡住的」单独数出来，而不是只报完成率。"),

    # ── ④ 证据链
    dict(id="p0_levels", kind="donut", section=S4, section_hint=H4,
         title="P0 指标按证据等级",
         question="这些指标各是什么证据等级？",
         metric="p0LevelSplit",
         hovertip="原始单据 / 系统留痕 / 估算折算；三段之和 = P0 指标数",
         note="**等级不是分数**，是三句话：能追到原始单据、能追到系统留痕、只能折算或估算。"
              "把估算折算的数与原始单据的数并排比，等于拿估算当事实。比例尺在这里不是装饰——"
              "它决定读者该对这个数留多大余地。"),
    dict(id="p0_matrix", kind="matrix", section=S4, section_hint=H4,
         title="P0 各项各自的证据等级",
         question="哪个指标是折算来的？一眼能不能看出？",
         metric="p0LevelItemSplit",
         cols="key2",
         row_label="证据等级",
         col_label="P0 指标",
         hovertip="有值的格子 = 该指标在该等级上；按等级与指标交叉",
         note="矩阵比清单好用：**同一等级挤在一行，一眼看出哪几个指标是估算**。"
              "清单要逐条读等级，矩阵只要看形状——这就是「估算折算这类值得单独看一眼」的理由。"),
    dict(id="p0_traced", kind="kpi", section=S4, section_hint=H4,
         title="可追溯指标：追不回去的在哪",
         question="这些指标里几个能追回来源、规则、版本？",
         metric="p0TracedCount",
         details=[{"metric": "p0ItemCount", "label": "P0 指标总数"},
                  {"metric": "p0VersionedCount", "label": "有版本的指标"}],
         hovertip="版本与追溯是两件不同的事：改过几次 vs 这个数能不能回到那一行单据",
         note="**有版本不等于可追溯**：版本说的是「改过几次、改了什么」，追溯说的是「这个数能不能回到"
              "那一行原始单据」。两件布尔事实分开存，才能分别盯——P0 共 {p0ItemCount} 项，"
              "可追溯 {p0TracedCount} 项，有版本 {p0VersionedCount} 项。"),

    # ── ⑤ 门禁
    dict(id="dod", kind="kpi", section=S5, section_hint=H5,
         title="质量门禁 DoD：过了几项",
         question="门禁过了吗？几项检查、过几项？",
         metric="dodPassedCount",
         details=[{"metric": "dodCheckCount", "label": "检查项总数"}],
         hovertip="通过 + 未过 + 未执行 = 检查项总数；「未执行」不算通过",
         note="**检查项之间是「与」不是「或」**：只要有一处未过就是未过，所以这里报「过几项」"
              "而不是「得分率」——平均分等于允许拿满分抵掉没过的那处。"
              "本期检查项 {dodCheckCount} 项、通过 {dodPassedCount} 项。"),
    dict(id="decision", kind="bar", section=S5, section_hint=H5,
         title="复盘决策门：候选结论选了哪个",
         question="复盘会开过吗？结论是什么？",
         metric="decisionChosenSplit",
         hovertip="候选结论永远都在；选中哪个看高度（没有选中就是零）",
         note="**候选结论永远都在**——继续、调整、暂停、退出是方法的一部分，不是结果。"
              "全都没选也是合法状态（门还没开），但那时必须能说出为什么还没开。"
              "本期中期复盘选了「调整」：最后那个样本的客户窗口未到，延后到下一期。"),
    dict(id="gate_ledger", kind="table", section=S5, section_hint=H5,
         title="DoD 逐项：检查项各自的名字",
         question="各项检查分别检查什么？",
         metric="gateCheckLedger",
         limit=8,
         hovertip="测试 / 审计 / 权限 / 版本，逐项列出",
         note="**门禁全部通过时，也要能说出它检查了哪几项**，否则读者无法判断它是严还是空。"
              "每项各有一句话：测试（口径用例与回归）、审计（取数留痕可复现）、"
              "权限（涉密字段按角色收敛）、版本（指标与规则版本一致）。"),

    # ── ⑥ 双口径
    dict(id="gp_calibers", kind="bar", section=S6, section_hint=H6,
         title="双口径毛利：财务与管理各是多少",
         question="同一笔毛利，两套口径差多少？为什么？",
         metric="financeGpPerSample",
         details=[{"metric": "mgmtGpPerSample", "label": "管理口径毛利"},
                  {"metric": "gpDiffPerSample", "label": "差额（管理 − 财务）"},
                  {"metric": "gpDiffPctPerSample", "label": "差额率"}],
         limit=5,
         hovertip="柱高 = 财务口径毛利；悬停看管理口径、差额与差额率",
         note="**两套口径不是谁对谁错，是两套规则**：质保金递延、备件归类、工装归集各有各的算法。"
              "取平均，得到没人问的数；把差异藏起来，等于让以后的差异无法解释。"
              "柱高是财务口径（签字确认过的那版），差额与差额率在悬停里——**能不能解释差额，就是红线的判断**。"),
    dict(id="labor_calibers", kind="bar", section=S6, section_hint=H6,
         title="人工成本：实际与标准工时各是多少",
         question="按工时该花多少，账上花了多少？差在哪？",
         metric="laborActualPerSample",
         details=[{"metric": "laborStandardPerSample", "label": "标准工时成本"},
                  {"metric": "laborDiffPerSample", "label": "差额（实际 − 标准）"}],
         limit=5,
         hovertip="柱高 = 实际人工成本；悬停看标准工时成本与差额",
         note="**标准工时成本不等于财务实际成本**：前者是「按工时折算应该花多少」，后者是「账上花了多少」。"
              "差额本身是结论（效率差），不是误差。而且历史计算必须绑定费率版本——"
              "不绑版本，跨期对比会把调价读成效率变化。"),
    dict(id="unreconciled", kind="kpi", section=S6, section_hint=H6,
         title="未对账样本：差异还解释不了的有几个",
         question="几个样本的两口径还没对上？",
         metric="unreconciledSampleCount",
         hovertip="未对账的样本不许进「确认价值」——这是红线与价值分层的交点",
         note="这个数就是退出红线「关键指标无法与业务事实对账、差异不可解释」的实测值："
              "**「差异不可解释」不是形容词，是这个计数大于零**。本期 {unreconciledSampleCount} 个样本未对上，"
              "所以对应的那层「确认价值」也还不成立——两件事在数据里是同一件事。"),
    dict(id="value_stacked", kind="stacked", section=S6, section_hint=H6,
         title="价值分层：每个样本落在哪一层",
         question="哪些价值是预测、哪些已确认、哪些已验证？",
         metric="valueSampleTierSplit",
         stacked_by="valueSampleTierSplit",
         limit=5,
         hovertip="柱高 = 该样本已成立各层之和；段 = 预测 / 确认 / 已验证",
         note="**柱高只算「已经成立的那几层」**：柱子缺一截不是画错了，是那一层还没成立（见缺口清单）。"
              "这里最容易读错：预测、确认、已验证是同一笔钱的不同确认状态，**不是三笔钱**。"
              "把三层加总起来那个数只用于对账，不许出现在「我们的价值是多少」后面。"),
    dict(id="value_tiers", kind="donut", section=S6, section_hint=H6,
         title="价值三层：哪些层真的成立",
         question="三层里有几层已经有了？",
         metric="valueTierSplit",
         hovertip="只有真实存在的层出现在这里；缺的那层去缺口清单找原因",
         note="**缺失不默认为零**：没有的层不出现在这张图上，而是进缺口清单（带原因）。"
              "把缺失画成零，等于宣布「已验证价值为零」——而事实是「还没到能验证的时候」，"
              "这两句话指向完全相反的动作。"),
    dict(id="value_gap", kind="kpi", section=S6, section_hint=H6,
         title="价值缺口：没有的那层，为什么没有",
         question="缺几层价值？原因是什么？",
         metric="valueGapCount",
         details=[{"metric": "valueRecordCount", "label": "已成立的价值记录数"},
                  {"metric": "valueVerifiedTotal", "label": "已验证价值合计（无记录时为空，不是零）"}],
         hovertip="缺口行 = 「某层 · 无此层」+ 原因；缺口与记录之和 = 样本 × 层数",
         note="缺口清单与价值记录一起读：记录 {valueRecordCount} 条、缺口 {valueGapCount} 条，"
              "两者之和恰好是「样本 × 层数」。**原因必须能指向下一步动作**——谁、做什么、"
              "什么时候能看到；写不出动作的缺口，多半是没人认领。已验证那一层本期没有记录，"
              "所以它的合计是空值而不是零。"),

    # ── ⑦ 治理
    dict(id="redline_status", kind="donut", section=S7, section_hint=H7,
         title="退出红线：被触发了多少",
         question="红线触发了几条？",
         metric="redlineStatusSplit",
         hovertip="已触发 / 未触发，之和 = 红线条数；触发不等于项目立刻停",
         note="**已触发不等于项目立刻停**：触发是「必须有人处理」，停不停是复盘决策门的事。"
              "所以这张图旁边必须有责任人与动作。**每条红线都带阈值**（流程图原话：试点前先定阈值）："
              "没有阈值的红线只是口号，谁都可以说「还没到那一步」。"),
    dict(id="redline_triggered", kind="kpi", section=S7, section_hint=H7,
         title="已触发红线：本板最重要的一句",
         question="有几条红线需要有人处理？",
         metric="redlineTriggeredCount",
         details=[{"metric": "redlineCount", "label": "红线总数"}],
         hovertip="每条红线都带阈值、实测、状态、责任人与阈值依据",
         note="红线共 {redlineCount} 条、已触发 {redlineTriggeredCount} 条。**阈值不是文档给的**："
              "红线的文字逐字来自流程图，但阈值是 mock 假设，数据里标着「试点前须 Sponsor 确认」。"
              "把假设读成事实，是这份方法论最贵的错误——所以那一列不许空。"),
    dict(id="fee", kind="donut", section=S7, section_hint=H7,
         title="复制与付费：这条路怎么变成生意",
         question="复制几层、付费几项？",
         metric="feeKindSplit",
         hovertip="复制路径有先后（样板 → 行业包 → 复制），付费构成没有先后",
         note="**只讲方法论不讲付费构成，试点结束就没有下一步**。复制路径有先后——"
              "跳过行业包直接复制，等于拿未校准的样板去乘；付费构成没有先后，"
              "把它们排成时间线是编的。"),
    dict(id="findings", kind="donut", section=S7, section_hint=H7,
         title="Agent 诊断：事实、假设、待核实",
         question="机器给的结论里，哪些是事实、哪些还没验证？",
         metric="findingKindSplit",
         hovertip="三分法：事实 / 假设 / 待核实。事实必须有来源",
         note="**三者不许混**：把假设写成事实是这份方法论最贵的错误，把待核实的写成事实是第二贵的。"
              "事实都带来源；假设都带「凭什么这么假设」；待核实都带「该问谁」。"
              "三分法本身就是一份诚实的自评。"),
]

POLICY = [
    {"id": "oc_not_confirmed", "label": "机会诊断未达继续条件",
     "metric": "ocScorePct", "op": "<", "value": 70, "assumed": True,
     "why": "流程图的色带是 Red、结论是「暂缓立项」，但 Red 的分界不在文档里。"
            "这里把分界写成假设阈值（{ocScorePct}% 落在它以下），并在数据里标明它是假设——"
            "等 Sponsor 签字才成为决定。"},
    {"id": "redline_triggered", "label": "退出红线已被触发",
     "metric": "redlineTriggeredCount", "op": ">", "value": 0, "confirmed": True,
     "why": "流程图：退出红线是「试点前先定阈值」。触发即须有人处理，处理方式由复盘决策门定。"},
    {"id": "gp_unreconciled", "label": "两口径毛利仍有未解释差异",
     "metric": "unreconciledSampleCount", "op": ">", "value": 0, "confirmed": True,
     "why": "流程图把「关键指标无法与业务事实对账、差异不可解释」列为退出红线。"
            "差异不可解释不是形容词，是未对账样本计数大于零。"},
    {"id": "value_unverified", "label": "价值分层仍有缺口",
     "metric": "valueGapCount", "op": ">", "value": 0, "confirmed": True,
     "why": "流程图的「预测 / 确认 / 已验证」三层必须分开呈现。缺口大于零意味着还没到能宣布结论的时候；"
            "把缺口当成零，等于把预测当已验证。"},
    {"id": "p0_untraced", "label": "P0 指标有追不回去的",
     "metric": "p0TracedCount", "op": "<", "value": 9, "assumed": True,
     "why": "流程图把「指标无法追溯来源 / 规则 / 版本」列为退出红线；门槛值取「全部可追溯」，"
            "这个门槛是假设（不是文档给的数字）。"},
]

BRIEFING = {
    "headline": (
        "这个 ESG 战略 OS 项目**现在既不该按「继续」推进，也不该按「退出」处理**：机会诊断 "
        "{ocScorePct}%（满分 {ocMaxScore}，色带 Red，结论「暂缓立项」），立项前置 "
        "{preconditionCount} 项已全部确认，节点完成 {completedNodeCount} 个、"
        "有阻塞原因 {blockedNodeCount} 个。**决定项目命运的不是进度，是这几组数**："
        "DoD {dodPassedCount}/{dodCheckCount} 项通过；两套口径的毛利差 {gpDiffTotal} 元，"
        "其中 {unreconciledSampleCount} 个样本的差异还没解释；退出红线已触发 "
        "{redlineTriggeredCount} 条。价值这边预测层 {valuePredictedTotal} 元、确认层 "
        "{valueConfirmedTotal} 元已成立，**已验证那层是缺的，不是零**（缺口 {valueGapCount} 条）。"
        "中期复盘结论是「调整」，不是「继续」。"),
    "verdict": {"level": "red", "by": "redline_triggered"},
    "claims": [
        {"id": "not_a_formula", "verdict_by": "oc_not_confirmed",
         "text": "**OC 得分是判定，不是公式。** 得分 {ocScore}、满分 {ocMaxScore}、"
                 "得分率 {ocScorePct}%；色带 Red 与结论「暂缓立项」来自流程图，不是我们算出来的区间。",
         "note": "OC 的组成权重不在手上文档里。把它算出来的冲动很大——那会得出看起来合理、"
                 "但无法追溯的分数，而这正是「指标无法追溯来源 / 规则 / 版本」那条红线要拦的东西。"},
        {"id": "gates_are_the_basis", "verdict_by": "redline_triggered",
         "text": "**能不能继续，看门禁与红线，不看进度条。** DoD {dodPassedCount}/{dodCheckCount} 项通过；"
                 "退出红线 {redlineTriggeredCount} 条已触发；复盘决策门的结论是「调整」。",
         "note": "把「进度很高」当成「可以继续」的看板，会让项目在红线已经踩住的情况下继续投钱。"
                 "进度回答「走到哪」，红线回答「还能不能走」。"},
        {"id": "value_tiers_separate", "verdict_by": "value_unverified",
         "text": "**价值分层，只能分层读。** 预测与确认两层成立，已验证那层是缺的——"
                 "缺口 {valueGapCount} 条，每条都写着为什么。",
         "note": "把三层加总，是这份方法论最容易被误用的地方：同一笔钱会被数重。"
                 "缺口不是零：缺的那层意味着还没到能验证的时候，不等于验证结果是零。"},
        {"id": "two_calibers", "verdict_by": "gp_unreconciled",
         "text": "**双口径必须并排给，不许取平均。** 管理口径与财务口径的毛利合计差 {gpDiffTotal} 元，"
                 "{unreconciledSampleCount} 个样本的差异还没解释——这个计数大于零，本身就是那条红线的实测值。",
         "note": "两套规则各有各的用途：财务口径对报表负责，管理口径对经营负责。谁把两者平均，"
                 "得到的数既不能报税也不能决策。"},
        {"id": "evidence_levels", "verdict_by": "p0_untraced",
         "text": "**证据等级要跟着数字走。** 切片 {p0ItemCount} 项指标里，可追溯 {p0TracedCount} 项、"
                 "有版本 {p0VersionedCount} 项；等级构成见证据链一节。",
         "note": "追溯与版本是两件不同的事：改过几次（版本）与这个数能不能回到那一行原始单据（追溯）。"
                 "分开盯这两件事，才知道缺的是流程还是留痕。"},
    ],
    "cannot_see": [
        "**OC 是怎么算出来的**：流程图给了判定结果，没给组成与权重。想知道「为什么是 Red」，要的是评估方法，不是更细的看板。",
        "**还没有的那层价值是多少**：没有就是没有。缺口清单只回答「为什么没有」，不回答「大概会有多少」——后者是预测，属于另一层。",
        "**跨样本排名**：首期明确不做（样本未校准前比优劣，比的是谁的数据更齐），所以本板不提供样本之间的高低。",
        "**阶段的时间排期**：流程图是流程不是甘特图，节点之间没有工期，任何「几月该到哪」都是编的。",
        "**行业包里其他企业**：首期只有同行业的 {sampleCount} 个样本，复制到同类企业是下一期的事。",
        "**合规评估能得几分**：不在这张板。同一套业务事实的合规视角在旁边的合规评估看板"
        "（同一库的另一本体）：那一页问「主张、文件、站点覆盖率、评分项得分率」，"
        "这一页问「这个项目能不能继续」。两页并行、互相指向，不重复建模。",
    ],
    "next": (
        "按退出红线的处置顺序推进：**其一**，先把「差异不可解释」的那 {unreconciledSampleCount} 个样本的"
        "毛利差异桥接出来（这是同时压住红线与「确认价值」的同一处）；"
        "**其二**，补齐可追溯项，让切片的追溯数回到满格；"
        "**其三**，已验证价值那层不动——它要等中心确认，提前宣布就是把「预测」当「已验证」。"
        "三件事的完成标志都写在数据里：缺口清零、追溯满格、决策门的结论从「调整」改判。"
    ),
    "tables": [
        {"metric": "boundaryLedger", "key_columns": 1,
         "columns": ["首期边界（逐字取自流程图）", "条数"],
         "caption": "边界一行一条：这些是「本板不会出现的数」，不是遗漏"},
        {"metric": "gateCheckLedger", "key_columns": 1,
         "columns": ["DoD 检查项", "项数"],
         "caption": "检查项各自的名字与结果；「未执行」不算通过"},
        {"metric": "valueGapLedger", "key_columns": 1,
         "columns": ["缺的是哪层", "缺口条数"],
         "caption": "缺口不是零：每一层都带原因，原因要能指向下一步动作"},
        {"metric": "feeLedger", "key_columns": 1,
         "columns": ["复制路径与付费构成", "项数"],
         "caption": "复制路径有先后，付费构成没有先后——不要排成一条时间线"},
    ],
    "columns": 2,
}

IDENTITIES = [
    ("各阶段各状态的节点之和 = 节点总数", "nodePhaseStatusSplit", "nodeCount", 2),
    ("各阶段节点之和 = 节点总数", "nodePhaseSplit", "nodeCount", 1),
    ("各证据等级的指标之和 = P0 指标数", "p0LevelSplit", "p0ItemCount", 1),
    ("各确认状态的前置之和 = 前置项数", "preconditionStatusSplit", "preconditionCount", 1),
    ("各检查结果的项数之和 = 检查项总数", "dodCheckResultSplit", "dodCheckCount", 1),
    ("各红线条状态之和 = 红线条数", "redlineStatusSplit", "redlineCount", 1),
    ("各价值层之和 = 价值金额合计（只用于对账）", "valueTierSplit", "valueAmountTotal", 1),
]

RISKS = collections.OrderedDict([
    ("OC-Red", "机会诊断 Red · 暂缓立项：尚未取得继续投资的条件"),
    ("R2", "关键指标无法与业务事实对账、差异不可解释"),
    ("R3", "指标无法追溯来源 / 规则 / 版本"),
    ("R6", "用户不采用、改善不执行，投入超过可验证价值"),
    ("MISS", "某层价值尚未成立（缺口，不是零）"),
])

RISK_OF = {
    "verdict": ["OC-Red"],
    "gp_calibers": ["R2"],
    "unreconciled": ["R2"],
    "value_tiers": ["MISS"],
    "value_stacked": ["MISS"],
    "value_gap": ["MISS"],
    "p0_traced": ["R3"],
    "p0_matrix": ["R3"],
    "redline_status": ["R2", "R3", "R6"],
    "redline_triggered": ["R2", "R3", "R6"],
}


def main() -> int:
    d = collections.OrderedDict()
    d["_doc"] = ("esg_os_v1 的项目经营看板（声明，不是代码）。它读同一个库 esg_labor 的项目 OS 层；"
                 "合规评估那一页是 esg_labor_v1。两页并行：一页问「合规能得几分」，一页问"
                 "「这个项目现在能不能继续，凭什么」。**本板所有散文里的数字都是占位符**，"
                 "由编译器填；手打一个数，D7b/D7c 就红。")
    d["title"] = "ESG 战略 OS · 项目经营看板"
    d["subtitle"] = "判定 → 范围 → 进度 → 证据链 → 门禁 → 双口径与价值 → 治理"
    d["version"] = 1
    d["kpi_source"] = "briefing"
    d["strict_numbers"] = True
    d["columns"] = 2
    # 这一板没有可筛选维度，而且这是设计：样本只有三个、阶段只有六个，任何切片都会切出一个
    # 不值得读的格子。不声明它，门禁只能报 NOT RUN；声明了，它是「没有」而不是「没做」。
    d["no_filterable_dimension"] = True
    d["identities"] = [
        collections.OrderedDict([("label", label), ("grouped", grouped),
                                 ("whole", whole), ("width", width)])
        for label, grouped, whole, width in IDENTITIES]
    d["policy"] = POLICY
    d["panels"] = [collections.OrderedDict(p) for p in PANELS]
    for p in d["panels"]:
        ids = RISK_OF.get(p["id"])
        if ids:
            p["risks"] = ids
    d["briefing"] = json.loads(json.dumps(BRIEFING), object_pairs_hook=collections.OrderedDict)
    d["risks"] = RISKS

    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    kinds = collections.Counter(p["kind"] for p in d["panels"])
    print(f"dashboard.json: {len(d['panels'])} 面板 / {len({p['section'] for p in d['panels']})} 章节 · "
          f"kinds={dict(kinds)}")
    print(f"  identities={len(d['identities'])} · policies={len(POLICY)} · "
          f"tables={len(d['briefing']['tables'])} · claims={len(d['briefing']['claims'])} · "
          f"risks={len(d['risks'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
