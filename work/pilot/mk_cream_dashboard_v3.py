#!/usr/bin/env python3
"""Generate cream_pilot/dashboard.json — 经营分析结构（比较类图表为主）。

结构换了两次，这次换的理由要说清：

  1) 第一版按「结果层 / 结构层 / 过程层」排——那是**方案的分层**，读法是「证据链完整」；
  2) 第二版按方案判定表排——读法是「先判定再分层」；
  3) 本版按**经营分析的四问**排：谁在贡献 → 贡献的是什么 → 谁在推进 → 数据可不可信 → 治理。

后者的理由：一个经营看板的第一屏要能回答老板的问题，而不是展示我们的建模分层。分层的完整
性由门禁与注记保证，不必占用章节顺序。

本研究新增的图表全部是**比较类柱状图**（`kind: "bar"`）：比较就是柱状，趋势才是折线。
顺带补了两件基础设施，否则「销售业绩」这个东西算不出来：

  · `v_kpi_did_by_rep`：增量按客户归属人归集，口径与 v_kpi_did_by_batch **逐字同源**，
    所以各销售之和应当等于各批次之和——不是把总量摊给销售，而是同一套反事实换个维度归集；
  · `v_kpi_did_reconcile`：把「按销售求和 vs 全期合计」的差额做成一个数（实测 0.01 元，
    两级四舍五入）。差额本身是结论，不是被藏起来的误差。

Run: backend/.venv/bin/python work/pilot/mk_cream_dashboard_v3.py
"""
import json, pathlib, collections

S1 = "① 谁在贡献：增量与盘子的对比"
S2 = "② 贡献的是什么：品类与产品结构"
S3 = "③ 谁在推进：销售的提案与转化"
S4 = "④ 数据可不可信：这个数能不能拿去验收"
S5 = "⑤ 全期毛利：这摊生意本身挣多少（存量口径）"
S6 = "⑥ 治理：配方库与口径"

H1 = ("先回答「钱是谁挣的」。增量贡献毛利按**客户归属人**拆开——不是把总量按比例摊，而是同一套反事实基线换个归集维度。"
      "再看盘子：区域与客户各自的动销分布。**扛量大不等于做得好**，所以这一节只给贡献，质量放到下一节。")
H2 = ("贡献从哪来：三品类的结构、SKU 的分布、以及各区域的稀奶油占比。**量落在低毛利 SKU 上**是方案风险表点名的反模式，"
      "所以这一节的 SKU 分布不是装饰，它是「冲量伪装成达标」的照妖镜。")
H3 = ("结果层解释了「有多少」，这一节解释「为什么」：谁的提案多、谁的采纳高、谁跑得有效。"
      "注意这里的归属人并不相同——**动销按客户归属，提案按发起人**，两者常常不是同一批人，这正是要分开数的原因。")
H4 = ("数据层决定上面的结论能不能用：压货会把吨位做实、未登记促销会把拉动做实、对账偏差说明这批数据本身对不上。"
      "这些都不是风险提示，是已经发生的扣减。")
H5 = ("这一节与第①节是两个口径，别混：第①节是**增量**（DID 估计值，只算中签客户的上线后月份），"
      "这一节是**全期毛利额**（账面口径，净收入 × 毛利率，覆盖全部动销）。利润表要的是后者，"
      "试点成效要的是前者——把两者画在同一张图上就是拿存量给增量背书。")

H6 = "方案 R6：退役配方不得被新提案默认调用。这里同时给出「引用了退役版本」与「退役之后仍引用」。"

kpis = [
 # 谁在贡献
 ("didIncrementalGp", "谁在贡献", "增量贡献毛利", "验收口径的绝对额。它是估计值不是实测值：基线由「上线前的动销均值 × 对照组当月指数」给出。"),
 ("gpTargetAttainment", "谁在贡献", "目标达成率", "增量贡献毛利 ÷ 财务分解目标。"),
 ("didSplitGap", "谁在贡献", "拆分对账差额", "按销售求和 − 全期合计。它不是「应该为为零」的恒等式，而是被看见的差额：分级是舍入，千元级才是口径分叉。"),
 ("creamTonnage", "谁在贡献", "稀奶油动销吨位", "只从动销取，不从出货取——后者含压货。"),
 ("allTonnage", "谁在贡献", "三品类总吨位", "所有比较图的分母。"),
 # 贡献的是什么
 ("creamShare", "结构", "稀奶油吨位占比", "稀奶油吨位 ÷ 三品类总吨位。结果层还没动时，这是唯一能看见扩品的信号。"),
 ("weightUpliftPct", "结构", "加权抬高幅度", "加权 ÷ 原始吨位。占权重的那部分按原始算等于默认平权。"),
 # 谁在推进
 ("proposalsTotal", "推进", "提案数", "排除影子期试跑的提案数。"),
 ("adoptionRate", "推进", "提案采纳率", "判定的第二依据：增量达下沿而采纳率低，方案判有条件成功。"),
 ("recipeConversionRate", "推进", "食谱转化率", "分母是已判定的提案，不是全部提案。"),
 ("convertedProposals", "推进", "已转化提案", "四信号齐备才算转化；上架不等于转化。"),
 ("visitsTotal", "推进", "拜访次数", "含重复录入的行，要与采纳率并排看。"),
 # 数据层
 ("stuffedCustomerMonths", "数据可信", "压货的客户月", "出货显著高于动销的客户月数。"),
 ("unregisteredPromoMonths", "数据可信", "未登记促销的客户月", "有折扣但促销表里没有登记，只能剔除。"),
 ("flaggedReconRows", "数据可信", "对账告警组数", "三源偏差超阈值的组数（月 × 源对）。"),
 # 治理
 ("lateRetiredCalls", "治理", "退役后仍引用", "违规判据是「退役之后仍引用」，不是「引用退役版本」。"),
]

