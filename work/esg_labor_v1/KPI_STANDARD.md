# ESG · 劳工与人权：**这套评估到底要哪些 KPI**（逐字出处 + 我们的现状）

问题：「ESG 的 KPI 标准是什么」。
答案分两半：**这套评估要的那些 KPI 是写死在问卷里的**（可逐字核对），
**行业框架（SASB / GRI / ISSB）给的是披露主题、不是 KPI 清单**——两者不能互相替代。

---

## 1. 问卷要的 KPI（逐字，`cases/Ecovadis assessment questionnaire.xlsx`）

KPI 类题目只有一段：**LAB600xs「Labor & Human Rights Reporting」**，
题干是「On which of the following topics does your company report Key Performance Indicators (KPIs)?」，
四个可计分选项 = 四个主题，每个主题的 `Document guidelines` 里直接给了 KPI 例子：

| 主题 | 问卷原文给的 KPI 例子（逐字） |
|---|---|
| 员工健康与安全 | *absenteeism rate, number of employees trained on health and safety issues, number of employee health and safety risk assessments conducted* |
| 工作条件 | *number of employees covered with healthcare, employees satisfaction rate* |
| 职业发展与培训 | *number of skills trainings provided, number of employees with personal development plans, number of internal mobility cases* |
| 多元平等包容 | *number of employees trained on prevention of discrimination and harassment or on promotion of DE&I, percentage of female employees* |

环境侧同构（本切片未启用，列出来是为了对齐口径）：
- `ENV602xs`（环境披露）：*annual electricity consumption, renewable energy consumption, fuel consumption, total GHG and CO2 emissions, number of trainings conducted on energy conservation among employees*
- `ENV605xs`（能耗单项）：*Total energy consumption*

**注意一句原文**：LAB600 的选项说明写着「on top of the KPIs declared in the previous Labor Reporting question」——
意思是这几项是**追加披露**，评分看的是「你有没有在报」，不是「报得好不好」。
所以本体的判定规则是 `measured_kpi`：**有实测值才算，只写目标值不算**（这也是病理 P8）。

---

## 2. 我们现在有什么（`fact_kpi` 三行 + 已声明的 KPI 类指标）

`fact_kpi`（KPI 类主张的实测值，一行 = 一个主张的一个期间）：

| 主张 | KPI | 期间 | 目标 | 实测 | 判定 |
|---|---|---|---|---|---|
| `lab600_hs_kpi` | LTIFR（百万工时损工事故率） | 2026 | 2.50 | 3.10 | 有实测 → 可判 |
| `lab600_working_conditions_kpi` | 员工满意度（%） | 2026 | 75.00 | 71.00 | 有实测 → 可判 |
| `lab600_career_training_kpi` | 人均培训小时 | 2027 | 20.00 | **无** | **只有目标没有实测 → 不得分（P8）** |

除此之外，已有**可编译的 KPI 型指标**（不是 `fact_kpi`，而是从明细算出来的）：
`trainingCoverage`（H&S 培训覆盖率 76.92%，分母含承包商）、`hsEmployeeTrained` / `hsContractorTrained`、
`hsEmployeeHeadcount` / `hsContractorHeadcount`、`trainedByProgramWorkforce`（程序 × 员别）、
`untrainedByProgramWorkforce`（缺口）、`healthCheckupCoverage`（体检覆盖 15.38%）、`trainedHeadcount`。

---

## 3. 逐条对照：标准 KPI → 我们的数据 → 现状

