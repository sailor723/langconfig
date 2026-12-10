# 烘焙稀奶油扩品卖进 · `cream_pilot` —— 设计与拒绝清单

来源：`~/Downloads/03 首期商业试点方案.html`（v1.1，依据 grill.md Q1–Q29 / SPEC.md AC-1…AC-19）与 `~/Downloads/00 项目总方案.html`。

## 这个数据集为什么存在

试点方案说了一件事：**用 20 家客户证明「应用方案驱动的客户内扩品」值多少增量贡献毛利**。
这句话里有四个会被质疑的地方，数据集就是为它们建的：

1. **20 家是不是随机抽的**（销售会挑好客户）→ `dim_pilot_draw` 记录种子与层内随机结果，可复现；
2. **增量是不是被算出来的**（不是拍的）→ 反事实基线 + 对照指数 + 蓝灯/退出排除口径，全部写成视图；
3. **吨位为什么涨**（不能只说"卖多了"）→ 3 个 BOM 给出「配方进产线 → 稀奶油消耗」的中间环；
4. **数字有没有被污染**（压货、未登记促销、重复拜访）→ 病理按设计植入，每条一条门禁。

## 表（21 张 + 11 个视图）

| 表 | 一行是什么 | 体量 | 关键列 |
|---|---|---|---|
| `dim_month` | 一个月 | 36 | `s_m_cream/cheese/butter`（12 个月平均=1）、`phase_label_zh`、`is_pilot_period` |
| `dim_category` | 一个品类 | 3 | 稀奶油 / 芝士 / 黄油 |
| `dim_category_weight` | 一个品类在一年内的权重 | 9 | `weight`、`gm_rate`、`unit_price_per_mt`、`weight_rule`（复算依据） |
| `dim_sku` | 一个 SKU | 7 | `weight_multiplier`（±30% 带内 0.80/1.00/1.25） |
| `dim_bom` | 一个配方**版本头** | 4 | `status(current/retired)`、`valid_from/valid_to` |
| `fact_recipe_bom` | 一版配方的一行物料 | 20 | `qty_per_100kg`、`unit`、`loss_pct`、`condition_text`、`failure_case` |
| `dim_customer` | 一家客户 | 80 | `stratum`、`comp_penetration_pct`、`annual_purchase_amt`、`monthly_basket_mt` |
| `dim_customer_class` | 一次分档 | 160 | `customer_class`、`forced_upgrade`（>20MT 强制升 A）、`valid_from/valid_to` |
| `dim_pilot_draw` | 一家中签客户 | 20 | `draw_seed=20261208`、`draw_cell`、`batch_no` |
| `dim_pilot_launch` | 一家客户的上线 | 20 | `batch_no`、`actual_launch_date`、`exit_flag/exit_date/exit_memo` |
| `fact_sellout_monthly` | 客户×月×SKU 的动销 | 14 652 | `tonnage_mt`（DID 唯一吨位来源） |
| `fact_sellin_monthly` | 同粒度的出货 | 14 652 | `invoice/discount/rebate/freight/loss`（三源对账的另一源） |
| `fact_proposal` | 一份提案 | 114 | `bom_id/bom_version`、`depth_zh`、`status_zh`、`delivered_date` |
| `fact_visit` | 一次拜访 | 651 | `purpose_zh`、`is_effective`、`form_source`、`dup_of` |
| `fact_customer_state` | 客户一个月状态 | 240 | `color_zh(绿/黄/红/蓝)`、`reason_class_zh` |
| `fact_promotion` | 一次登记促销 | 6 | `discount_pct`、`registered_by` |
| `fact_recipe_conversion` | 一份已采纳提案的四信号判定 | 59 | `signal_listed/trial/sellthrough/feedback`、`converted` |
| `fact_reconciliation` | 一个月一组源对账 | 72 | `deviation_pct`、`flagged` |
| `dim_plan_target` | 一条财务分解目标 | 3 | `amount`、`unit`、`approved_by` |

视图：`v_kpi_category_weight_effective` / `v_pilot_enrolled` / `v_kpi_weighted_mt` / `v_kpi_structure` /
`v_control_index` / `v_kpi_did_by_batch` / `v_kpi_incremental_gp` / `v_kpi_progress_weighted` /
`v_kpi_score_weighted` / `v_kpi_process` / `v_kpi_data_trust`。**指标只在视图里，不在表里。**

