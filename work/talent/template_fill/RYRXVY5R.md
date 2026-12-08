# RYRXVY5R · 标准模板试填（51 字段）

> 客户原文 42 行 · 引用 7 条 · 岗位类别 `None` · 部门 （空）

| 状态 | 数量 | 含义 |
|---|---|---|
| 原文 | 6 | 客户原文读得到 |
| 原文·空值 | 1 | 原文有栏目但值是空的（最该补） |
| HR 侧 | 0 | 客户没写，我方 HR 提的 |
| 缺 | 41 | 两边都没有（定稿需补/标不可判） |
| 不适用 | 3 | 本岗位类别不触发 |

| 段 | 字段 | 层级 | 判定 | 状态 | 依据 |
|---|---|---|---|---|---|
| S1 | `F.JOB_TITLE` | required | internal | **原文** | 客户抬头「RYRXVY5R」（/root/intake/JD-RYRXVY5R.clean.txt） |
| S1 | `F.MGMT_CATEGORY` | required | internal | **缺** | role_type 缺失 |
| S1 | `F.DEPARTMENT` | required | internal | **原文·空值** | 隶属部门栏为空 |
| S1 | `F.REPORTS_TO` | required | internal | **缺** | 原文没有「直接上司」这一栏 |
| S1 | `F.SUPERVISES` | required | internal | **缺** | 原文没有「直接下属」这一栏 |
| S1 | `F.JD_JOB_GRADE` | optional | internal | **缺** | 客户原文没有这一项 |
| S2 | `F.JD_JOB_PURPOSE` | required | not_judgeable | **缺** | 客户原文没有这一项 |
| S2 | `F.JD_SUCCESS_CRITERIA` | required | not_judgeable | **缺** | 客户原文没有这一项 |
| S3 | `F.AGE` | required | judgeable | **缺** | 客户原文没有这一项 |
| S3 | `F.GENDER` | optional | judgeable | **缺** | 客户原文没有这一项 |
| S3 | `F.EDU_LEVEL` | required | judgeable | **原文** | RY-01「Bachelor’s degree or highe」 |
| S3 | `F.EDU_MAJOR` | required | judgeable | **原文** | RY-03「degrees in marine engineer」 |
| S3 | `F.EDU_FULLTIME` | conditional | judgeable | **缺** | 客户原文没有这一项 |
| S3 | `F.EXP_YEARS` | required | judgeable | **原文** | RY-02「at least 3 years of releva」 等 2 条 |
| S3 | `F.EXP_PROD_MGMT_YEARS` | required | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.EXP_PROJECT_YEARS` | conditional | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.EXP_SYSTEM_SCALE` | required | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.EXP_DOMAIN` | conditional | judgeable | **原文** | RY-02「at least 3 years of releva」 等 2 条 |
| S3 | `F.SKILL` | required | judgeable | **原文** | RY-06「familiarity with marine en」 等 2 条 |
| S3 | `F.WT_PROCESS` | required | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.WT_EQUIP_MFG` | conditional | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.WT_WATER_STANDARD` | required | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.CERTIFICATION` | optional | judgeable | **缺** | 客户原文没有这一项 |
| S3 | `F.HYGIENE_LICENSE` | conditional | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.SPECIAL_OPERATION_CERT` | conditional | judgeable | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S3 | `F.LANGUAGE_LEVEL` | optional | judgeable | **缺** | 客户原文没有这一项 |
| S3 | `F.COMPETENCY` | optional | not_judgeable | **缺** | 客户原文没有这一项 |
| S4 | `F.JD_DUTY_ITEMS` | required | not_judgeable | **缺** | 客户原文没有这一项 |
| S4 | `F.JD_DELIVERY_SCOPE` | required | internal | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S4 | `F.DECISION_AUTHORITY` | conditional | internal | **不适用** | 条件字段（岗位类别=经理岗），本 JD 是 未知 |
| S4 | `F.BUDGET_OWNERSHIP` | conditional | internal | **不适用** | 条件字段（岗位类别=经理岗），本 JD 是 未知 |
| S4 | `F.CROSS_DEPT` | conditional | internal | **不适用** | 条件字段（岗位类别=经理岗），本 JD 是 未知 |
| S5 | `F.JD_ACTIVITY_TEXT` | required | not_judgeable | **缺** | 客户原文没有这一项 |
| S5 | `F.JD_ACTIVITY_FREQ` | required | not_judgeable | **缺** | 客户原文没有这一项 |
| S6 | `F.SHIFT` | conditional | internal | **缺** | 客户原文没有这一项 |
| S6 | `F.JD_ENVIRONMENT` | conditional | internal | **缺** | 客户原文没有这一项 |
| S6 | `F.JD_PHYSICAL_DEMAND` | conditional | internal | **缺** | 客户原文没有这一项 |
| S6 | `F.JD_PPE` | conditional | internal | **缺** | 客户原文没有这一项 |
| S6 | `F.JD_SITE_DUTY` | conditional | internal | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S6 | `F.JD_WORK_LOCATION` | required | internal | **缺** | 客户原文没有这一项 |
| S7 | `F.JD_HEADCOUNT` | required | internal | **缺** | 客户原文没有这一项 |
| S7 | `F.AVAILABILITY` | required | judgeable | **缺** | 客户 JD 与 HR 都没给（HR 闸门缺数据） |
| S7 | `F.SALARY` | required | judgeable | **缺** | 客户 JD 与 HR 都没给（HR 闸门缺数据） |
| S7 | `F.AVG_TENURE` | required | judgeable | **缺** | 客户 JD 与 HR 都没给（HR 闸门缺数据） |
| S7 | `F.RECENT_SEGMENTS` | required | judgeable | **缺** | 客户 JD 与 HR 都没给（HR 闸门缺数据） |
| S7 | `F.COMMUTE` | required | judgeable | **缺** | 客户 JD 与 HR 都没给（HR 闸门缺数据） |
| S7 | `F.JD_HIRING_REASON` | optional | internal | **缺** | 客户原文没有这一项 |
| S7 | `F.JD_PLANT_STAGE` | required | internal | **缺** | 模板里这个字段没有试填规则（要补 PROBES） |
| S8 | `F.CLEARANCE` | optional | judgeable | **缺** | 客户原文没有这一项 |
| S8 | `F.JD_CONFIDENTIALITY` | conditional | judgeable | **缺** | 客户原文没有这一项 |
| S8 | `F.JD_CONTRACT_TYPE` | required | internal | **缺** | 客户原文没有这一项 |