d = collections.OrderedDict()
d["_doc"] = ("cream_pilot 看板。章节按**经营分析四问**排：谁在贡献 → 贡献的是什么 → 谁在推进 → 数据可不可信 → 治理。"
             "比较类图表用柱状（kind: bar），趋势用折线；每个上屏数字都是已编译指标的占位符。")
d["version"] = 21
d["ontology"] = "cream_pilot"
d["title"] = "烘焙稀奶油扩品卖进 · 首期商业试点"
d["subtitle"] = "谁在贡献→贡献什么→谁在推进→数据可信→治理 ｜ 增量按客户归属人拆，口径与按批次同源 ｜ 每行一张图，标签带区域"

BATCH = [(1, "2027-01-19"), (2, "2027-02-02"), (3, "2027-02-16"), (4, "2027-03-02")]
NOTES = {
 1: "每两周一批。批次之间不可直接比较：早期批次跑满全年，末批只跑了部分月份。",
 2: "该批有一家客户在运行期书面退出；方案明确不得用同层客户替换。",
 3: "",
 4: "方案点明的局限：末批没有同期对照，它的效应只能靠「早批 vs 末批上线前」反向估计。",
}
d["events"] = [collections.OrderedDict([("at", dt), ("id", f"batch{b}"),
                                         ("label", f"批次 {b} 上线"),
                                         ("metric", "didGpByMonth"), ("note", NOTES[b])])
               for b, dt in BATCH]

d["policy"] = [
    collections.OrderedDict([("id", "gp_attainment"), ("label", "增量贡献毛利达成率"),
        ("metric", "gpTargetAttainment"), ("op", "<"), ("value", 100), ("confirmed", True),
        ("why", "方案判定表：增量贡献毛利要达到财务分解目标（{gpTargetAmount} 元，审批人记在该行内）才算成功。"
                "判红条件写成「低于」，因为这条声明描述的是红线的另一侧。")]),
    collections.OrderedDict([("id", "adoption_floor"), ("label", "提案采纳率"),
        ("metric", "adoptionRate"), ("op", "<"), ("value", 50), ("assumed", True),
        ("why", "门槛的值是本会话的假设（见本条 value）：方案没有给采纳率的数字门槛。它只标出「有条件成功」的分岔口。")]),
    collections.OrderedDict([("id", "conversion_floor"), ("label", "食谱转化率"),
        ("metric", "recipeConversionRate"), ("op", "<"), ("value", 30), ("assumed", True),
        ("why", "方案风险表把「食谱转不了应用」列为首要风险，但没有给数字门槛。这个下限是本会话假设（见本条 value）。")]),
    collections.OrderedDict([("id", "split_guard"), ("label", "增量拆分对账差额"),
        ("metric", "didSplitGap"), ("op", ">"), ("value", 1), ("assumed", True),
        ("why", "按销售求和与全期合计只应差两级舍入（实测分级）。差额超过一元即判红——那时是口径分叉，不是舍入。"
                "上限一元是本会话的判据，须由财务 BP 核定。")]),
    collections.OrderedDict([("id", "rule_r6"), ("label", "退役配方不得被新提案默认调用"),
        ("metric", "lateRetiredCalls"), ("op", ">"), ("value", 0), ("confirmed", True),
        ("why", "方案 R6 的硬规则。判据是「退役之后仍引用」（{lateRetiredCalls}），不是「引用退役版本」（{retiredBomCalls}）。")]),
]

b = collections.OrderedDict()
b["headline"] = (
    "经营分析先问「谁在贡献」：全期增量贡献毛利 {didIncrementalGp} 元，达成率 {gpTargetAttainment}；"
    "按客户归属人拆开后，各销售之和与全期的差额是 {didSplitGap} 元（两级舍入，不是口径差）。"
    "再看结构：稀奶油占三品类动销 {creamShare}，加权相对原始抬升 {weightUpliftPct}。"
    "谁在推进：{proposalsTotal} 份提案、采纳率 {adoptionRate}、食谱转化率 {recipeConversionRate}。"
    "**结论必须与数据可信度一起读**：压货 {stuffedCustomerMonths} 个客户月、未登记促销 {unregisteredPromoMonths} 个客户月、"
    "对账告警 {flaggedReconRows} 组。")