## 权重是从毛利率推出来的，不是三个魔数

    稀奶油 33.0% / 芝士 22.0% = 1.5      芝士 = 1.0（锚）      黄油 17.6% / 22.0% = 0.8

是**率**不是**额**。同一份销量（稀奶油 12 / 芝士 6 / 黄油 10 MT）：

| 算法 | 加权 MT | 相对声明口径 |
|---|---|---|
| 声明口径 ×1.5/×1.0/×0.8 | **32.00** | — |
| 平权（R2 要防的反模式） | 28.00 | −12.5% |
| 按单位贡献毛利归一 | 26.08 | −18.5% |

30% 那一项折进总分差 **5.9 分**（100 分制）——足以把一份报告从「达标」翻成「未达」。

## 贡献毛利有两个口径，差 4.1%

| 口径 | 数值（稀奶油） | 用途 |
|---|---|---|
| 品类基准 `dim_category_weight.unit_gp_per_mt` | 33.0% × 42 000 = **13 860 元/MT** | 结构层诊断，**不是**结果层的乘数 |
| 客户级净额 `v_kpi_unit_gp.unit_gp_per_mt` | 净收入/吨位 × 33.0% ≈ **12 019 – 13 811，均值 13 314** | 结果层「Σ Δ吨位 × 客户级单位贡献毛利」的乘数 |

方案 结果层写的是「客户级单位贡献毛利」，4.2 又要求「扣折扣返利、仓配、损耗；按客户」。
所以 13 860 不能直接用——用了会让 DID 从 222 万虚高到 231 万（+4.1%）。

## 季节系数是算出来的，不是填进去的

方案 4.1：`s_m = 该月均值 / 全年月均`，取近 12 个月销量。所以库里没有 `dim_month.s_m` 这一列——
手填一列等于把答案写进题目。它由 `v_season_factor` 从 `fact_sellout_monthly`（基准年 2026）算出来：

| 品类 | s_m 范围（实测） | 12 个月平均 |
|---|---|---|
| 稀奶油 | 0.939 – 1.080 | 1.0000 |
| 芝士 | 0.873 – 1.241 | 1.0000 |
| 黄油 | 0.853 – 1.313 | 1.0000 |

三条门禁盯着它：12 个月平均必须为 1、稀奶油至少有 8 个不同的值（否则等于被填成常量）、
`dim_month` 上出现任何 `s_m*` 列即判红。

## 3 个 BOM，与它们为什么是因果链中间环

| BOM | 品类 | 权重 | 每 100 kg 成品的稀奶油 |
|---|---|---|---|
| `BOM-CREAM` v2（v1 已退役） | 稀奶油 | 1.5 | 38.0 kg |
| `BOM-CHEESE` v1 | 芝士 | 1.0 | 12.0 kg |
| `BOM-BUTTER` v1 | 黄油 | 0.8 | 15.0 kg |

稀奶油**同时是芝士与黄油配方的原料**，所以「拿下配方 = 拿下配方里的稀奶油」。DID 的吨位变化由
「哪个配方进产线 × 该配方单位稀奶油含量 × 成品产量」解释，而不是「多卖了」。

## 栽进去的 14 处病理（每条都有一条门禁）

