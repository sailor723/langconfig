# ESG · 劳工与人权（制造业）首版 —— 决定与计划（单文档）

key：`esg_labor_v1`（待登记；ns `https://cube.local/ontology/esg_labor_v1#`）
库：`esg_labor`（待建，mock 数据集，非生产库）
本文件同时是**决定记录**与**项目计划**——原 `grill.md` 已并入本文件并删除（两份决定记录必然漂移，见 §2 末尾的教训）。

**状态：待签核。前沿已清空（3 条争议均给推荐答案与依据），只需回答 §8 的一个问题即可开工。**
**尚未建库、尚未写任何 TTL、尚未有任何指标。**

---

## 0. 这一版是什么、不是什么

**是**：制造业中小厂在 **Labor & Human Rights** 一个主题上的证据链与覆盖率看板。
**不是**：完整的 ESG 评分器。主题分、总分、360° Watch、认证分都不在本版。

**20 个可得分主张**——这就是全部工作量：

| 题 | 名称 | 指标影响 | 可得分主张 |
|---|---|---|---|
| `LAB100xs` | Labor & Human Rights Policies | **High** | 4（H&S / 工作条件 / 职业发展与培训 / DE&I） |
| `LAB313xs` | Labor & Human Rights Measures | **High** | 12（12 条命名行动） |
| `LAB600xs` | Labor & Human Rights Reporting | Medium | 4（同上四类 KPI） |
| **合计** | | 主题权重 **High** | **20** |

---

## 1. 事实（实测，带出处）

| # | 事实 | 值 | 怎么查的 |
|---|---|---|---|
| F1 | 问卷版本 | **小企业版（题号后缀 `xs`）**，12 题，**无 Sustainable Procurement** | `cases/Ecovadis assessment questionnaire.xlsx` → `Questionnaire` 表 12 行 |
| F2 | 主题权重 | General **Medium** · **Labor & Human Rights High** · Environment **Low** · Ethics **Low** | 同上，`Theme's impact on overall score` 列 |
| F3 | LAB100 政策项 | **4 项** | 同上，`Labor & Human Rights Policies` 行 |
| F4 | LAB313 行动项 | **12 项**（医疗覆盖、弹性工作、加班补偿、家庭友好、技能培训、绩效评估、H&S风险评估、全员H&S培训、定期体检、应急计划、DE&I意识培训、少数群体包容） | 同上，`Labor & Human Rights Measures` 行 |
| F5 | LAB600 KPI 项 | **4 类**，同 F3 四主题 | 同上 |
| F6 | 文件与时效硬规则 | **每次评估 55 份新文件上限**；**政策最多认 8 年、报告最多认 2 年**；**不得把多份文件合并成一个** | 同上，`Before you start` 表 |
| F7 | 证据格式要求 | 每题要求「文件名 + **页码**」；「无支撑文件的回答可能不被认可」 | 同上，表头 + 每格 `Document guidelines` |
| F8 | 三大管理指标块 | **政策 25% / 行动 40% / 结果 35%**；块内 Endorsements 20% · Certifications 35% · Reporting 40% · **360° Watch 60%**；**Coverage 是乘数** | `cases/EcoVadis 360° Watch….pdf` p.8 图 |
| F9 | 对标同侪 | **43 家**半导体设备企业 | `cases/外部调研对标公司.xlsx` 43 行 |

> **一处必须说清的缺口**：`cases/` 里**没有**完整的 *EcoVadis Rating Methodology*，只有 360° Watch 分册（19 页，2024 v2.3）。F8 那组百分比是**读图的**；**Coverage 的 band 边界（Not Applicable / Low / Medium / High / Very High 的分界）未公布**。这条直接决定 D8。

---

## 2. 决定 D1–D9

「反转成本」是这一列存在的理由：**✅ = 改一个指标或谓词；⚠️ = 要改数据；❌ = 要重写**。标 ✅ 的我担责，你只需看 ⚠️/❌ 那几行。

