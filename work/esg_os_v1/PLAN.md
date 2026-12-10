# ESG 战略 OS · 项目经营（`esg_os_v1`）—— 决定与计划（单文档）

key：`esg_os_v1` · 库：`esg_labor`（与 `esg_labor_v1` **同一个库**）
出处：`cases/ESG Strategic OS-flow.html`（13 节点 / 6 阶段 / 15 条边 / 5 条边界 / 6 条红线）
状态：三门绿（structure 237 / samples 14 ALL PASS / dashboard 109）· 发布停在 **staged**。

---

## 0. 这一页是什么、不是什么

**是**：一家半导体智能装备企业做 ESG 战略 OS 试点时，**项目经营者**要回答的那张板——
这个项目现在能不能继续、凭什么继续、钱在哪一层、红线踩住没有。

**不是**：合规评估页。合规评估（EcoVadis 20 个可得分主张、2 站点、55 份文件配额）在
`esg_labor_v1`，同一库、另一个本体、另一张板。两页并行，互相指向，**不重复建模**。

这条分界不是审美选择。之前那张板把「合规得几分」和「项目该不该继续」压在同一页，
结果是：读者看到 60% 的得分率，会以为项目状态是 60%。**这两件事没有换算关系**——
得分率是文档覆盖，项目状态是门禁与红线。

---

## 1. 决定

| # | 决定 | 理由 | 反转成本 |
|---|---|---|---|
| **O1** | **两页并行**，不做成一页的两段 | 合规与经营是两个读者、两个问题；压在一起时读者会拿得分率当项目状态 | ❌ 重排 |
| **O2** | 同一个库 `esg_labor`，两个本体各自只声明自己读的事实 | 两套库会让「同一件业务事实」有两个版本；一张表两个出处时，谁都说自己对 | ⚠️ 建第二套库 |
| **O3** | 节点/阶段/边/边界/红线**逐字取自流程图**，带 `ESG-OS-flow#<node-id>` 出处 | 没有出处的流程节点就是编的；`data-node-id` 可以与原图逐字对照 | ✅ 改声明 |
| **O4** | OC 69/100 · Red · 暂缓立项 **存成判定，不造公式** | 流程图给了结果，没给组成与权重；编一套权重会得到一个看起来合理、无法追溯的分（同 `esg_labor_v1` 的 D8 精神） | ✅ 删一行 |
| **O5** | 六条红线的**文字**逐字来自流程图，**阈值是 mock 假设**，`basis_zh` 逐条标明 | 图原话是「试点前先定阈值」——阈值必须存在，否则红线只是口号；但阈值不是文档给的，必须写在数据里 | ✅ 改一列 |
| **O6** | 价值三层（预测/确认/已验证）**分开存**，缺的那层进 `os_value_gap`（带原因），**不写 0** | 「还没成立」与「是零」指向相反的动作；`valueVerifiedTotal` 因此返回 **NULL** | ✅ 改谓词 |
| **O7** | 双口径毛利/人工成本**差额由视图派生**（管理 − 财务），指标只读派生列 | 三个数各自取整再相减会漏出几分钱，而图上注记写着「两者之差」（cream 的 L22） | ✅ 改一列 |
| **O8** | 报表颗粒度的视图（`v_os_*`）也建模，与基表**并存** | 只建基表时分组键是 `01`、`A` 这样的码值；图上要写「战略与商业」「样本 A · 前道设备厂」 | ⚠️ 加视图 |
| **O9** | 门禁/红线/边界做**清单**而不是图 | 六条红线单位不同（占比/计数/倍数），画成柱状图会诱导比较，而那些数没有共同单位 | ✅ 换渲染 |
| **O10** | 本板**没有可筛选维度**，声明 `no_filterable_dimension` | 三个样本、六个阶段，任何切片都切出一个不值得读的格子；不声明它，门禁只能报 NOT RUN | ✅ 加声明 |

---

## 2. 看板结构（按流程图自己的顺序）

| 章节 | 回答什么 | 面板 |
|---|---|---|
| ① 判定 | 该不该继续？ | 机会诊断得分率（KPI）+ 立项前置确认状态 |
| ② 范围 | 首期做多大、不做什么 | 样本数（KPI）+ 首期边界逐条（清单） |
| ③ 进度 | 走到哪一步 | 阶段×状态（堆叠）+ 节点进度（条形）+ 已完成节点（KPI） |
| ④ 证据链 | 凭什么信这些数 | 证据等级（环形）+ 等级×指标（矩阵）+ 可追溯（KPI） |
| ⑤ 门禁 | 门禁拦住了什么 | DoD 通过项（KPI）+ 复盘决策门（条形）+ 检查项逐条（清单） |
| ⑥ 双口径与价值 | 钱在哪一层 | 双口径毛利（条形+悬停差额）+ 人工两口径 + 未对账（KPI）+ 价值分层（堆叠/环形/缺口） |
| ⑦ 治理、复制与诊断 | 怎么变成生意、哪些还不确定 | 红线状态（环形）+ 已触发红线（KPI）+ 复制与付费 + 诊断三分法 |

**散文里的数字一律是占位符**（本板 `strict_numbers: true`）：手打一个数，D7b/D7c 就红。

---

## 3. 数据（全部 mock，`as_of 2027-09-30`）

