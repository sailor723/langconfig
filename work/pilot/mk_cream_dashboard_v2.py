#!/usr/bin/env python3
"""Generate cream_pilot/dashboard.json — 按 `~/Downloads/03 首期商业试点方案.html` 的判定结构与度量分层重排。

方案的结构是「先判定、再分层度量」，本脚本照它排章节：

    ① 判定      成功 / 有条件成功 / 未达 / 必须停 —— 先给结论，再给依据
    ② 结果层    增量贡献毛利（唯一验收口径）+ 组合考核分
    ③ 结构层    稀奶油吨位占比（领先信号）+ 单位吨收入（按名拒绝，缺口可见）
    ④ 过程层    提案 / 采纳 / 提案周期 / 有效拜访 / 食谱转化
    ⑤ 数据层    三源对账 / 压货 / 未登记促销 / 客户四色状态
    ⑥ 治理      配方库与口径

规矩与之前一致：每个上屏数字都是占位符，散文里不出现手打数字（中文计数同样不许）。
"""
import json, pathlib, collections

S1 = "① 判定：这次试点算不算成功"
S2 = "② 结果层：增量贡献毛利（唯一验收口径）"
S3 = "③ 结构层：稀奶油吨位占比（领先信号）"
S4 = "④ 过程层：提案、周期与转化"
S5 = "⑤ 数据层：这个数能不能拿去验收"
S6 = "⑥ 治理：配方库与口径"

H1 = ("方案把判定写成条件式，不是分数：增量贡献毛利达到财务分解目标、且提案采纳率与周期可查，才叫成功。"
      "所以这一节先给判定依据，再给结论；下面的每一层都可以被追问「凭什么」。")
H2 = ("结果层只有唯一的验收口径：Σ（本期动销吨位 − 反事实基线吨位）× 客户级单位贡献毛利。"
      "组合考核分只用于内部排序，**不能替验收口径说话**。")
H3 = ("结果层的增量要等批次上线才计入，结构层当月就能看出来。这一层同时给出加权与原始吨位——"
      "因为占权重的那部分按原始吨位算等于默认平权。")
H4 = ("过程层不进验收，它的用途是解释结果层为什么长成这样：提案能写、能采纳，但上不了产线，"
      "增量就不会动。方案在过程层点名的是提案数、采纳率、提案周期、有效拜访率与食谱转化率。")
H5 = ("数据层决定上面的结论能不能用：压货会把吨位做实、未登记促销会把拉动做实、对账偏差说明这批数据本身对不上。"
      "方案还要求客户状态按月分四色滚动，其中蓝灯不进结果层分母——所以它必须可见。")
H6 = "配方库治理：退役配方不得被新提案默认调用。这里同时给出「引用了退役版本」与「退役之后仍引用」。"

kpis = [
 ("gpTargetAttainment", "判定", "目标达成率", "增量贡献毛利 ÷ 财务分解目标。达成率是判定的第一依据。"),
 ("adoptionRate", "判定", "提案采纳率", "判定的第二依据：增量达下沿而采纳率低，方案判「有条件成功」，处置是补产能而不是扩场景。"),
 ("didIncrementalGp", "判定", "增量贡献毛利", "判定的绝对额。它是估计值不是实测值：基线由「上线前的动销均值 × 对照组当月指数」给出。"),
 ("didMtTotal", "结果层", "增量吨位", "增量贡献毛利的吨位侧。用它反推增量部分的平均单位贡献毛利，可以判断增量是否落在低毛利 SKU 上。"),
 ("scoreWeighted", "结果层", "组合考核分", "方案第四节里的组合指标分。只用于内部排序，不是验收口径——把总分当验收会让加权 MT 冲量替增量说话。"),
 ("creamShare", "结构层", "稀奶油吨位占比", "稀奶油吨位 ÷ 三品类总吨位。结果层还没动的时候，这是唯一能看见扩品在发生的信号。"),
 ("weightUpliftPct", "结构层", "加权抬高幅度", "加权吨位 ÷ 原始吨位。占权重的那部分按原始算等于默认平权，同一份销量会明显缩水。"),
 ("creamTonnage", "结构层", "稀奶油动销吨位", "只从动销取，不从出货取——后者含压货。"),
 ("proposalsTotal", "过程层", "提案数", "排除影子期试跑的提案数，漏斗顶端。"),
 ("adoptedProposals", "过程层", "已采纳提案", "采纳率的分子。"),
 ("convertedProposals", "过程层", "已转化提案", "四信号（上架 / 试用 / 动销 / 客户反馈）齐备才算转化。上架不等于转化。"),
 ("recipeConversionRate", "过程层", "食谱转化率", "分母是已判定的提案，不是全部提案：判定按方案是期满才做，没到期的不该进分母。"),
 ("stuffedCustomerMonths", "数据层", "压货的客户月", "出货显著高于动销的客户月数。这就是吨位只从动销取的理由。"),
 ("unregisteredPromoMonths", "数据层", "未登记促销的客户月", "有折扣但促销表里没有登记。只能剔除，不能校正。"),
 ("flaggedReconRows", "数据层", "对账告警组数", "三源偏差超阈值的组数（月 × 源对），不按月份去重。"),
 ("lateRetiredCalls", "治理", "退役后仍引用", "违规判据是「退役之后仍引用」，不是「引用退役版本」。"),
]