| # | 决定 | 依据 | 一行理由 | 反转成本 | 在哪验证 |
|---|---|---|---|---|---|
| **D1** | 按**小企业（`xs`）版**建，20 个主张如 §0 | F1 | 只有这一版的完整题面在手上；套别档位权重就是编 | ❌ 重写主张集 | AC-1 |
| **D2** | **2 个站点**：总部（60 人）+ 生产厂区（140 人），**至少一项政策只在总部有** | F8（Coverage 是乘数） | 单站点在结构上无法暴露覆盖率失败模式 | ⚠️ 加一个站点 | AC-2 |
| **D3** | **引证按「主张 × 文件 × 页码」计；55 上限按 `distinct document` 计**——两个指标分开 | F6、F7 | 决定得分的是一个数，决定文件预算的是另一个数；混成一个要么浪费配额要么虚增得分 | ✅ 改一个指标 | AC-4 |
| **D4** | 覆盖率分子 = **站点数**；员工加权版另立 `coverageByHeadcount` 但**不发布** | F8 的缺口 | band 边界未公布，自己定 band 就是编阈值 | ✅ 改一个指标 | AC-4 |
| **D5** | 覆盖率与培训/体检的分母**含承包商**；单列 `contractorCount` / `contractorShare` | F4、制造业实况 | 评分表未排除承包商；CFA 教材点名批评只报正式员工；外包安装/调试是买方审计高频问项 | ✅ 改一个谓词 | AC-4、AC-6 |
| **D6** | 时效做成**硬判定谓词**（`:ValidPolicy` / `:ValidReport`） | F6 | 有明文出处、可证伪；种边界值才能证明谓词真的咬 | ✅ 改谓词文本 | AC-3、AC-6 |
| **D7** | 病理**按设计植入 8 处**（§4），**无条件包含，不等裁定** | `gen_cream_pilot.py` 的做法 | 只有好证据的 mock 只能证明「会给分」，证明不了「不乱给分」；且 `truth.json` 的 anchor 依赖它，事后补 = 重建库 | ⚠️ 改数据 | AC-2、AC-6 |
| **D8** | **主题分按名拒绝**，本版只出 4 个可编译数 | F8 的缺口 | 完整主题公式（含 band 边界、Endorsements 权重）不在手上文档里；硬算就是编 | ✅ 删一行 | AC-5 |
| **D9** | **不做 LAB600 的历史序列与趋势**，KPI 只出 t0 单期 | 同 `store_monthly_v1` 的 D9 | KPI 历史无法回溯补造；做出来的「趋势」是假数 | ✅ 加一类主张 | AC-5 |

### 由决定推出的实现约束（不再议）

1. **`evidence_link` 一行 = 一个（主张 × 文件 × 页码）对。** 这是「可得分」的唯一来源；文件存在但没有页码链接，不得分。**按最细粒度建表**——这正是 D3/D4/D5 便宜的原因：同一张表，两种聚合，两个指标。
2. **Coverage 与主题分不满足 D3 的加性恒等式。** 看板门禁 D3 断言「分组数复现未分组数」；覆盖率是乘数，不满足该形状。**D3 红不一定是编译器错**——先看是不是自己在要求一个乘数满足加性。
3. **每个主张的 `:source` 双写**：`LAB313#opt-07`（外部权威：评分表选项编号）+ `ESG-D<n>`（内部权威：本文件决定号）。前者决定「格子存在」，后者决定「怎么判」。漏后者，判定标准无主。
4. **55 上限按 `distinct document`**，不按引证。
5. **`truth.json` 不进 git、不进 agent 可读目录。**

> **教训（来自 `tpch_sales_v3`）**：首轮 4 条推荐答案有 **2 条被推翻**（客户默认基数 15,000→10,000；「迟交」收到晚→发货晚）。**推荐答案不是结论，是提案。** 而那份 grill 因为同时保留了「推荐答案」与「operator 裁定」，被迫写了一段「凡不一致一律以末节为准」——这正是两份记录并存的代价。本文件只留一份：D1–D9 即最终口径。

---

## 3. 范围