`gen_esg_labor.py` 在同一库里多生成 19 张 `os_*` 表（+1 张 `dim_os_opportunity`）与 11 张 `v_os_*` 视图，
SEED 固定、无随机。**状态、金额、阈值都是造的**；图里给的（节点、阶段、边、边界、红线的文字，
以及 OC 69/100 · Red · 暂缓立项）不是。

故事线（故意做成一个**进行到一半、有真实卡点**的项目）：

- 机会诊断 Red → 暂缓立项 → 立项前置已补齐 → 立项；
- 阶段 01/02/03 走完，04 在跑，05 起步；13 节点完成 8、有阻塞原因 5；
- DoD 4/4 通过；复盘决策门已开一次，结论「调整」（最后一个样本的窗口未到，延后）；
- 双口径毛利差 465,000 元，其中 1 个样本的差异未解释（= 红线 R2 的实测值）；
- 价值：预测 5,310,000 / 确认 1,720,000 / **已验证没有**（缺口 5 条，各带原因）；
- 红线 3 条已触发（R2 差异不可解释 / R3 一个指标未追溯 / R6 已验证价值低于投入）。

---

## 4. 门禁

```
check_structure          237 checks · 0 failed
check_samples             14 gated · ALL PASS（含 2 条按名拒绝）
check_dashboard          109 checks · 0 failed（含 7 条 D3 恒等式）
check_ontology_generic   刻意未声明（它要 profile 目录里的 truth.json，而答案按纪律放 work/）
```

`truth.json` 在 `work/esg_os_v1/`（不进 git、不进 agent 可读目录），
27 个 headline 数各配一条手写 SQL，13 条 invariants —— 全部实测一致。

---

## 5. 复现

```bash
# 造库（含项目 OS 层；--reset 会 DROP esg_labor，两个本体共用）
env -u PGPORT -u PGHOST PGPASSWORD=langconfig_dev \
  backend/.venv/bin/python backend/scripts/mock/gen_esg_labor.py --dbname esg_labor --reset

# 声明（脚本生成，别手改 JSON）
backend/.venv/bin/python work/esg_os_v1/mk_structure_ttl.py     # 01-structure.ttl
backend/.venv/bin/python work/esg_os_v1/mk_os_dashboard.py      # dashboard.json

# 门禁
cd backend
env -u PGPORT .venv/bin/python features/ontology/gates/check_structure.py \
  --profile "$PWD/features/ontology/profiles/esg_os_v1/esg_os_v1_settings.json"
env -u PGPORT .venv/bin/python features/ontology/gates/check_samples.py   --profile …
env -u PGPORT .venv/bin/python features/ontology/gates/check_dashboard.py --profile …

# 发布（只到 staged，等人 confirmed=true 才 apply）
```

---

## 6. 已知缺口（点名，不假装覆盖）

- **OC 的组成与权重**：不在文档里 → 按名拒绝（`ocBreakdown`）。想做分项，要评估方法，不是猜。
- **阶段排期**：流程图是流程不是甘特图，节点之间没有工期 → 本板不给日期。
- **行业包里其他企业**：首期只有三个同行业样本；复制到同类企业是下一期的事。
- **跨样本排名**：首期明确不做（样本未校准前比优劣，比的是谁的数据更齐）。
- **report.json**：本板暂未生成文档体裁的报告（合规板有）；退出红线台账目前靠清单 + `ontology_ask`。

---

## 7. 报告（document genre）

`report.json` → `work/esg_os_v1/report.html`（渲染器 `backend/scripts/build_ontology_report.py`）。
十节：判定与前置 → 阶段与节点台账 → P0 证据链 → 门禁 → 双口径 → 价值分层 → 退出红线台账
→ 首期边界与复制路径 → Agent 诊断三分法 → 按名拒绝与读不到的东西。

看板与报告的分工：**看板回答「现在能不能继续」，报告回答「这个判断凭什么、下一步谁做什么」**。
所以看板上的清单（红线、边界、DoD 检查项）在报告里展开成逐条台账，而看板上的图在报告里不出现——
报告是文档体裁，不重复画图。

渲染器有三条硬规则（不改就会被它拒绝写文件）：每个 `{指标}` 必须编译出值；散文里不许有手打数字
（中文数字 + 量词同样不许）；表格的行必须是指标自己的行。实测 `63 compiled / 2 declared refusals / 0 hand-typed numbers`。

## 8. 这一轮修掉的平台问题（都在引擎层）

1. `run_dashboard.panel_metric_refs` 漏收 `details` → KPI 悬停里的附加数字客户端拿不到数据。
2. `check_dashboard` 的 D1「堆叠柱高度必须一维」把 `details` 也算进高度规则 → 正确面板被判红。
3. `nl._fallback_intent` 先命中先赢、且规则路径上 `:askedAs` 不算证据 → 「门禁过了几项」答成类计数。
   改为**最长声明面胜出** + 别名也算逐字命中。
4. `build_ontology_report` 只从 prose 的 `text` 收集占位符 → `list` 项或 `table` 注记里的 `{指标}`
   被校验却从不编译，报告直接无法生成。改为按整份声明递归收集。
5. `sqlgen` 增加 `:orderBy`：分组指标默认按值降序（排名），而阶段 / 等级 / 红线编号是**有序维度**，
   按值排会让报告把「试点执行」排到「战略与商业」前面。`ORDER BY min(列) ASC`（该列不进取 GROUP BY 时用聚合包裹）。