d = collections.OrderedDict()
d["_doc"] = ("cream_pilot 看板。章节与度量分层照 `~/Downloads/03 首期商业试点方案.html`：先判定、再按结果层／"
             "结构层／过程层／数据层／治理分层给数。每个上屏数字都是已编译指标的占位符，散文里没有手打数字。")
d["version"] = 10
d["ontology"] = "cream_pilot"
d["title"] = "烘焙稀奶油扩品卖进 · 首期商业试点"
d["subtitle"] = "先判定再分层度量 ｜ 结果层是唯一验收口径 ｜ 过程层与数据层只用于解释与守门"

BATCH = [(1, "2027-01-19"), (2, "2027-02-02"), (3, "2027-02-16"), (4, "2027-03-02")]
NOTES = {
 1: "每两周一批。批次之间不可直接比较：早期批次跑满全年，末批只跑了部分月份。",
 2: "该批有一家客户在运行期书面退出；方案明确不得用同层客户替换。",
 3: "",
 4: "方案点明的局限：末批没有同期对照，它的效应只能靠「早批 vs 末批上线前」反向估计，终评须声明该局限。",
}
d["events"] = [collections.OrderedDict([("at", dt), ("id", f"batch{b}"),
                                         ("label", f"批次 {b} 上线"),
                                         ("metric", "didGpByMonth"), ("note", NOTES[b])])
               for b, dt in BATCH]

# 方案的判定是条件式。`op` 声明的是「判红的条件」，不是「达标的条件」——写反了会让达标的板子全红。
d["policy"] = [
    collections.OrderedDict([("id", "gp_attainment"), ("label", "增量贡献毛利达成率"),
        ("metric", "gpTargetAttainment"), ("op", "<"), ("value", 100), ("confirmed", True),
        ("why", "方案判定表第一行：增量贡献毛利要达到财务分解目标（{gpTargetAmount} 元，审批人记在该行内）才算成功；"
                "判红条件写成「低于」，因为这条声明描述的是红线的另一侧。")]),
    collections.OrderedDict([("id", "adoption_floor"), ("label", "提案采纳率"),
        ("metric", "adoptionRate"), ("op", "<"), ("value", 50), ("assumed", True),
        ("why", "门槛的值是本会话的假设（见本条 value）：方案没有给采纳率的数字门槛，只说「增量达下沿而采纳率低」判有条件成功。"
                "它用来标出可见的分岔口，不是验收标准。")]),
    collections.OrderedDict([("id", "conversion_floor"), ("label", "食谱转化率"),
        ("metric", "recipeConversionRate"), ("op", "<"), ("value", 30), ("assumed", True),
        ("why", "方案风险表把「食谱转不了应用」列为首要风险，但没有给转化率的数字门槛。这个下限是本会话的假设（见本条 value），"
                "只用来让「转不了」这件事在板上可见。")]),
    collections.OrderedDict([("id", "rule_r6"), ("label", "退役配方不得被新提案默认调用"),
        ("metric", "lateRetiredCalls"), ("op", ">"), ("value", 0), ("confirmed", True),
        ("why", "方案治理条款的硬规则。判据是「退役之后仍引用」（{lateRetiredCalls}），不是「引用退役版本」（{retiredBomCalls}）——后者含合法历史。")]),
]