**之内**
- 新建 PostgreSQL 库 `esg_labor`（2 站点、1 周期 t0、含 8 处病理）。
- 本体 `esg_labor_v1`：S1 结构 · S2 含义 · S3 指标 · S4 护栏 · S5 样例 · S6 看板 · S7 教程 · S8 拒绝清单。
- **4 个可编译数**：`creditedClaims` / `requiredClaims`、`claimCreditRate`、`siteCoverage`、`evidenceCount`（+ `documentsUsed / 55`）。
- 发布到 **staged**，等人 `confirmed=true` 才 apply。

**之外（点名，使任何人都不会以为它被覆盖）**
- **主题分 / 总分 / 徽章**：完整公式不在手上文档里 → D8 按名拒绝，不填好看的数字。
- **360° Watch Findings**：需要外部新闻与制裁名单数据源；手上只有方法论文档、没有数据 → 不假装能做。
- **LAB600 的历史序列 / 趋势 / 同比**：只有 t0 单期 → D9。
- **认证分（`GEN200xs`：ISO 14001/45001/27001）**：属 General 主题，不在本切片；**且 mock 里不伪造 ISO 证书**。
- **改善循环（t0 → t1）**：t1 是下一个 key，不是本 key 的隐藏功能。
- **Endorsements（UNGC / PRI 签署）**：属 Policies 块内 20%，本版不声明。
- **外部 ESG 资料抓取**：题库已在 `cases/`（官方评分表）；抓来的内容没有判定条件、没有决定号、不能证伪，进 TTL 即成「无法追溯的声明」。
- **安装本体**：本工作只到 staged。

---

## 4. 病理 8 处（D7 实施清单，同时是验收项）

每一处都对应评分表可引用的判定文本，且必须在 `truth.json` 里被**断言为不得分**。

| # | 病理 | 依据（评分表原文要点） | 期望后果 |
|---|---|---|---|
| **P1** | 《员工手册》政策章节只有一句口号，无承诺对象、无覆盖范围 | 政策需「demonstrate your company's commitments」 | LAB100 该项不得分 |
| **P2** | 培训记录有签到表但**无课程名、无课时** | 「Course evaluation forms with **course name, description, and list of participants**」 | LAB313 技能培训不得分 |
| **P3** | H&S 风险识别只列危险源，**无定期复核、无预防纠正措施** | 评分表要求三要素：①识别危险源 ②**定期复核** ③**预防与纠正行动计划** | LAB313 H&S风险评估不得分 |
| **P4** | 员工体检记录**只覆盖管理层 40 人** | 「periodical and relevant occupational health check-ups are provided to employees」 | LAB313 体检覆盖率极低 |
| **P5** | 一份政策签发 **7 年 11 个月**前（通过）；另一份 **8 年 1 个月**前（失效） | 「we credit policies for max. **8 years** and reports for max. **2 years**」 | 证明 `:ValidPolicy` 咬边界 |
| **P6** | **承包商无 H&S 培训记录**，而分母已含承包商 | D5 | 培训覆盖率从 ~100% 掉到 ~60% |
| **P7** | 同一份《Code of Conduct》被塞进 **6 个回答**，全库文件数顶到 55 上限 | 「max **55** new documents」+「Do not combine multiple documents into one file」 | 看板须显示「还剩几份」 |
| **P8** | KPI 只写**目标值**、**无实测值** | 「demonstrate KPIs (Key Performance Indicators) on …」 | LAB600 该类不得分 |

> 有意**不**植入：作废文件（保留干净基线）、虚构认证（GEN200 不在切片）。病理太多会把 20 个主张淹掉。

---

## 5. 交付顺序（票梯，每票一个绿的判据）

