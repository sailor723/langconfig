# 标准模板 × 5 份客户 JD：试填汇总

> 模板 **51** 字段 × **6** 份京东 = **306** 格，由 `scripts/talent/check_template_fill.py` 现算，不手写。

| 状态 | 格数 | 占 |
|---|---|---|
| 原文 | **77** | 25.2% |
| 原文·空值 | **5** | 1.6% |
| HR 侧 | **5** | 1.6% |
| 缺 | **201** | 65.7% |
| 不适用 | **18** | 5.9% |

## 一、每份 JD 的填空情况

| JD | 岗位类别 | 引用 | 原文 | 原文·空值 | HR 侧 | 缺 | 不适用 |
|---|---|---|---|---|---|---|---|
| RYRXVY5R | None | 7 | 6 | 1 | 0 | 41 | 3 |
| 专案工程师 | staff | 9 | 10 | 0 | 0 | 38 | 3 |
| 业务跟单 | staff | 9 | 14 | 0 | 0 | 34 | 3 |
| 关务报关员 | staff | 17 | 15 | 2 | 0 | 31 | 3 |
| 副总助理 | staff | 16 | 18 | 0 | 0 | 30 | 3 |
| 品质经理 | staff | 15 | 14 | 2 | 5 | 27 | 3 |

## 二、5 份 JD **全都填不出来**的字段（这就是标准模板的价值）

共 **21** 个。客户从来不写，但定稿/管理要用 —— 由我方按标准补齐：

| 段 | 字段 | 名称 | 层级 | 判定 | 数据项 |
|---|---|---|---|---|---|
| S1 | `F.JD_JOB_GRADE` | 职级 | optional | internal | — |
| S2 | `F.JD_JOB_PURPOSE` | 岗位目的 | required | not_judgeable | — |
| S3 | `F.EXP_PROD_MGMT_YEARS` | 生产/运营管理年限 | required | judgeable | — |
| S3 | `F.EXP_PROJECT_YEARS` | 项目管理年限 | conditional | judgeable | — |
| S3 | `F.EXP_SYSTEM_SCALE` | 经手系统规模 | required | judgeable | — |
| S3 | `F.WT_PROCESS` | 水处理工艺能力 | required | judgeable | — |
| S3 | `F.WT_EQUIP_MFG` | 设备制造能力 | conditional | judgeable | — |
| S3 | `F.WT_WATER_STANDARD` | 水质标准与法规 | required | judgeable | — |
| S3 | `F.HYGIENE_LICENSE` | 涉水产品卫生许可批件 | conditional | judgeable | — |
| S3 | `F.SPECIAL_OPERATION_CERT` | 特种作业证 | conditional | judgeable | — |
| S4 | `F.JD_DELIVERY_SCOPE` | 交付范围 | required | internal | — |
| S6 | `F.SHIFT` | 班制 | conditional | internal | — |
| S6 | `F.JD_ENVIRONMENT` | 环境(噪音/粉尘/温度) | conditional | internal | — |
| S6 | `F.JD_PHYSICAL_DEMAND` | 体力/站立/搬运 | conditional | internal | — |
| S6 | `F.JD_PPE` | 劳保/防护 | conditional | internal | — |
| S6 | `F.JD_SITE_DUTY` | 驻场/驻厂要求 | conditional | internal | — |
| S6 | `F.JD_WORK_LOCATION` | 工作地点/厂区 | required | internal | — |
| S7 | `F.JD_HEADCOUNT` | 编制/招聘人数 | required | internal | — |
| S7 | `F.JD_HIRING_REASON` | 招聘原因 | optional | internal | — |
| S7 | `F.JD_PLANT_STAGE` | 基地/产线阶段 | required | internal | — |
| S8 | `F.JD_CONTRACT_TYPE` | 用工类型/合同 | required | internal | — |

另有 **3** 个条件字段在这 5 份京东里没触发（都是经理岗字段，而 5 份京东按原文「直接下属无」全判员工岗）：`F.DECISION_AUTHORITY`、`F.BUDGET_OWNERSHIP`、`F.CROSS_DEPT`

## 三、客户**写了栏目却留空**的字段（补的优先级最高）

| 段 | 字段 | 名称 | 几份空 | 说明 |
|---|---|---|---|---|
| S1 | `F.DEPARTMENT` | 隶属部门 | 2/5 | RYRXVY5R、关务报关员 |
| S1 | `F.SUPERVISES` | 直接下属 | 1/5 | 关务报关员 |
| S5 | `F.JD_ACTIVITY_TEXT` | 内容 | 1/5 | 品质经理 |
| S5 | `F.JD_ACTIVITY_FREQ` | 频次(日/周/月/年/偶发) | 1/5 | 品质经理 |

## 四、HR 侧 5 条闸门：5 份 JD 里各有几份有数据

| 字段 | 名称 | HR 侧有 | 缺 |
|---|---|---|---|
| `F.AVAILABILITY` | 到岗日期 | 1/5 | 5/5 |
| `F.SALARY` | 薪资 | 1/5 | 5/5 |
| `F.AVG_TENURE` | 平均在职不低于 | 1/5 | 5/5 |
| `F.RECENT_SEGMENTS` | 近 5 年任职不超过 | 1/5 | 5/5 |
| `F.COMMUTE` | 可接受通勤 | 1/5 | 5/5 |