b = collections.OrderedDict()
b["headline"] = (
    "方案要证明的是：**应用方案驱动的客户内扩品，值多少增量贡献毛利**。全期增量贡献毛利 {didIncrementalGp} 元，"
    "对应财务分解目标 {gpTargetAmount} 元，达成率 {gpTargetAttainment}；提案采纳率 {adoptionRate}，"
    "食谱转化率 {recipeConversionRate}。领先信号在结构层：稀奶油占三品类动销 {creamShare}。"
    "**判定不能只看达成率**：同一批数据里还有压货的 {stuffedCustomerMonths} 个客户月、未登记促销的 "
    "{unregisteredPromoMonths} 个客户月、{flaggedReconRows} 组三源对账告警。"
    "其中蓝灯（客户没空 / 产出低 / 隔月拜访）按方案不进结果层分母，见判定依据那张图。")

b["claims"] = [
 collections.OrderedDict([
   ("id", "verdict"), ("verdict_by", "gp_attainment"),
   ("text", "**判定的增量条件成立：** 增量贡献毛利 {didIncrementalGp} 元，达成率 {gpTargetAttainment}；判定的采纳条件也成立：采纳率 {adoptionRate}，提案周期与采纳情况可查。按方案判定表，本试点落在「成功」分支。"),
   ("note", "方案的判定是**条件式而不是分数**：先看增量是否达到财务分解目标，再看采纳率与周期是否可查，两者都成立才叫成功。所以这条结论必须与下面几张图一起读——达成率是其一，不是全部。")]),
 collections.OrderedDict([
   ("id", "result_is_estimated"),
   ("text", "**增量贡献毛利 {didIncrementalGp} 元是估计值，不是实测值。** 反事实基线由「该客户上线前的动销均值 × 对照组当月指数」给出，回答的是「如果没有这个试点，大概会卖多少」。"),
   ("note", "正确用法是区间判定而不是点估计：方案给的是量级区间，目标落在区间内。把它当成精确到分的应收数字，会在下一期复算时对不上。")]),
 collections.OrderedDict([
   ("id", "leading_signal"),
   ("text", "**结构层已经在动，而且比结果层早。** 稀奶油占三品类动销 {creamShare}，加权相对原始的抬升幅度是 {weightUpliftPct}（加权 {weightedMtTotal} 加权 MT vs 原始 {rawMtTotal} MT）。"),
   ("note", "为什么同时给出加权与原始吨位：占权重的那部分按原始吨位算等于默认平权，同一份销量会明显缩水。两列若相等，说明权重没生效，那是数据缺陷而不是业务结论。")]),
 collections.OrderedDict([
   ("id", "process_explains"), ("verdict_by", "adoption_floor"),
   ("text", "**过程层不进验收，但它是结果层没达标时的第一份解释。** {proposalsTotal} 份提案里已交付 {deliveredProposals} 份、已采纳 {adoptedProposals} 份；到期做转化判定的 {judgedProposals} 份里转化 {convertedProposals} 份。"),
   ("note", "方案第四节明确转化判定是按期满才做的，所以已判定数远小于提案总数，差额是「还没到期」而不是「漏判」。把它当漏判去补，会把分母做错。")]),
 collections.OrderedDict([
   ("id", "data_trust"),
   ("text", "**数据层决定上面的结论能不能用：** 压货的客户月 {stuffedCustomerMonths} 个、未登记促销的客户月 {unregisteredPromoMonths} 个、三源对账偏差超阈值的组数 {flaggedReconRows} 组。另有蓝灯客户月按方案不进结果层分母，见判定依据那张图。"),
   ("note", "压货的处置是「吨位只从动销取」；未登记促销只能剔除不能校正；对账告警的月份该组源不参与判定；蓝灯客户月按方案第三节不进 DID 分母。这些都不是风险提示，是已经发生的扣减。")]),
 collections.OrderedDict([
   ("id", "governance"), ("verdict_by", "rule_r6"),
   ("text", "**治理上有一处真实违规：** 配方库在役物料行 {inForceRecipeLines} 条，{retiredBomCalls} 份提案引用了退役版本，其中 {lateRetiredCalls} 份是在退役之后才发起的。"),
   ("note", "引用退役版本本身不是违规（提案可能发起于退役之前，那是历史事实），违规是「退役之后还在引用」。把前者当违规数会让维护人背不属于自己的责任；只报后者又看不出退役版本仍在被引用。")]),
]