| 票 | 做什么 | 产物 | 绿的判据（命令） |
|---|---|---|---|
| **T1** | 决定 | 本文件 | §8 签核完成 |
| **T2** | **先定答案** | `work/esg_labor_v1/truth.json` | 20 个主张的期望状态 + 4 个可编译数 + P1–P8 断言齐备（**不进 git**） |
| **T3** | 造库 | `backend/scripts/mock/gen_esg_labor.py` + `esg_labor.dataset.json` + 库 `esg_labor` | `check_dataset.py --spec …` → 0 failed；固定 `SEED`；`regimes` 与 `as_of` 记入 manifest |
| **T4** | 结构 + 含义 | `profiles/esg_labor_v1/01-structure.ttl`、`02-meaning.ttl` | `check_structure.py --profile …/esg_labor_v1_settings.json` → 0 failed |
| **T5** | 指标 + 样例 | `metrics_ext.ttl`、`samples.json` | `check_metrics.py` + `check_samples.py --profile …` → 0 failed；每条样例带**独立手写 SQL route** |
| **T6** | 看板 + 教程 + 拒绝清单 | `dashboard.json`、`tutorial.json` | `check_dashboard.py` → 0 failed；含 D7 那条「没有任何数字是手敲的」 |
| **T7** | 发布 | staged 候选 + 回执 | `publish/stage` → **预期第一次被拒**（`logistics` 26 次 publish 里 3 次拒、`talent_v1` 11 次里 10 次拒，拒绝是常态） |

**T2 在 T3 之前，不可颠倒。** `gen_cream_pilot.py` 的原则：处理效应**从验收目标往下分配**，不是造完再凑。

---

## 6. 验收标准

| # | 标准 | 怎么检查 |
|---|---|---|
| **AC-1** | 20 个主张齐全（4+12+4），每个带 `LAB<code>#opt-<nn>` + `ESG-D<n>` 双来源 | `check_abc.py` 过 + 逐条可读到双来源 |
| **AC-2** | 库里 **2 站点**、**1 周期**；P1–P8 八处病理全部存在且可被查询检出 | `check_dataset.py --spec` → 0 failed |
| **AC-3** | `:ValidPolicy` / `:ValidReport` 咬边界：7 年 11 月的政策**得分**、8 年 1 月的**不得分** | `check_abc.py` / `truth.json` R 家族断言 |
| **AC-4** | 4 个可编译数与 `truth.json` 逐一相等；`claimCreditRate` 独立手写 SQL 复算一致 | `check_samples.py --profile …` → 0 failed |
| **AC-5** | `themeScore` / `overallScore` **按名拒绝**，不返回数字 | `samples.json` 的 `refused_by_name` 断言 |
| **AC-6** | 承包商在分母里：去掉承包商后 `trainingCoverage` 显著上升（P6 可证伪） | `samples.json` 两组对照样例 |
| **AC-7** | 看板上**没有手敲数字**；每个面板只引用已声明指标 | `check_dashboard.py` 的 D7 → PASS |
| **AC-8** | 发布只到 staged；`confirmed=true` 是唯一 apply 途径 | `publish/stage` 回执 `applied=false` |

---

## 7. 有意未定

见 §3「之外」八项。特别说明两条为什么**明确不做而不是以后做**：

- **360° Watch**：不是优先级问题，是**数据不存在**。手上只有方法论文档，没有新闻/制裁名单源。做了就是伪造外部证据。
- **认证分**：不是难度问题，是**伦理问题**。mock 里出现一张「ISO 45001 证书」会让人误以为是真实资产。

---

## 8. 签核（只需回答一个问题）

> **D1：这家公司被要求填的是「小企业版（`xs`，12 题）」问卷吗？**

- **是** → 我按 §5 的 T2 起逐票开工，中途只在 AC-4/AC-6 的数字对不上时回报。
- **否（是中等/大型企业版）** → 主张集会从 20 条变成另一套（大企业版含 Sustainable Procurement 与更多政策项），**请告诉我档位，我改 §0 与 D1 后重出本文件**。

其余 D2–D9 已按「反转成本」标注：✅ 那 6 条你可随时改判，我改一行指标/谓词，不重建库；⚠️ 那 2 条（D2/D7）要动数据，越早说越便宜。

---

# 附录 A · 治理（G）落地记录（2026-12-10）

首版把治理整个排除在外（`T_ETH.is_in_scope = false`），看板上只有一句「未纳入评估」。这一版把治理**建进去**了，结论仍然是「未评估」——但「未评估」从一句自述变成了三个可查的数。