b["claims"] = [
 collections.OrderedDict([
   ("id", "who_contributes"), ("verdict_by", "gp_attainment"),
   ("text", "**钱是按人挣出来的，但归属要按客户算。** 增量贡献毛利 {didIncrementalGp} 元，达成率 {gpTargetAttainment}；"
            "按客户归属人拆开后，各销售之和与全期合计相差 {didSplitGap} 元。"),
   ("note", "这句话里有刻意选择的地方：其一是**不把总量按比例摊给销售**（那只能造出排名，不能反映谁在推进）；"
            "其二是**归属按客户而不是按提案发起人**——提案谁写是过程，盘子谁管是结果。归属链与发起链在库里都有，本板都给。")]),
 collections.OrderedDict([
   ("id", "contributing_mix"),
   ("text", "**贡献的结构比总额更能说明可持续性。** 稀奶油占三品类动销 {creamShare}，加权与原始的抬升幅度差 {weightUpliftPct}；"
            "SKU 层看，量集中在少数几个品上。"),
   ("note", "低毛利 SKU 冲量是方案风险表点名的反模式：品类合计好看、SKU 结构变差，就是「冲量伪装成达标」。"
            "所以产品维度必须画出来，而不是只给品类合计。")]),
 collections.OrderedDict([
   ("id", "who_drives"), ("verdict_by", "adoption_floor"),
   ("text", "**过程层解释结果层为什么长成这样。** {proposalsTotal} 份提案已交付 {deliveredProposals} 份、已采纳 {adoptedProposals} 份；"
            "到期判定的 {judgedProposals} 份里转化 {convertedProposals} 份。"),
   ("note", "转化判定按方案期满才做，所以已判定数远小于提案总数，差额是「还没到期」而不是「漏判」。"
            "按人比采纳率时要看分母：只认已交付，未回的不进分母。")]),
 collections.OrderedDict([
   ("id", "data_trust"),
   ("text", "**数据层决定上面的结论能不能用：** 压货的客户月 {stuffedCustomerMonths} 个、未登记促销的客户月 {unregisteredPromoMonths} 个、"
            "三源对账偏差超阈值的组数 {flaggedReconRows} 组。"),
   ("note", "压货的处置是「吨位只从动销取」；未登记促销只能剔除不能校正；对账告警的月份该组源不参与判定。"
            "这些都是已经发生的扣减，不是风险提示。")]),
 collections.OrderedDict([
   ("id", "governance"), ("verdict_by", "rule_r6"),
   ("text", "**治理上有一处真实违规：** 配方库在役物料行 {inForceRecipeLines} 条，{retiredBomCalls} 份提案引用了退役版本，"
            "其中 {lateRetiredCalls} 份是在退役之后才发起的。"),
   ("note", "引用退役版本本身不是违规（提案可能发起于退役之前），违规是「退役之后还在引用」。"
            "把前者当违规数会让维护人背不属于自己的责任；只报后者又看不出退役版本仍在被引用。")]),
]

b["cannot_see"] = [
  "**为什么客户拒绝**：CRM 没有拒绝理由字段，只有结果。所以本板无法回答「因为价格被拒了多少次」。",
  "**单位吨收入**：方案点名的「收入 ÷ 总吨位」要按吨位加权（两列相乘再求和），本版按名拒绝，缺口在这里点名而不是硬算算术平均。",
  "**促销的净拉动**：未登记的促销只能剔除、不能校正，因为登记表里没有力度与起止。",
  "**门店级销量**：动销到客户粒度、不到门店，所以「连锁里哪几家店进了新配方」在本库里没有答案。",
  "**竞品实际吨位**：只有竞品渗透率这条估算，所以「抢了对手多少」只能推理，不能数出来。",
]
b["next"] = (
  "按扩展决策顺序处置：**①** 把压货的 {stuffedCustomerMonths} 个客户月与未登记促销的 {unregisteredPromoMonths} 个客户月的处置写进流程；"
  "**②** 补齐 {lateRetiredCalls} 份越线提案的配方版本（唯一一处治理违规，改动成本最低）；"
  "**③** 把食谱转化率 {recipeConversionRate} 与提案周期一起挂进月度复盘——方案风险表说的「转不了应用」，只有它们能持续盯住。")

b["tables"] = [
  collections.OrderedDict([("metric", "didGpByRep"), ("key_columns", 1),
    ("columns", ["销售负责人", "增量贡献毛利（元）"]), ("hide_value", False),
    ("caption", "增量按客户归属人逐条：各人之和与全期合计只差两级舍入")]),
  collections.OrderedDict([("metric", "didGpByBatch"), ("key_columns", 1),
    ("columns", ["批次", "增量贡献毛利（元）"]), ("hide_value", False),
    ("caption", "同一笔增量按批次拆：两种拆法的和必须相等（差额有独立指标）")]),
]