b["cannot_see"] = [
  "**为什么客户拒绝**：CRM 没有拒绝理由字段，只有结果。所以本板无法回答「因为价格被拒了多少次」——这是数据层的发现，不是分析的省略。",
  "**单位吨收入**：方案结构层点名的「收入 ÷ 总吨位」需要按吨位加权（两列相乘再求和），本版按名拒绝（见结构层那张卡），缺口可见而不是硬算算术平均。",
  "**促销的净拉动**：未登记的促销只能剔除、不能校正，因为登记表里没有力度与起止。",
  "**门店级销量**：动销到客户粒度、不到门店，所以「连锁里哪几家店进了新配方」在本库里没有答案。",
  "**竞品实际吨位**：只有竞品渗透率这条估算，所以「抢了对手多少」只能推理，不能数出来。",
]
b["next"] = (
  "按方案的扩展决策顺序处置：**①** 把压货的 {stuffedCustomerMonths} 个客户月与未登记促销的 {unregisteredPromoMonths} 个客户月的处置写进流程；"
  "**②** 补齐 {lateRetiredCalls} 份越线提案的配方版本（唯一一处治理违规，改动成本最低）；"
  "**③** 把食谱转化率 {recipeConversionRate} 与提案周期一起挂进月度复盘——方案风险表说的「转不了应用」，只有转化率与周期能持续盯住。")

b["tables"] = [
  collections.OrderedDict([("metric", "didGpByBatch"), ("key_columns", 1),
    ("columns", ["批次", "增量贡献毛利（元）"]), ("hide_value", False),
    ("caption", "各批次逐条：上线时间不同、跑的月数也不同，所以不可直接相加比较")]),
  collections.OrderedDict([("metric", "customerStateByColor"), ("key_columns", 1),
    ("columns", ["客户状态", "客户月"]), ("hide_value", False),
    ("caption", "客户状态按月滚动：蓝灯不进结果层分母，四色之和等于客户月总数")]),
]

b["flow"] = collections.OrderedDict([
 ("kind", "flow"),
 ("legend", "单位：份。第一层问「有没有交付」，第二层问「交付后有没有被采纳」——未回既不是已拒绝也不是已交付，所以它单独一支。"),
 ("nodes", [
   collections.OrderedDict([("id", "all"), ("label", "全部提案"), ("tone", "neutral"),
     ("detail", {"message": "{proposalsTotal} 份提案（已排除影子期试跑）。漏斗的第一层是「有没有交付」，不是「有没有采纳」——交付与采纳混在一起，采纳率就没有分母可定义。", "metrics": ["proposalsTotal"], "source": "fact_proposal，排除 is_shadow"})]),
   collections.OrderedDict([("id", "delivered"), ("label", "① 已交付"), ("tone", "neutral"),
     ("detail", {"message": "{deliveredProposals} 份有交付日。未回不是已交付：没有交付日的提案既不能进分子也不能进分母。", "metrics": ["deliveredProposals"], "source": "delivered_date IS NOT NULL"})]),
   collections.OrderedDict([("id", "undelivered"), ("label", "① 未交付／未回"), ("tone", "bad"),
     ("detail", {"message": "{undeliveredProposals} 份没有交付日。这些提案的拒绝理由在数据里根本不存在，所以本板只能说「没回」。", "metrics": ["undeliveredProposals"], "source": "delivered_date IS NULL"})]),
   collections.OrderedDict([("id", "adopted"), ("label", "② 已采纳"), ("tone", "ok"),
     ("detail", {"message": "{adoptedProposals} 份已采纳，采纳率 {adoptionRate}。过程层不进验收，它的用途是解释结果层。", "metrics": ["adoptedProposals", "adoptionRate"], "source": "status_zh = 已采纳"})]),
   collections.OrderedDict([("id", "not_adopted"), ("label", "② 交付未采纳"), ("tone", "bad"),
     ("detail", {"message": "{deliveredNotAdopted} 份交付但未采纳。与已采纳之和必须等于已交付——这条恒等式由门禁复算。", "metrics": ["deliveredNotAdopted"], "source": "delivered_date IS NOT NULL 且 status_zh ≠ 已采纳"})]),
 ]),
 ("links", [
   collections.OrderedDict([("from", "all"), ("to", "delivered"), ("metric", "deliveredProposals")]),
   collections.OrderedDict([("from", "all"), ("to", "undelivered"), ("metric", "undeliveredProposals")]),
   collections.OrderedDict([("from", "delivered"), ("to", "adopted"), ("metric", "adoptedProposals")]),
   collections.OrderedDict([("from", "delivered"), ("to", "not_adopted"), ("metric", "deliveredNotAdopted")]),
 ]),
])
d["briefing"] = b