## A.1 为什么是 8 条，不是 2 条

第一次抽问卷时手工摘的，只抄了每题第一行选项，于是 G 被数成「1 + 1 = 2」。真值来自 `cases/Ecovadis assessment questionnaire.xlsx` 的 `Questionnaire` 表第 10 列（选项列）：

| 题 | 选项行 | 逃生行 | 可计分 |
|---|---|---|---|
| FBP100xs 伦理政策 | 3 | `No policy yet/I don't know` | **2**（反腐败政策 / 负责任信息管理政策） |
| FB330xs 伦理措施 | 8 | `Other actions …`、`No actions yet` | **6**（敏感交易审批 / 反腐败培训 / 腐败举报 / 第三方数据保护 / 信息安全培训 / 信息安全举报） |

可计分 = **选项行 − 逃生行**，与 LAB100(5→4)、LAB313(14→12)、LAB600(5→4) 同一把尺子。摘录件现在由 `backend/scripts/mock/extract_questionnaire.py` 从 xlsx 机械生成，不再手抄——**手抄件不能作计数依据**，上一版的错就错在这里。

## A.2 建了但不计分：`is_required = false`

`dim_claim` 28 行 = 20 行计分（S）+ 8 行仅建模（G）。`is_required` 的含义收窄为**唯一一件事**：这条主张是否进入本次评估的计分总体。它不是「问卷这题是否必答」。

于是 `requiredClaims` 仍是 20、`claimCreditRate` 仍是 60.00%、站点覆盖率仍是 75.00%——**G 的加入没有动 S 的任何一个数**。为此四个 claim 侧视图（`v_policy_claim_site_slot` / `v_policy_coverage` / `v_policy_topic` / `v_claim_outcome`）显式加了 `c.is_required`：它们本来就只该数计分总体，只是过去全部主张都计分，那句话不必写。不加的话 G 会悄悄把「8 格」变成「12 格」「4 项」变成「6 项」，而看板上一个数都看不出来。

## A.3 为什么仍然是「未评估」

`dim_assessment_budget.document_cap = 55`，S 已用满 `55/55`（`v_document_budget.documents_remaining = 0`）。**一份治理文书都提交不了**，所以 8 条主张全部无证据（`govClaimsWithoutEvidence = 8`）。

结论写成「未评估」而不是「0 分」，理由记在 `:govScore` 的 `:refusalReason` 里：0 分是一个断言（这家公司治理不行），而本版没有评过它。

## A.4 反腐 vs 信息安全：按 `option_code` 切

两题都混装两个小议题。`dim_claim` 没有 sub-issue 列，硬加列就是 DDL；而 `option_code` 既唯一、又正是 ontology 的 `:source` 锚点——过滤条件与来源是同一个字符串，可逐字复核。于是新增视图 `v_gov_claim_review`，派生 `issue_zh`（反腐败 4 / 信息安全 4）与 `evidence_status_zh`（无证据 8）。

## A.5 顺带修正的三件事

1. **政策门槛比原文更严**：题干写 `qualitative objectives AND quantitative targets`，但两段 Document guidelines 都写 `either … or … or **both**`。原文是 OR，实现是只认 `has_objectives`。已改为 `has_objectives OR has_quant_target`——实测 `fact_policy` 7 行里没有「有定量、无定性」的行，所以**一条数字都不变**，只是把口径改对。
2. **D3 的三条恒等式从来没跑过**：`dashboard.json` 声明了「分组之和 = 总数」，但门禁没计算它引用的总量指标，于是永远 `[NOT RUN]`。现在门禁会先跑声明里点名的指标，三条恒等式全部真跑并通过。
3. **手打数字的漏洞**：`strict_numbers` 一直没扫 claim 的 `note` 与 panel 的 `section_hint`，而这两处都上屏。补上后一次抓出 5 条注记里的中文计数（「三项」「四类」「八项」…），全部改成占位符或改写。同时 `briefing` 从「一张表」放宽成 `tables[]`——只有一个表格位，第二个集合就只能写进散文，而那正是 D7 要拦的。