| # | 栽进去的 | 机制 | 变得可见的东西 |
|---|---|---|---|
| 1 | 权重年度重置 | 3 品类 × 3 年 | 不过 `valid_from/valid_to` → 权重 3.0/2.0/1.6，30% 项翻倍 |
| 2 | 退役配方仍被调用 | `PR-X001`（2027-05）引用 `BOM-CREAM v1` | 3 份引用里只有 1 份违规，另 2 份发生在退役之前 |
| 3 | 单位写成 g | `BOM-BUTTER` 盐行 `unit='g'`、`loss_pct` NULL | 直接求和 = 错一千倍；NULL ≠ 0 |
| 4 | 物料未锚 SKU | `BOM-CHEESE` 稀奶油行 `material_id IS NULL` | 静默假设成 35% 主品 → 稀奶油吨位虚增 |
| 5 | 充气出成 | `BOM-CREAM` 投料 47.5 kg 出 100 kg | 按 BOM 反推吨位会把稀奶油算成 2 倍 |
| 6 | 未登记促销 | 3 个客户月有折扣、无 `fact_promotion` | `v_kpi_data_trust.n_unregistered_promo_customer_months` |
| 7 | 压货 | 2 家客户 Sep–Dec sell-in = sell-out × 1.35 | 8 个客户月超过 1.2 倍阈值 |
| 8 | 批次 4 无同期对照 | 2027-03-02 上线后再无未上线批次 | 2027-04 起 unlaunched = 0，对照只能取 60 家未参与客户 |
| 9 | CRM 字段缺失 | 拜访目的 8.8% 为 NULL | `purpose_zh` null rate 门禁 |
| 10 | 未回不是已交付 | 12 份提案 `delivered_date IS NULL` | 采纳率分母必须排除未回 |
| 11 | 客户中途退出 | 批次 2 一家 2027-08 书面退出 | `transfer_to IS NULL`：不得用同层客户替换 |
| 12 | 重复拜访 | 4 条复制行、`dup_of` 指原始行 | 拜访率虚高 |
| 13 | SKU 权重带 | 只买 CS-30 时 10 MT 记 12.0（按品类记 15.0） | 低毛利 SKU 冲量伪装成达标 |
| 14 | 三源差异未定案 | 2 个月 −8.4% / −9.4% | 该月客户状态转蓝、不进 DID 分母 |

## 刻意看不见的（不给代理列）

- **为什么拒绝**：CRM 没有拒绝理由字段，所以只有结果。这是发现，不加列。
- **促销的净拉动**：未登记促销只能剔除，不能校正。
- **四信号的原始事件**：`fact_recipe_conversion` 是判定记录，不是事件流——可复算，不可回溯。
- **竞品实际吨位**：只有 `comp_penetration_pct` 这一个估算，"抢了对手多少"只能推理。
- **门店级销量**：sell-out 到客户粒度，不到门店。

## 门禁

```bash
PY=backend/.venv/bin/python
export PGHOST=127.0.0.1 PGPORT=5433 PGDATABASE=cream_pilot PGUSER=langconfig PGPASSWORD=…
$PY backend/skills/builtin/generate-mock-dataset/scripts/check_dataset.py \
    --spec backend/skills/builtin/generate-mock-dataset/fixtures/cream_pilot/cream_pilot.dataset.json
#   → 141 checks, 0 failed
$PY backend/skills/builtin/generate-mock-dataset/scripts/check_dataset.py \
    --spec work/pilot/cream_pilot.truth.json          # 答案门禁，不进 git
#   → 16 checks, 0 failed
```

数据集规格（可公开）与答案规格（DID 终值）分两个文件：前者进 git，后者只在 `work/`。

---

# 附录 · 本体与看板（2026-12-10）

数据集建好之后，这一版把 `cream_pilot` 做成了**完整本体**：结构 + 含义 + 指标 + 样本 + 看板 + 门禁 + 一个 builder agent。

## 之前缺什么

结构门禁 S1f 判红：**12 个 KPI 视图一条都没建模**。这不是洁癖问题——指标只能落在已声明的类上，视图没声明，那些数就只能靠有人手写 SQL 去取，而手写 SQL 没有出处、没有门禁、也没有拒绝。现在 12 个视图全部声明成对象（65 个属性），`check_structure` 从 285 checks / 1 failed 变成 **387 checks / 0 failed**。

## 指标：13 → 35

新增的 22 条指标全部落在视图或已声明的类上，每条都带第二条路线（手写 SQL）由门禁比对：

| 层 | 指标 |
|---|---|
| 结构层 | `tonnageByCategory`、`creamTonnageByMonth`（时间桶）、`weightedMtTotal`、`rawMtTotal`、`weightUpliftPct` |
| 结果层 | `didIncrementalGp`（原按名拒绝，现经物化视图可编译）、`didGpByBatch`、`didMtByBatch`、`didMtTotal`、`didGpByMonth`、`gpTargetAmount`、`gpTargetAttainment`、`weightedProgress`、`scoreWeighted` |
| 过程层 | `proposalsTotal`、`proposalsByDepth`、`undeliveredProposals`、`deliveredNotAdopted`、`visitsTotal`、`dupVisitsTotal` |
| 数据可信度 | `flaggedReconRows`、`stuffedCustomerMonths`、`unregisteredPromoMonths` |
| 治理 | `retiredBomCalls`、`lateRetiredCalls` |