d["kpis"] = [collections.OrderedDict([("metric", m), ("group", g), ("label", l), ("note", n)])
             for m, g, l, n in kpis]

panels = [
 # ── ① 判定
 collections.OrderedDict([("id", "verdict_map"), ("kind", "composition"), ("section", S1), ("section_hint", H1),
   ("title", "判定依据：客户状态分布"), ("question", "判定要看的那批客户，按月分在四色里各有多少？"),
   ("metric", "customerStateByColor"), ("null_label", "（未判定）"),
   ("hovertip", "四色之和 = 客户月总数（守恒，门禁复算）"),
   ("note", "方案把判定写成条件式（成功 / 有条件成功 / 未达 / 必须停），而判定要看的客户是按月分四色滚动的，**其中蓝灯不进结果层分母**。这张图不是判定本身，是判定的对象。**蓝灯（客户没空 / 产出低 / 隔月拜访）按方案不进结果层分母**，所以结果层的分母不是「全部客户 × 全部月份」；方案还要求区域经理对蓝灯说明理由与下一步、经营会确认。四色之和应等于客户月总数——本版没有为这个分母单列指标，所以这条守恒是**没有门禁看着的**，读的时候留个心。")]),
 # ── ② 结果层
 collections.OrderedDict([("id", "gp_by_batch"), ("kind", "composition"), ("section", S2), ("section_hint", H2),
   ("title", "增量贡献毛利落在哪个批次"), ("question", "{didIncrementalGp} 元里，各批次分别占多少？"),
   ("metric", "didGpByBatch"), ("null_label", "（未判定）"),
   ("hovertip", "各批次之和 = 全期增量（守恒，门禁复算）"),
   ("note", "各批上线时间不同，所以这个图不是「批次之间谁更好」，而是「增量分布在什么时间段上」。早期批次跑满全年、末批只跑了部分月份——**直接比较会得出错误结论**；方案还要求终评声明「末批没有同期对照」这个局限。")]),
 collections.OrderedDict([("id", "gp_by_month"), ("kind", "series"), ("render", "line"), ("section", S2), ("section_hint", H2),
   ("title", "增量贡献毛利按月"), ("question", "增量是按月稳定产出，还是集中在某几个月？"),
   ("metric", "didGpByMonth"),
   ("note", "按月的口径是「所有已上线批次的当月增量之和」，所以月份越往后参与的批次越多、这个数天然走高。**它不能用来判断效果是否在增强**：竖线是各批上线时点，开头那段是校准期，方案明确不作检讨。")]),
 # ── ③ 结构层
 collections.OrderedDict([("id", "tonnage_mix"), ("kind", "composition"), ("section", S3), ("section_hint", H3),
   ("title", "三品类动销吨位构成"), ("question", "{allTonnage} MT 里，稀奶油占多少？"),
   ("metric", "tonnageByCategory"), ("null_label", "（未判定）"),
   ("hovertip", "各品类之和 = 总吨位（守恒，门禁复算）"),
   ("note", "稀奶油占比是结构层最直接的那个数，因为它是「同一批客户里稀奶油越卖越多」的证据。**分母是三品类的动销合计**，不是全部营业额，也不是出货——出货含压货。")]),
 collections.OrderedDict([("id", "cream_trend"), ("kind", "series"), ("render", "line"), ("section", S3), ("section_hint", H3),
   ("title", "稀奶油动销吨位按月"), ("question", "稀奶油吨位在上线前后是怎么变的？"),
   ("metric", "creamTonnageByMonth"),
   ("note", "这是领先信号的时间形状：结果层的增量要等批次上线才计入，而稀奶油吨位当月就能看出来。若上线之后没有抬升，说明扩品没发生，后面的增量数字就该被质疑。")]),
 # ── ④ 过程层
 collections.OrderedDict([("id", "depth_mix"), ("kind", "ranked"), ("section", S4), ("section_hint", H4),
   ("title", "提案按深度分布"), ("question", "{proposalsTotal} 份提案里，深案与浅案各多少？"),
   ("metric", "proposalsByDepth"),
   ("note", "**先看分布再看采纳率。** 方案按客户分层分配提案深度：高价值客户走全案，低价值走简案。深案与浅案的采纳率不在同一量级，混在一起算出的采纳率会得出「提案质量一般」的错误结论。")]),
 collections.OrderedDict([("id", "cycle_by_month"), ("kind", "series"), ("render", "line"), ("section", S4), ("section_hint", H4),
   ("title", "提案周期按月"), ("question", "从发起到交付，提案要多久？"),
   ("metric", "proposalCycleByMonth"),
   ("note", "方案对提案周期的定义是「发起至交付天数」。它是判定「有条件成功」时要一起看的指标：增量达下沿而提案周期变长，说明瓶颈在产能而不是需求，处置是补产能而不是扩场景。")]),
 collections.OrderedDict([("id", "visit_eff"), ("kind", "series"), ("render", "line"), ("section", S4), ("section_hint", H4),
   ("title", "有效拜访率按月"), ("question", "拜访里有多少是有效的？"),
   ("metric", "effectiveVisitRateByMonth"),
   ("note", "方案把拜访率与有效拜访率都列进过程层，**两者的差就是「跑了但没谈成事」的部分**。拜访次数含重复录入的行，有效拜访率是剔除之后的口径；不看这个数，拜访勤奋与拜访有效会被混为一谈。")]),
 collections.OrderedDict([("id", "conversion"), ("kind", "kpi"), ("section", S4), ("section_hint", H4),
   ("title", "食谱转化率：上架不等于转化"), ("question", "{judgedProposals} 份到期判定里，有多少真正转化了？"),
   ("metric", "recipeConversionRate"),
   ("hovertip", "分母是已判定的提案，不是全部提案"),
   ("note", "方案第四节：转化判定按期满才做，所以分母是 {judgedProposals} 份而不是 {proposalsTotal} 份；没到期的不该进分母，否则这个率永远偏低。**四信号齐备才算转化**——客户把配方放上菜单但卖不动，销量信号就不成立。已转化 {convertedProposals} 份。")]),
 # ── ⑤ 数据层
 collections.OrderedDict([("id", "trust_stuffed"), ("kind", "kpi"), ("section", S5), ("section_hint", H5),
   ("title", "压货：出货比动销多出来的那些客户月"), ("question", "有多少客户月的出货显著高于动销？"),
   ("metric", "stuffedCustomerMonths"),
   ("hovertip", "超过阈值即计入；这是吨位只从动销取的理由"),
   ("note", "**压货的处置是口径选择，不是数据清洗**：本板所有吨位都从动销取，所以压货不影响结构层与结果层。若有人改用出货复算，这些 {stuffedCustomerMonths} 个客户月会把结果层虚高。方案还要求压货排除规则与独立复核人。")]),
 collections.OrderedDict([("id", "trust_promo"), ("kind", "kpi"), ("section", S5), ("section_hint", H5),
   ("title", "未登记促销：有折扣、促销表里却没有"), ("question", "有多少客户月有折扣但没有促销登记？"),
   ("metric", "unregisteredPromoMonths"), ("hovertip", "只能剔除，不能校正"),
   ("note", "方案对促销的处置不是禁止，而是**促销登记 + 促销与非促销拆分比对**。这些没登记的折扣只能剔除、不能还原：登记表里没有力度与起止，无法把有促销与没促销拆开。")]),
 collections.OrderedDict([("id", "trust_recon"), ("kind", "kpi"), ("section", S5), ("section_hint", H5),
   ("title", "三源对账：对不上的地方有几处"), ("question", "三组源之间有几处偏差超过阈值？"),
   ("metric", "flaggedReconRows"), ("hovertip", "粒度是「月 × 源对」，不按月份去重"),
   ("note", "同组源在同月的告警算一处，月中多组源同时告警就是多处。**所以这个数不能按月份去重**——去重会把多处对不上压成一处。方案把「任一数据源被证实系统性失真」列为唯一的硬停条件，所以这一节的门槛比别处高。")]),
 # ── ⑥ 治理
 collections.OrderedDict([("id", "gov_retired"), ("kind", "kpi"), ("section", S6), ("section_hint", H6),
   ("title", "配方库治理：退役版本还在被引用"), ("question", "有几份提案在配方退役之后仍然引用退役版本？"),
   ("metric", "lateRetiredCalls"), ("hovertip", "违规判据是「退役之后仍引用」，不是「引用退役版本」"),
   ("note", "配方库在役物料行 {inForceRecipeLines} 条。**{retiredBomCalls} 份提案引用了退役版本，其中只有 {lateRetiredCalls} 份越线**——其余提案发起于退役之前，属于合法历史。方案要求配方按月回顾（新增 / 修订 / 退役），条目要带来源、适用条件与失败案例。")]),
]
d["panels"] = panels