## A.6 可查的数

| 数 | 值 | 出处 |
|---|---|---|
| 治理评分项建模数 | 8 | `govClaimsModeled` |
| 治理计入计分总体 | 0 | `claimsGovCount` |
| 治理无证据评分项 | 8 | `govClaimsWithoutEvidence` |
| 反腐败 / 信息安全 | 4 / 4 | `govClaimsByIssue` |
| 文件上限 / 余量 | 55 / 0 | `documentCap` / `documentsRemaining` |

门禁：`check_structure` + `check_samples` + `check_dashboard` = **191 checks, 0 failed**；样本 22 条独立 SQL 逐条对上；按名拒绝 4 条（`coverageByHeadcount` / `govScore` / `overallScore` / `themeScore`）。

---

## 第三版：报告与「员别」标签（与看板同源）

- **报告重写**：`report.json` → `work/esg_labor_v1/report.html`，九节按业务文档自己的顺序（范围 → 结论 →
  政策逐项去向 → 站点落地 → 人员与培训 → 证据与文件预算 → 环境/治理未评估 → 边界与红线 → 读不到的东西），
  14 张表格全部来自已声明指标（46 metrics compiled · 0 hand-typed numbers）。
- **红线门限只写一处**：门限值留在看板的 `policy` 项（逐条标注「文档给定 / 本次假设」），报告只给本期实测值
  ——门限复制进报告，两处迟早会漂。
- **员别标签物化**（lessons L14）：`dim_workforce` 与 `v_training_by_program_workforce` 各加 `workforce_label_zh`
  （员工 / 承包商），分组键改成它。此前报告与看板上出现的是 `employee` / `contractor` 码值。
- **培训表按程序名排序**：两条培训指标的 `:orderBy "program_name_zh"`——默认按值降序会把程序清单排成排行榜。
- 发布：`1796905033-205397` → applied，commit `214f14f1`；80/84 编译（四条是按名拒绝，与上一版一致）。

---

## 第四版：把已声明的指标用起来（14 → 22 个面板）

问题：库里声明了 84 个指标，看板只用了 50 个、只画 14 张图——**声明的广度没有到达读者**。

新增 8 张图（全部使用原先声明了却没人读的指标）：

| 面板 | 图型 | 指标 | 回答什么 |
|---|---|---|---|
| `claim_outcome` | 组成 | claimsByOutcome | 已得分 / 未得分（结论本身） |
| `policy_topic_cells` | 条形 | policyCellsByTopic + 悬停通过数/通过率 | 每类政策占多少处、通过多少 |
| `policy_grid_ledger` | 台账 | policyCellsDetail（政策 × 站点 × 结果） | 每处为什么 |
| `training_covered_grid` | 矩阵 | trainedByProgramWorkforce | 受训覆盖（与缺口表配对：受训 + 缺口 = 应训） |
| `gov_ledger` | 台账 | govClaimReview（题目 × 小议题 × 主张） | 治理八条逐条有无证据 |
| `claims_type_matrix` | 矩阵 | claimsByQuestionType | 范围最具体的形态：题目 × 类型 |
| `claims_by_question_outcome` | 堆叠 | claimsByQuestion + stacked_by claimsByQuestionOutcome | 每题的得分构成 |
| `credit_rate_by_question` | 条形 | creditRateByQuestion + 悬停绝对量 | 哪道题得分率最低 |

同时把**六条 D3 恒等式**加进声明（各状态/各题目/题目×类型/题目×状态之和 = 应申报评分项数；各政策主题格子之和 = 格子总数；各类型得分之和 = 已得分总数），门禁复算，全绿（246 项检查）。

### 顺手把码值换成业务文字（lessons L14）

`claimed` 层面原来出现 `credited` / `not_credited`、`policy` / `action` / `kpi`、`LAB313xs` 这类码值。
物化三列：`dim_claim.claim_type_zh`（政策/行动/KPI 披露）、`dim_question.question_display`
（LAB313xs · 劳工与人权措施）、`v_claim_outcome.outcome_zh`（已得分/未得分），并把
9 条分组指标的 `:groupBy` 全部换成中文键。结构层同步声明 5 条属性。