**三条按名拒绝被迁移成可编译，理由写在每条的 `rdfs:comment` 里**：迁移的原因不是 DSL 变强了，而是视图被声明了，于是「聚合之上的算术」有了具名落脚处（减法在视图里，指标只求和）。DSL 的限制仍然存在，写不成 `:formula`。

## 两个真实的坑（都被门禁抓住）

1. **聚合乘法。** `v_kpi_data_trust` 的粒度是「月 × 源对」，而压货/未登记促销是**月份级**属性，三行重复同一份值。整列求和 = 24，真值 = 8。为此声明了 `:DataTrustPrimaryRow`（钉死一个源对）。第一条谓词写错了源对名（`sellin_vs_sellout` 不存在），指标**返回 NULL 而不是 0**——这个失败方式是对的：错口径要吵，不能静默变零。
2. **`按` → `by` 的维度污染。** 属性名 `did_by_batch_batch_no` 让 camel 拆词得到 `by`，于是任何含「按」的问题都声称要按批次分组、拒绝回答。改名 `:didBatchNo` 后 28 条样例全绿。

## 看板

9 个面板 / 5 个分区 / 18 个 KPI / 6 条守恒恒等式 / 2 张明细表 / 1 个提案漏斗。

- **口径分层**：验收结论（增量贡献毛利）与领先信号（稀奶油占比）分开写；过程层与数据可信度只用于解释，不替代验收。
- **三条红线**：达成率 ≥ 目标、采纳率、R6 退役配方。**`op` 表达的是「判红的条件」**——写反了会让达标的板子显示全红（第一版就是这样，被 D7 的 recompute 逐条抓住）。
- **漏斗守恒**：112 = 100 + 12、100 = 59 + 41。为此补了两个补集指标，而不是画一张示意图。
- **数字全部走占位符**：`strict_numbers` 打开后，第一版散文里的「四个批次」「三项」「30%」全被判红，逐条改写。

验收结论：达成率 105.6%（达标），采纳率 59.0%（高于假设门槛），治理红一条——`lateRetiredCalls = 1`，即 2027-05 的 PR-X001 在配方退役之后仍引用退役版本（病理 2）。**红得对。**

## 门禁

```bash
PY=backend/.venv/bin/python
$PY backend/features/ontology/gates/check_structure.py         --profile .../cream_pilot_settings.json  # 387 checks, 0 failed
$PY backend/features/ontology/gates/check_samples.py           --profile ...                            # 28 samples, ALL PASS
$PY backend/features/ontology/gates/check_dashboard.py         --profile ...                            # 152 checks, 0 failed
$PY backend/features/ontology/gates/check_ontology_generic.py  --profile ... --truth .../truth.json     # GATES PASS
```

四门都已写进 `gates.json`。**逐条列出的 NOT RUN**：T1 手写教程（本 profile 不带，工作台自行派生）、窗口门禁（无指标声明 `:supportsSlot :TimeWindow`）、以及 4 条分组样例（D5 只做标量核对，分组样例归 `check_samples` 管）。

## Builder agent

`add_ontology_builder.py --key cream_pilot --datasource cream_pilot --theme "烘焙稀奶油扩品卖进" --apply` 注册了 **agent 398 `Ontology Builder (cream_pilot)`**：`db-ontology-build` 技能、`db_query_agent` + 四个 ontology 工具、`skill_params` 已解析到 `datasource=cream_pilot / ontology_key=cream_pilot`、已登记进 Settings → Ontology。

实测一轮：它自己跑完 structure / generic / guard 三门并报绿，随后在生成最终答复时撞上 `APITimeoutError`（网络，不是能力）。重试后答出了四条实测结果，其中两条值得记：

- 它把 `is_shadow` 的 2 行从采纳数里剔掉，得到 59 而不是 60；
- 它对「压货整列求和 24 vs 分组 8」给出正确解释（同一事实被三条对账口径各记一遍），但**主动声明自己没核到那个类名**——实际类名是 `:DataTrustPrimaryRow`，它猜的 `:DataTrustPair` 是错的。**猜错但声明了不确定，比猜对更值钱。**