d["identities"] = [
  collections.OrderedDict([("label", "品类吨位之和 = 总吨位"), ("grouped", "tonnageByCategory"), ("whole", "allTonnage"), ("width", 1)]),
  collections.OrderedDict([("label", "各批次增量毛利之和 = 全期增量毛利"), ("grouped", "didGpByBatch"), ("whole", "didIncrementalGp"), ("width", 1)]),
  collections.OrderedDict([("label", "各批次增量吨位之和 = 全期增量吨位"), ("grouped", "didMtByBatch"), ("whole", "didMtTotal"), ("width", 1)]),
  collections.OrderedDict([("label", "月度增量毛利之和 = 全期增量毛利"), ("grouped", "didGpByMonth"), ("whole", "didIncrementalGp"), ("width", 1)]),
  collections.OrderedDict([("label", "月度稀奶油吨位之和 = 稀奶油全期吨位"), ("grouped", "creamTonnageByMonth"), ("whole", "creamTonnage"), ("width", 1)]),
  collections.OrderedDict([("label", "提案按深度之和 = 提案总数"), ("grouped", "proposalsByDepth"), ("whole", "proposalsTotal"), ("width", 1)]),
]
d["no_filterable_dimension"] = True
d["_no_filterable_dimension_note"] = ("本板不做交互式筛选：批次、品类、分层都不多，任何筛选都会把样本切到个位数。"
                                      "要按渠道或分层切，正确做法是把粒度做细并落成一张新视图，那是结构改动，不是加一个下拉框。")
d["holes"] = []
d["strict_numbers"] = True
d["_strict_numbers_note"] = ("本板启用严格数字规则：页面上每个计数都必须写成占位符，中文数字同样算手打。按看板声明启用，不是全局强制。")

P = pathlib.Path("backend/features/ontology/profiles/cream_pilot/dashboard.json")
P.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("dashboard v" + str(d["version"]), "— panels", len(d["panels"]), "kpis", len(d["kpis"]),
      "identities", len(d["identities"]), "policies", len(d["policy"]))