发布：`1796909164-73bfa6` → applied，commit `6e46241d`。

---

## 第五版：KPI 这一节按「标准 → 目标 → 差距 → 建议 → 月度复查」重做

用户定的读法，不是我们发明的：**先看标准要什么，再看目标与差距，再看建议（每条必须挂指标），
最后按月复查同一套指标**。

| 面板 | 图 | 来源 | 回答 |
|---|---|---|---|
| `standard_state` | 组成 | `dim_kpi_standard.data_state_zh` | 标准要的 KPI 里：可算 6 / 缺数据 7 |
| `standard_ledger` | 台账 | `standardKpiLedger` | 标准逐条：出处、门槛类型、数据在哪或缺哪列 |
| `kpi_thresholded` | KPI | `kpiWithThresholdCount` | 13 条标准 KPI 里只有 3 条有数值门槛 |
| `kpi_status` | 组成 | `kpiStatusSplit` | 已达标 / 未达标 / **未实测** |
| `kpi_score` | 条形 | `kpiScoreByClaim` | 达成分（100 = 刚好达标，封顶） |
| `kpi_gap` | 条形 | `kpiGapToTargetByClaim` | **方向归一化**后的差距（正数 = 未达标） |
| `action_ledger` | 台账 | `actionLedger` | 建议逐条，每条挂着指标与复核证据 |
| `action_by_metric` | 台账 | `actionByMetric` | 建议按所推动的指标归集（可证伪性检验） |
| `ltifr_monthly` / `satisfaction_monthly` | 折线 | `ltifrMonthly` / `satisfactionMonthly` | 月度实测（各面板独立刻度） |

数据侧新增三件：
- `dim_kpi_standard`（13 行）：**标准登记**——谁要它报（逐字条款）、有没有数值门槛、数据就绪三态（可算/可加/缺数据）、缺哪一列；
- `fact_kpi_month` + `v_kpi_month`（36 行 = 3 KPI × 12 月）：**月度序列**，末月实测与当期 `fact_kpi` 一致；
- `dim_kpi_action`（4 行）：**建议必须挂指标**（`moves_metric`），并写复核证据、责任人、期限。

判定口径（照 sunhing 执行看板，两处故意不同）：
1. 差距按方向归一化——事故率「越低越好」与满意度「越高越好」若不同一化，画在同一根轴上必然读反；
2. **未实测是独立一档**，不并进「未达标」——把「没测」说成「表现差」是这类看板最贵的错。

报告与看板同源，`report.json` 未改（这一节留在看板，属「每月复查」，不进月报正文）。
发布：`1796913554-e0274b` → applied，commit `be8e0fac`。

---

## 第六版：KPI 区拆成三块（按用户复述的 1/2/3）

用户把这一节的读法复述成三句，就照三句拆成三节，不再是一个长节：

| 节 | 名 | 面板 | 回答 |
|---|---|---|---|
| **②** | ESG 标准指标：标准点名了哪些 KPI、我们能算哪些 | `standard_state`（可算/缺数据）、`standard_ledger`（13 条逐条）、`kpi_thresholded`（3 条有门槛）、`dei_trained`（本轮从「可加」补成「可算」的例子） | 标准要什么、我们手里有什么 |
| **③** | 差距：离标准与目标还差多少 | `kpi_status`（已达标/未达标/**未实测**）、`kpi_score`、`kpi_gap`（方向归一化）、`ltifr_monthly`、`satisfaction_monthly`、`kpi_progress`（跨 KPI 同刻度达成分） | 差多少、在收窄还是在放缓 |
| **④** | 行动计划：每条都挂着指标与复核证据 | `action_ledger`（4 条）、`action_by_metric`（按所推动指标归集） | 做什么、看哪个指标验收 |

其余章节顺延到 ⑤–⑪（政策去向、站点落地、人员培训、未评估、首期边界、红线、评估明细），
顺序仍是「先标准 → 再差距 → 再行动」，然后才回到评估本身的逐项细节。