| # | 标准 KPI（问卷原文） | 主题 | 数据在哪 | 现状 | 结论 |
|---|---|---|---|---|---|
| 1 | 员工满意度率 | 工作条件 | `fact_kpi.measured_value` | 已声明、有实测 | ✅ 已覆盖 |
| 2 | 受训人数（H&S） | 健康与安全 | `fact_training` + `dim_workforce` | `trainingCoverage` 等已声明 | ✅ 已覆盖 |
| 3 | 受训人数（DE&I） | DE&I | `fact_training`（DEI_TRAINING） | 明细在，**未单独声明** | 🟡 可加（有数据） |
| 4 | 人均培训小时 | 职业发展 | `fact_kpi`（无实测）+ `dim_program.hours` | 已声明，但无实测 → 不得分 | 🟡 事实如此（P8 病理），不是缺指标 |
| 5 | 技能培训「次数」 | 职业发展 | `dim_program`（有课程名/课时，**没有次数**） | 无 | 🔴 缺字段 |
| 6 | 体检覆盖人数/比例 | 健康与安全 | `fact_health_checkup` | `healthCheckupCoverage` 已声明 | ✅ 已覆盖 |
| 7 | 缺席率 absenteeism | 健康与安全 | **无任何字段** | 无 | 🔴 缺字段 |
| 8 | H&S 风险评估「次数」 | 健康与安全 | `dim_program`（只有「有没有定期复核/纠正计划」） | 无 | 🔴 缺字段 |
| 9 | healthcare 覆盖人数 | 工作条件 | **无字段** | 无 | 🔴 缺字段 |
| 10 | 有个人发展计划的人数 | 职业发展 | **无字段** | 无 | 🔴 缺字段 |
| 11 | 内部流动案例数 | 职业发展 | **无字段** | 无 | 🔴 缺字段 |
| 12 | 女性员工占比 | DE&I | **`dim_workforce` 只有 headcount，没有性别** | 无 | 🔴 缺字段 |
| 13 | LTIFR | 健康与安全 | `fact_kpi` | 已声明、有实测 | ✅ 已覆盖（问卷没点名，我们补的） |

一句话读这张表：**问卷点名的 11 个 KPI 里，我们真正能出数的只有 4 个**（满意度、H&S 受训、体检覆盖、DE&I 受训），
其余 7 个缺的是**数据源**，不是指标声明。

---

## 4. 该怎么处理这 7 个（三种做法，不要混）

1. **能算的立刻补声明**（有数据、只是没声明）：`trainedOnDEI`（DE&I 受训人数，走 `fact_training`）。
2. **缺字段的要按名拒绝**，不是返回 0：`absenteeismRate`、`femaleShare`、`healthcareCoveredCount`、
   `developmentPlanCount`、`internalMobilityCount`、`hsRiskAssessmentCount`、`skillTrainingCount` ——
   每条 `:refusalReason` 写清「本库没有这一列，要补的是 HR 系统的哪个字段」。
   **拒绝比编一个 0 有用**：0 会被读成「表现差」，而我们其实没采集。
3. **要补数据的，进下一期数据需求清单**：缺席率（考勤）、性别（花名册）、healthcare（福利）、
   个人发展计划/内部流动（HR 系统）、风险评估次数（EHS 台账）、培训次数（培训台账）。

---

## 5. 关于「行业标准」

`cases/2025版教材.epub`（CFA ESG 投资教材）里能查到的标准是**投资视角的披露框架**，
不是劳工 KPI 清单——搜到的原文只到这个粒度：

> SASB… has developed standards that help public companies in 11 sectors… to give investors material information
> GRI… provide guidance on disclosure across environmental, social, and economic factors for all stakeholders
> （SASB 2022 年并入 ISSB；CDSB / SASB / Integrated Reporting 合并为 IFRS 的 ISSB）

教材**没有**给「劳工与人权」的 KPI 表（全本 `KPI` 只出现 22 次，都指投资人衡量 engagement 的里程碑）。
所以：

- **这套评估的标准 = 问卷 LAB600 那四段 guidelines**（本文第 1 节，可逐字核对）；
- **行业框架**（GRI 401–405 / SASB 人力资本 / ISSB）用来选「还该报什么」，但不能拿它替换问卷口径；
- 两份东西混用最容易出的错：把 GRI 的指标写进申报，而问卷问的是另一件事。

---

## 6. 下一步（等你点头）

1. 把第 3 节标 🟡 的（DE&I 受训人数）补成声明，上板；
2. 把标 🔴 的写进拒绝清单（每个拒绝写「缺哪一列、该从哪个系统取」）；
3. 出一份「KPI 数据需求清单」给 HR/EHS：7 个字段、各自来源、口径、周期。