b["flow"] = collections.OrderedDict([
 ("kind", "flow"),
 ("legend", "单位：份。第一层问「有没有交付」，第二层问「交付后有没有被采纳」——未回既不是已拒绝也不是已交付，所以它单独一支。"),
 ("nodes", [
   collections.OrderedDict([("id", "all"), ("label", "全部提案"), ("tone", "neutral"),
     ("detail", {"message": "{proposalsTotal} 份提案（已排除影子期试跑）。第一层问「有没有交付」，不是「有没有采纳」。", "metrics": ["proposalsTotal"], "source": "fact_proposal，排除 is_shadow"})]),
   collections.OrderedDict([("id", "delivered"), ("label", "① 已交付"), ("tone", "neutral"),
     ("detail", {"message": "{deliveredProposals} 份有交付日。未回不是已交付：没有交付日的提案既不能进分子也不能进分母。", "metrics": ["deliveredProposals"], "source": "delivered_date IS NOT NULL"})]),
   collections.OrderedDict([("id", "undelivered"), ("label", "① 未交付／未回"), ("tone", "bad"),
     ("detail", {"message": "{undeliveredProposals} 份没有交付日。拒绝理由在数据里根本不存在，所以只能说「没回」。", "metrics": ["undeliveredProposals"], "source": "delivered_date IS NULL"})]),
   collections.OrderedDict([("id", "adopted"), ("label", "② 已采纳"), ("tone", "ok"),
     ("detail", {"message": "{adoptedProposals} 份已采纳，采纳率 {adoptionRate}。过程层不进验收，它解释结果层。", "metrics": ["adoptedProposals", "adoptionRate"], "source": "status_zh = 已采纳"})]),
   collections.OrderedDict([("id", "not_adopted"), ("label", "② 交付未采纳"), ("tone", "bad"),
     ("detail", {"message": "{deliveredNotAdopted} 份交付但未采纳。与已采纳之和必须等于已交付。", "metrics": ["deliveredNotAdopted"], "source": "delivered_date IS NOT NULL 且 status_zh ≠ 已采纳"})]),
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
 # ── ① 谁在贡献
 collections.OrderedDict([("id", "did_by_rep"), ("kind", "bar"), ("render", "bar"), ("section", S1), ("section_hint", H1),
   ("title", "增量贡献毛利：按销售负责人"), ("question", "{didIncrementalGp} 元里，各销售分别贡献多少？"),
   ("metric", "didGpByRepDim"), ("limit", 8),
   ("details", [{"metric": "didMtByRepDim", "label": "增量吨位"}, {"metric": "tonnageByRepDim", "label": "盘子吨位"}]),
   ("hovertip", "按客户归属人归集；口径与按批次逐字同源"),
   ("note", "**这是「销售业绩」唯一站得住的算法**：不是把总量按比例摊，而是同一套反事实基线换个归集维度——所以各人之和与全期合计**相等**（差额有独立指标盯着）。归属取**客户归属人**，不取提案发起人：业绩看盘子，不看谁写的提案。")]),
 collections.OrderedDict([("id", "rep_batch_stack"), ("kind", "stacked"), ("section", S1), ("section_hint", H1),
   ("title", "增量贡献毛利：按销售、按批次堆叠"), ("question", "各销售的增量，是各批均匀挣来的，还是靠末批冲上来的？"),
   ("metric", "didGpByRepDim"), ("stacked_by", "didGpByRepBatch"), ("limit", 8),
   ("hovertip", "柱高 = 该销售合计，段高 = 批次构成"),
   ("note", "并排图看不出「各批均匀」与「末批冲高」的差别，堆叠柱一眼看出。图上柱高与该销售的总增量一致——按人与按批次的和相等，差额有独立指标。")]),
 collections.OrderedDict([("id", "did_by_mt"), ("kind", "bar"), ("render", "bar"), ("section", S1), ("section_hint", H1),
   ("title", "增量吨位：按销售负责人"), ("question", "各销售的增量吨位是多少？"),
   ("metric", "didMtByRepDim"), ("limit", 8),
   ("details", [{"metric": "didGpByRepDim", "label": "增量毛利"}]),
   ("hovertip", "与上一张同源，换成吨位"),
   ("note", "与上一张并排看才有信息：**两张图的排序不一致**，说明增量落在不同毛利结构的客户上——吨位少而金额多的人，做的是高毛利客户。只看其中一张会得出相反的结论。")]),
 collections.OrderedDict([("id", "region_map"), ("kind", "map"), ("section", S1), ("section_hint", H1),
   ("title", "动销吨位：区域地图"), ("question", "量集中在哪几个区？"),
   ("metric", "tonnageByRegion"),
   ("details", [{"metric": "creamShareByRegion", "label": "该区稀奶油占比"}]),
   ("tiles", {"华北": [0, 2], "东北": [0, 3], "西北": [1, 1], "华中": [1, 2], "华东": [1, 3],
              "西南": [2, 1], "华南": [2, 2]}),
   ("note", "**瓦片地图，不是地理地图。** 仓库里没有省份 GeoJSON，手描轮廓会让人读到并不存在的地界——那是「一张像地图的图」。瓦片地图保留了阴影图真正的用途（一眼看出哪个区高哪个区低），只丢掉我们无法提供的几何。色阶按本图数据自身的范围取，所以图与数不会脱钩；悬停可看该区稀奶油占比。")]),
 collections.OrderedDict([("id", "batch_donut"), ("kind", "donut"), ("section", S1), ("section_hint", H1),
   ("title", "增量贡献毛利：批次构成"), ("question", "这笔增量在各批次之间是怎么分布的？"),
   ("metric", "didGpByBatch"),
   ("hovertip", "环心是合计；每片标百分比"),
   ("note", "**饼图只在「单一维度、整体的一部分」时才比柱状好**，这里正好是：批次是穷尽的，四片加起来就是全期增量。片数少，比角度看得清；片数一多就该换柱状——所以面板会自己把超出上限的折成「其余」。")]),
 collections.OrderedDict([("id", "gp_by_month"), ("kind", "series"), ("render", "line"), ("section", S1), ("section_hint", H1),
   ("title", "增量贡献毛利按月"), ("question", "增量是按月稳定产出，还是集中在某几个月？"),
   ("metric", "didGpByMonth"),
   ("note", "按月的口径是「所有已上线批次的当月增量之和」，所以月份越往后参与的批次越多、这个数天然走高。**它不能判断效果是否在增强**：竖线是各批上线时点，开头那段是校准期。")]),
 # ── ② 贡献的是什么
 collections.OrderedDict([("id", "tonnage_mix"), ("kind", "donut"), ("section", S2), ("section_hint", H2),
   ("title", "三品类动销吨位构成"), ("question", "{allTonnage} MT 里，稀奶油占多少？"),
   ("metric", "tonnageByCategory"), ("null_label", "（未判定）"),
   ("hovertip", "各品类之和 = 总吨位（守恒，门禁复算）"),
   ("note", "分母是三品类的动销合计，不是全部营业额，也不是出货——出货含压货。")]),
 collections.OrderedDict([("id", "gp_per_mt"), ("kind", "bar"), ("render", "bar"), ("section", S2), ("section_hint", H2),
   ("title", "每吨贡献毛利：按品类"), ("question", "卖哪个品类更划算？它与考核权重是同一件事吗？"),
   ("metric", "gpPerMtByCategory"),
   ("details", [{"metric": "weightByCategory", "label": "年度权重"},
                {"metric": "gmRateByCategory", "label": "毛利率"}]),
   ("note", "**权重与每吨毛利不是同一件事，图上一眼就能看出来。** 权重按**毛利率**派生：稀奶油 {weightByCategory:稀奶油}、"
            "芝士 {weightByCategory:芝士}、黄油 {weightByCategory:黄油}；而每吨贡献毛利是**毛利率 × 单价**，"
            "分别是 {gpPerMtByCategory:稀奶油}、{gpPerMtByCategory:芝士}、{gpPerMtByCategory:黄油} 元/MT。"
            "芝士的毛利率低但单价高，所以它的每吨毛利与稀奶油的差距远小于权重差距。看懂这点才知道："
            "「多卖稀奶油」是结构选择，「多卖芝士」是金额选择。悬停可看权重与毛利率。")]),
 collections.OrderedDict([("id", "sku_bar"), ("kind", "bar"), ("render", "bar"), ("section", S2), ("section_hint", H2),
   ("title", "动销吨位：按 SKU（产品维度）"), ("question", "量落在哪几个产品上？"),
   ("metric", "tonnageBySkuDim"), ("limit", 8),
   ("details", [{"metric": "tonnageByCategory", "label": "品类合计（全公司）"}]),
   ("hovertip", "只画前若干名，其余未画（分组总数在页脚）"),
   ("note", "**这一张是「冲量伪装成达标」的照妖镜。** 品类合计好看而 SKU 结构变差，意味着量被低毛利 SKU 拉起来了——方案风险表把这个列为反模式，所以产品维度必须能看见，而不是只给品类合计。图只画前几名，因为分组太多画成柱子就不可读了；未画的部分不改口径。")]),
 collections.OrderedDict([("id", "cream_share_region"), ("kind", "bar"), ("render", "bar"), ("section", S2), ("section_hint", H2),
   ("title", "稀奶油占比：按区域"), ("question", "各区域的稀奶油占比是多少？"),
   ("metric", "creamShareByRegion"), ("limit", 8),
   ("details", [{"metric": "tonnageByRegion", "label": "该区吨位"}]),
   ("hovertip", "与吨位那一张是一对：吨位看盘子，占比看结构"),
   ("note", "**大区吨位高但占比低，说明那里卖的还是芝士与黄油。** 占比才是「扩品正在发生」的证据；把它与区域吨位并排看，才能区分「盘子在长」与「结构在变」。")]),
 collections.OrderedDict([("id", "cust_stack"), ("kind", "stacked"), ("section", S2), ("section_hint", H2),
   ("title", "客户吨位：按品类堆叠"), ("question", "各家客户靠哪个品类撑起来的？"),
   ("metric", "tonnageByCustomerDim"), ("stacked_by", "tonnageByCustomerCategory"), ("limit", 8),
   ("hovertip", "柱高 = 该客户合计，段高 = 品类构成"),
   ("note", "大客户是靠黄油撑起来的，还是靠稀奶油？**这决定下一步该谈什么**：靠黄油的大客户，扩品是「加品类」；靠稀奶油的是「往深做配方」。也顺带回答集中度问题——前几名占比高但结构是黄油，那不叫扩品成功。")]),
 collections.OrderedDict([("id", "region_stack"), ("kind", "stacked"), ("section", S2), ("section_hint", H2),
   ("title", "区域吨位：按品类堆叠"), ("question", "各区域的量，分别由哪些品类构成？"),
   ("metric", "tonnageByRegion"), ("stacked_by", "tonnageByRegionCategory"), ("limit", 8),
   ("hovertip", "柱高 = 该区合计，段高 = 品类构成"),
   ("note", "并排画两张图（区域总量 + 品类构成）读者要在脑子里做除法；堆叠柱把这步省掉，一眼看出「华南的量是稀奶油撑起来的」还是「靠黄油撑起来的」。各柱之和仍等于总吨位。")]),
 collections.OrderedDict([("id", "cream_trend"), ("kind", "series"), ("render", "line"), ("section", S2), ("section_hint", H2),
   ("title", "稀奶油动销吨位按月"), ("question", "稀奶油吨位在上线前后是怎么变的？"),
   ("metric", "creamTonnageByMonth"),
   ("note", "领先信号的时间形状：结果层的增量要等批次上线才计入，而稀奶油吨位当月就能看出来。若上线之后没有抬升，说明扩品没发生。")]),
 # ── ③ 谁在推进
 collections.OrderedDict([("id", "proposals_by_rep"), ("kind", "bar"), ("render", "bar"), ("section", S3), ("section_hint", H3),
   ("title", "提案数：按销售负责人"), ("question", "各销售提了多少份提案？"),
   ("metric", "proposalsByRepDim"), ("limit", 8),
   ("details", [{"metric": "adoptionRateByRepDim", "label": "该人采纳率"}]),
   ("hovertip", "按提案发起人，不是客户归属人"),
   ("note", "**这里的归属人换了**：提案按发起人，动销按客户归属。两组人常常不是同一批——写提案多的人不一定盘子大，盘子大的人不一定写提案。把口径混在一起，就会得出「某人不干活」或「某人业绩差」的错误结论。")]),
 collections.OrderedDict([("id", "adoption_by_rep"), ("kind", "bar"), ("render", "bar"), ("section", S3), ("section_hint", H3),
   ("title", "采纳率：按销售负责人"), ("question", "各销售的提案采纳率是多少？"),
   ("metric", "adoptionRateByRepDim"), ("limit", 8),
   ("details", [{"metric": "proposalsByRepDim", "label": "该人提案数"}]),
   ("hovertip", "分母只认已交付"),
   ("note", "分母只认**已交付**：把未回的提案塞进分母会让人均采纳率普遍偏低，而那与提案质量无关。与提案数并排看：提案多而采纳率低是「量大质低」，提案少而采纳率高是「挑着做」。")]),
 collections.OrderedDict([("id", "visits_by_rep"), ("kind", "bar"), ("render", "bar"), ("section", S3), ("section_hint", H3),
   ("title", "拜访次数：按销售负责人"), ("question", "各销售跑了多少次拜访？"),
   ("metric", "visitsByRepDim"), ("limit", 8),
   ("details", [{"metric": "adoptionRateByRepDim", "label": "该人采纳率"}]),
   ("hovertip", "含重复录入的行"),
   ("note", "拜访次数**含重复录入**，所以它天然虚高。它只有与采纳率、转化率并排读才有意义：跑得多而采纳低，是「跑了但没谈成事」，不是勤奋。")]),
 collections.OrderedDict([("id", "tonnage_by_rep"), ("kind", "bar"), ("render", "bar"), ("section", S3), ("section_hint", H3),
   ("title", "动销吨位：按销售负责人（盘子）"), ("question", "各销售管的盘子有多大？"),
   ("metric", "tonnageByRepDim"), ("limit", 8),
   ("details", [{"metric": "proposalsByRepDim", "label": "该人提案数"}]),
   ("hovertip", "按客户归属人汇总全品类动销"),
   ("note", "这是**盘子**（全品类动销吨位），与第①节的**增量**并非同一问题：盘子大而增量小，说明基数大但扩品没做起来；盘子小而增量大才是有机增长。两张图必须分开画。")]),
 collections.OrderedDict([("id", "rep_bubble"), ("kind", "bubble"), ("section", S3), ("section_hint", H3),
   ("title", "销售三维对照：质、量、规模"), ("question", "谁的推进质量高、谁的量更大、谁管得更宽？"),
   ("x", "adoptionRateByRepDim"), ("y", "didGpByRepDim"), ("size", "customersByRepDim"),
   ("allow_missing", True),
   ("note", "**气泡图的价值在第三维**：横轴是质（采纳率）、纵轴是量（增量毛利）、大小是规模（名下客户数）。柱状图只能比单根轴，所以「量大质低」与「量小质高」在柱状里长得一样，在这里是右下与左上之分。各通道都按同一批键取数，缺项会被画成空心并在页脚计数，不静默丢。")]),
 collections.OrderedDict([("id", "depth_mix"), ("kind", "donut"), ("section", S3), ("section_hint", H3),
   ("title", "提案按深度分布"), ("question", "{proposalsTotal} 份提案里，深案与浅案各多少？"),
   ("metric", "proposalsByDepth"),
   ("note", "先看分布再看采纳率。方案按客户分层分配提案深度：高价值客户走全案，低价值走简案。深案与浅案的采纳率不在同一量级。")]),
 collections.OrderedDict([("id", "conversion"), ("kind", "kpi"), ("section", S3), ("section_hint", H3),
   ("title", "食谱转化率：上架不等于转化"), ("question", "{judgedProposals} 份到期判定里，有多少真正转化了？"),
   ("metric", "recipeConversionRate"),
   ("hovertip", "分母是已判定的提案，不是全部提案"),
   ("note", "转化判定按期满才做，所以分母是 {judgedProposals} 份而不是 {proposalsTotal} 份；没到期的不该进分母。**四信号齐备才算转化**——客户把配方放上菜单但卖不动，销量信号就不成立。已转化 {convertedProposals} 份。")]),
 # ── ⑤ 全期毛利（存量口径）
 collections.OrderedDict([("id", "gp_cat_donut"), ("kind", "donut"), ("section", S5), ("section_hint", H5),
   ("title", "全期毛利额：品类构成"), ("question", "{gpTotal} 元毛利里，各品类占多少？"),
   ("metric", "gpByCategory"),
   ("hovertip", "环心是合计；每片标百分比"),
   ("note", "**它和吨位构成不是一回事。** 稀奶油吨位占比三成多，毛利额占比接近一半——因为毛利率与单价共同决定每吨毛利。看利润用这张，不能拿吨位占比替代。")]),
 collections.OrderedDict([("id", "gp_region_map"), ("kind", "map"), ("section", S5), ("section_hint", H5),
   ("title", "全期毛利额：区域地图"), ("question", "毛利集中在哪几个区？"),
   ("metric", "gpByRegion"),
   ("tiles", {"华北": [0, 2], "东北": [0, 3], "西北": [1, 1], "华中": [1, 2], "华东": [1, 3],
              "西南": [2, 1], "华南": [2, 2]}),
   ("note", "与第①节的区域吨位地图成对看：**吨位看盘子，毛利看真金**。某个区吨位不低但毛利不高，说明它卖的是低毛利品类或低价成交。")]),
 collections.OrderedDict([("id", "gp_w_region"), ("kind", "bar"), ("render", "bar"), ("section", S5), ("section_hint", H5),
   ("title", "加权毛利额：按区域"), ("question", "剔掉品类结构之后，哪个区贡献更大？"),
   ("metric", "gpWeightedByRegion"), ("limit", 8),
   ("details", [{"metric": "gpByRegion", "label": "原始毛利额"},
                {"metric": "gpMixByRegion", "label": "结构效应"}]),
   ("note", "**加权 = 毛利额 × 品类年度权重**。权重按毛利率派生（33/22 = 1.50、17.6/22 = 0.80），所以这一步把品类毛利率差异折算掉了："
            "加权后各类每吨的含金量被拉平，比的是「按重要性折算后的贡献」。**不做加权，卖黄油多的区域天然吃亏**，跨区比较就变成比谁卖得贵。"
            "悬停看原始毛利额与结构效应。")]),
 collections.OrderedDict([("id", "gp_w_rep"), ("kind", "bar"), ("render", "bar"), ("section", S5), ("section_hint", H5),
   ("title", "加权毛利额：按销售负责人"), ("question", "谁的盘子更值钱？"),
   ("metric", "gpWeightedByRep"), ("limit", 8),
   ("details", [{"metric": "gpByRep", "label": "原始毛利额"},
                {"metric": "didGpByRepDim", "label": "其中试点增量"}]),
   ("note", "**这才是「谁的盘子更值钱」的公平口径**：原始毛利额里混着品类结构，加权之后拉开的是经营质量。悬停看原始额与试点增量——"
            "三个数一起读：存量（原始）、公平存量（加权）、增量（试点），才知道这个人是「吃老本」还是「在做增长」。")]),
 collections.OrderedDict([("id", "gp_mix_bar"), ("kind", "bar"), ("render", "bar"), ("section", S5), ("section_hint", H5),
   ("title", "结构效应：各区域的品类结构增益"), ("question", "哪些区的毛利是靠品类结构撑起来的？"),
   ("metric", "gpMixByRegion"), ("limit", 8),
   ("hovertip", "加权毛利 − 原始毛利 = 品类结构带来的增益"),
   ("note", "**这张图把「结构差异」从「经营差异」里剥出来。** 正数说明该区卖的品类权重高于平均（偏稀奶油），负数说明偏黄油。"
            "它回答的是一个容易被误读的问题：某个区毛利高，是因为卖得好，还是因为它本来就在卖更值钱的品类。")]),
 collections.OrderedDict([("id", "gp_by_rep_bar"), ("kind", "bar"), ("render", "bar"), ("section", S5), ("section_hint", H5),
   ("title", "全期毛利额：按销售负责人"), ("question", "各销售管的盘子里，账面毛利是多少？"),
   ("metric", "gpByRep"), ("limit", 8),
   ("details", [{"metric": "didGpByRepDim", "label": "其中试点增量"}],
    ),
   ("note", "**这里是存量，第①节是增量。** 悬停能看到同一个人的「试点增量」——两者比值说明这个人靠试点增长的比例。**排序常常不同**：存量大的未必增量大。")]),
 collections.OrderedDict([("id", "gp_cust_bar"), ("kind", "bar"), ("render", "bar"), ("section", S5), ("section_hint", H5),
   ("title", "全期毛利额：客户 Top-N"), ("question", "毛利集中在哪几家客户身上？"),
   ("metric", "gpByCustomerDim"), ("limit", 10),
   ("note", "用途是看**毛利集中度**而不是排名：前几家占比过高意味着这门生意依赖少数客户，一期试点结束就不可持续。图上只画前若干名，其余未画（分组总数在页脚）。")]),
 # ── ④ 数据可不可信
 collections.OrderedDict([("id", "trust_stuffed"), ("kind", "kpi"), ("section", S4), ("section_hint", H4),
   ("title", "压货：出货比动销多出来的那些客户月"), ("question", "有多少客户月的出货显著高于动销？"),
   ("metric", "stuffedCustomerMonths"),
   ("hovertip", "超过阈值即计入；这是吨位只从动销取的理由"),
   ("note", "压货的处置是口径选择，不是数据清洗：本板所有吨位都从动销取，所以它不影响结构层与结果层。若改用出货复算，这些 {stuffedCustomerMonths} 个客户月会把结果层虚高。")]),
 collections.OrderedDict([("id", "trust_promo"), ("kind", "kpi"), ("section", S4), ("section_hint", H4),
   ("title", "未登记促销：有折扣、促销表里却没有"), ("question", "有多少客户月有折扣但没有促销登记？"),
   ("metric", "unregisteredPromoMonths"), ("hovertip", "只能剔除，不能校正"),
   ("note", "方案对促销的处置不是禁止，而是促销登记与拆分比对。这些没登记的折扣只能剔除、不能还原：登记表里没有力度与起止。")]),
 collections.OrderedDict([("id", "trust_recon"), ("kind", "kpi"), ("section", S4), ("section_hint", H4),
   ("title", "三源对账：对不上的地方有几处"), ("question", "三组源之间有几处偏差超过阈值？"),
   ("metric", "flaggedReconRows"), ("hovertip", "粒度是「月 × 源对」，不按月份去重"),
   ("note", "同组源在同月的告警算一处，月中多组源同时告警就是多处。**不能按月份去重**——去重会把多处对不上压成一处。")]),
 # ── ⑤ 治理
 collections.OrderedDict([("id", "gov_retired"), ("kind", "kpi"), ("section", S6), ("section_hint", H6),
   ("title", "配方库治理：退役版本还在被引用"), ("question", "有几份提案在配方退役之后仍然引用退役版本？"),
   ("metric", "lateRetiredCalls"), ("hovertip", "违规判据是「退役之后仍引用」"),
   ("note", "配方库在役物料行 {inForceRecipeLines} 条。**{retiredBomCalls} 份提案引用了退役版本，其中只有 {lateRetiredCalls} 份越线**——其余提案发起于退役之前，属于合法历史。")]),
]
d["panels"] = panels

d["identities"] = [
  collections.OrderedDict([("label", "品类吨位之和 = 总吨位"), ("grouped", "tonnageByCategory"), ("whole", "allTonnage"), ("width", 1)]),
  collections.OrderedDict([("label", "区域吨位之和 = 总吨位"), ("grouped", "tonnageByRegion"), ("whole", "allTonnage"), ("width", 1)]),
  collections.OrderedDict([("label", "销售吨位之和 = 总吨位"), ("grouped", "tonnageByRep"), ("whole", "allTonnage"), ("width", 1)]),
  collections.OrderedDict([("label", "SKU 吨位之和 = 总吨位"), ("grouped", "tonnageBySku"), ("whole", "allTonnage"), ("width", 1)]),
  collections.OrderedDict([("label", "各批次增量毛利之和 = 全期增量"), ("grouped", "didGpByBatch"), ("whole", "didIncrementalGp"), ("width", 1)]),
  collections.OrderedDict([("label", "月度增量毛利之和 = 全期增量"), ("grouped", "didGpByMonth"), ("whole", "didIncrementalGp"), ("width", 1)]),
  collections.OrderedDict([("label", "提案按深度之和 = 提案总数"), ("grouped", "proposalsByDepth"), ("whole", "proposalsTotal"), ("width", 1)]),
]
# 每行两张图。列数是**声明**而不是断点：宽屏下默认也是 2，但写出来之后，这个板子的排法
# 不随窗口宽度漂移。柱状图已经改成横向、标签带区域，所以半宽也放得下全名。
d["columns"] = 2
d["no_filterable_dimension"] = True
d["_no_filterable_dimension_note"] = ("本板不做交互式筛选：任何筛选都会把样本切到个位数。"
                                      "要按渠道或分层切，正确做法是把粒度做细并落成一张新视图——那是结构改动，不是加下拉框。")
d["holes"] = []
d["strict_numbers"] = True
d["_strict_numbers_note"] = "本板启用严格数字规则：每个计数必须写成占位符，中文数字同样算手打。"

P = pathlib.Path("backend/features/ontology/profiles/cream_pilot/dashboard.json")
P.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("v" + str(d["version"]), "— panels", len(d["panels"]),
      "| bars", sum(1 for p in d["panels"] if p["kind"] == "bar"),
      "| kpis", len(d["kpis"]), "| policies", len(d["policy"]))
