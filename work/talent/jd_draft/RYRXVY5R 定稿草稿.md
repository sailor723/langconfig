# RYRXVY5R · 定稿草稿（按公司标准 JD 模板 51 字段）

> 客户原文 + 我方建议逐格填，**9 格能进判定**，其余标注清楚等谁确认。生成：`scripts/talent/draft_jd.py`。

| 状态 | 格数 | 进判定 | 说明 |
|---|---|---|---|
| 客户原文 | 9 | ✅ | 改一个字都不行（逐字引用在下面每行） |
| HR 侧 | 0 | ✅ | 客户稿没有，我方 HR 提的闸门 |
| 原文·空值 | 1 | ❌ 记「未知」 | 客户写了栏目没填 |
| 我方建议·待确认 | 41 | ❌ 未确认不进判定 | 有理由、有确认方 |
| 待客户给 | 0 | ❌ 记「不可判」 | 对所有人一样，不冤枉人 |
| 待客户确认 | 0 | ❌ 未确认不进判定 | 客户没写，但我方已有默认口径 |
| HR 模拟确认 | 0 | ⚠ 进判定但**未签字** | HR 对 AI 模拟的回复（模拟） |
| 不适用 | 0 | — | 条件字段，本岗位类别不触发 |

| 段 | 字段 | 名称 | 层级 | 值 | 状态 | 依据 | 待谁 |
|---|---|---|---|---|---|---|---|
| S1 | `F.JOB_TITLE` | 职务名称 | required | RYRXVY5R | **客户原文** | 文本规则：取文件名/抬头 | — |
| S1 | `F.MGMT_CATEGORY` | 岗位类别 | required | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S1 | `F.DEPARTMENT` | 隶属部门 | required | — | **原文·空值** | 原文「隶属部门」栏为空 | 客户补（栏目在、值是空的） |
| S1 | `F.REPORTS_TO` | 直接上司 | required | 部门主管 | **我方建议·待确认** | 原文「直接上司」栏为空；按组织层级模拟 | 客户/HR 确认 |
| S1 | `F.SUPERVISES` | 直接下属 | required | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S1 | `F.JD_JOB_GRADE` | 职级 | optional | E2（员工） | **我方建议·待确认** | 客户稿没有职级；按 员工岗 台阶套档 | 客户/HR 确认 |
| S2 | `F.JD_JOB_PURPOSE` | 岗位目的 | required | RYRXVY5R：在该部门内承担该岗位的核心职责，按公司标准与客户要求交付结果。 | **我方建议·待确认** | 客户稿没有岗位目的；按公司画像模板 + 部门名生成 | 客户/HR 确认 |
| S2 | `F.JD_SUCCESS_CRITERIA` | 关键成功指标 | required | 岗位目标按时完成率；客诉/返工件数下降；报表与异常闭环及时 | **我方建议·待确认** | 客户稿没有量化指标；按公司画像 KPI 模板 | 客户/HR 确认 |
| S3 | `F.AGE` | 年龄 | required | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.GENDER` | 性别 | optional | （不设限） | **我方建议·待确认** | 客户未写性别；按公司口径不筛 | 客户/HR 确认 |
| S3 | `F.EDU_LEVEL` | 学历 | required | 3 | **客户原文** | RY-01「Bachelor’s degree or higher」 | — |
| S3 | `F.EDU_MAJOR` | 专业 | required | marine engineering、mechanical engineering、project management、related disciplines | **客户原文** | RY-03「water purification industry; degrees in marine engineering, mechanical engineering,」 | — |
| S3 | `F.EDU_FULLTIME` | 是否全日制 | conditional | 不限 | **我方建议·待确认** | 客户未写全日制 | 客户/HR 确认 |
| S3 | `F.EXP_YEARS` | 总年限 | required | 3（海洋或水净化行业） | **客户原文** | RY-02「 Bachelor’s degree or higher, with at least 3 years of relevant experience in the marine or」 | — |
| S3 | `F.EXP_PROD_MGMT_YEARS` | 生产/运营管理年限 | required | 3（运营/生产管理） | **客户原文** | RY-04「3 years or above of operations/production management experience」 | — |
| S3 | `F.EXP_PROJECT_YEARS` | 项目管理年限 | conditional | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.EXP_SYSTEM_SCALE` | 经手系统规模 | required | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.EXP_DOMAIN` | 职能域 | conditional | 3（海洋或水净化行业） | **客户原文** | RY-02「 Bachelor’s degree or higher, with at least 3 years of relevant experience in the marine or」 | — |
| S3 | `F.SKILL` | 技能 | required | shipyard or marine equipment manufacturing is a plus; familiarity with marine engine；Knowledge of localization strategie… | **客户原文** | RY-06「shipyard or marine equipment manufacturing is a plus; familiarity with marine engine」；RY-07「Knowledge of localization strategies and p | — |
| S3 | `F.WT_PROCESS` | 水处理工艺能力 | required | shipyard or marine equipment manufacturing is a plus; familiarity with marine engine | **客户原文** | RY-06「shipyard or marine equipment manufacturing is a plus; familiarity with marine engine」 | — |
| S3 | `F.WT_EQUIP_MFG` | 设备制造能力 | conditional | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.WT_WATER_STANDARD` | 水质标准与法规 | required | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.CERTIFICATION` | 资格证书 | optional | ISO9001 | **客户原文** | 文本规则：原文（文本兜底：出现证照字样） | — |
| S3 | `F.HYGIENE_LICENSE` | 涉水产品卫生许可批件 | conditional | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.SPECIAL_OPERATION_CERT` | 特种作业证 | conditional | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S3 | `F.LANGUAGE_LEVEL` | 语言熟练度 | optional | （未要求） | **我方建议·待确认** | 客户未写外语要求 | 客户/HR 确认 |
| S3 | `F.COMPETENCY` | 职业素养 | optional | （列名不判，需结构化面试量表） | **我方建议·待确认** | 素质类没有数据项，对所有人不可判 | 客户/HR 确认 |
| S4 | `F.JD_DUTY_ITEMS` | 职责条目 | required | （待客户补） | **我方建议·待确认** | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| S4 | `F.JD_DELIVERY_SCOPE` | 交付范围 | required | 成套（供货 + 调试） | **我方建议·待确认** | 客户未写交付范围；按公司画像的成套供货口径 | 客户/HR 确认 |
| S4 | `F.DECISION_AUTHORITY` | 决策权限 | conditional | 按课级主管权限：停线、让步接收、供应商扣款需报部门主管 | **我方建议·待确认** | 客户未写决策权限；按课级主管惯例 | 客户/HR 确认 |
| S4 | `F.BUDGET_OWNERSHIP` | 预算与成本责任 | conditional | 部门品质成本与不良损失 | **我方建议·待确认** | 客户未写预算责任；按岗位职责推断 | 客户/HR 确认 |
| S4 | `F.CROSS_DEPT` | 跨部门接口 | conditional | 生产 / 工程 / 采购 / 客户 | **我方建议·待确认** | 客户未写跨部门接口；按公司组织推断 | 客户/HR 确认 |
| S5 | `F.JD_ACTIVITY_TEXT` | 内容 | required | （按职责条目执行，频次待定） | **我方建议·待确认** | 客户的事务表述表为空 | 客户/HR 确认 |
| S5 | `F.JD_ACTIVITY_FREQ` | 频次(日/周/月/年/偶发) | required | （按职责条目执行，频次待定） | **我方建议·待确认** | 客户的事务表述表为空 | 客户/HR 确认 |
| S6 | `F.SHIFT` | 班制 | conditional | 生产两班倒；办公室常白班；品质/工程岗随产线跟班 | **我方建议·待确认** | 客户稿没有班制；按公司画像（一线岗才触发） | 客户/HR 确认 |
| S6 | `F.JD_ENVIRONMENT` | 环境(噪音/粉尘/温度) | conditional | 有噪音（压接/注塑）、少量粉尘与助焊剂气味；通风区域作业 | **我方建议·待确认** | 客户稿没有作业环境；按公司画像 | 客户/HR 确认 |
| S6 | `F.JD_PHYSICAL_DEMAND` | 体力/站立/搬运 | conditional | 巡检需站立走动；无重物搬运（≤10kg） | **我方建议·待确认** | 客户稿没有体力要求；按公司画像 | 客户/HR 确认 |
| S6 | `F.JD_PPE` | 劳保/防护 | conditional | 进车间护目镜 + 静电手环；浸锡/注塑区耳塞 | **我方建议·待确认** | 客户稿没有劳保配置；按公司画像 | 客户/HR 确认 |
| S6 | `F.JD_SITE_DUTY` | 驻场/驻厂要求 | conditional | 项目期常驻 | **我方建议·待确认** | 客户未写驻场要求；按制造现场岗位惯例模拟 | 客户/HR 确认 |
| S6 | `F.JD_WORK_LOCATION` | 工作地点/厂区 | required | — | **我方建议·待确认** | 客户 10 份 JD 全没写厂区；按公司画像 | 客户/HR 确认 |
| S7 | `F.JD_HEADCOUNT` | 编制/招聘人数 | required | 1 人 | **我方建议·待确认** | 按公司画像编制口径（一个课/岗原则配 1 人，产线岗按编制） | 客户/HR 确认 |
| S7 | `F.AVAILABILITY` | 到岗日期 | required | ≤ 4 周 | **我方建议·待确认** | 客户没给到岗周期；按 4 周上限 | 客户/HR 确认 |
| S7 | `F.SALARY` | 薪资 | required | 8~12K，预算上限 12K | **我方建议·待确认** | 客户没给预算；按公司画像挂牌区间（判定前须换成客户真实预算） | 客户/HR 确认 |
| S7 | `F.AVG_TENURE` | 平均在职不低于 | required | ≥ 2 年 | **我方建议·待确认** | HR 闸门；按「平均在职不低于 2 年」 | 客户/HR 确认 |
| S7 | `F.RECENT_SEGMENTS` | 近 5 年任职不超过 | required | 近 5 年 ≤ 3 家 | **我方建议·待确认** | HR 闸门；按「近 5 年不超过 3 家」 | 客户/HR 确认 |
| S7 | `F.COMMUTE` | 可接受通勤 | required | 单程 ≤ 60 分钟（有厂车） | **我方建议·待确认** | HR 闸门缺取值；按「有厂车、单程一小时」 | 客户/HR 确认 |
| S7 | `F.JD_HIRING_REASON` | 招聘原因 | optional | 替补（原任离职） | **我方建议·待确认** | 客户未说明；按公司画像的替补优先口径 | 客户/HR 确认 |
| S7 | `F.JD_PLANT_STAGE` | 基地/产线阶段 | required | 扩产（1→N） | **我方建议·待确认** | 客户未写基地/产线阶段；按公司当前阶段模拟 | 客户/HR 确认 |
| S8 | `F.CLEARANCE` | 法律记录 / 无犯罪 | optional | 品质/关务/财务等敏感岗做入职背调（无犯罪 + 学历核验） | **我方建议·待确认** | 客户未提背调；按公司画像（敏感岗背调） | 客户/HR 确认 |
| S8 | `F.JD_CONFIDENTIALITY` | 保密/数据保密 | conditional | 接触客户图纸/BOM/体系文件的岗位签保密协议；竞业仅在涉密核心岗谈 | **我方建议·待确认** | 客户未提保密；按公司画像 | 客户/HR 确认 |
| S8 | `F.JD_CONTRACT_TYPE` | 用工类型/合同 | required | 全职（劳动合同制） | **我方建议·待确认** | 客户未写用工类型；按公司画像 | 客户/HR 确认 |

## 我方建议（客户没写，等确认后才进判定）

| 字段 | 名称 | 建议值 | 理由 | 谁确认 |
|---|---|---|---|---|
| `F.MGMT_CATEGORY` | 岗位类别 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.REPORTS_TO` | 直接上司 | 部门主管 | 原文「直接上司」栏为空；按组织层级模拟 | 客户/HR 确认 |
| `F.SUPERVISES` | 直接下属 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.JD_JOB_GRADE` | 职级 | E2（员工） | 客户稿没有职级；按 员工岗 台阶套档 | 客户/HR 确认 |
| `F.JD_JOB_PURPOSE` | 岗位目的 | RYRXVY5R：在该部门内承担该岗位的核心职责，按公司标准与客户要求交付结果。 | 客户稿没有岗位目的；按公司画像模板 + 部门名生成 | 客户/HR 确认 |
| `F.JD_SUCCESS_CRITERIA` | 关键成功指标 | 岗位目标按时完成率；客诉/返工件数下降；报表与异常闭环及时 | 客户稿没有量化指标；按公司画像 KPI 模板 | 客户/HR 确认 |
| `F.AGE` | 年龄 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.GENDER` | 性别 | （不设限） | 客户未写性别；按公司口径不筛 | 客户/HR 确认 |
| `F.EDU_FULLTIME` | 是否全日制 | 不限 | 客户未写全日制 | 客户/HR 确认 |
| `F.EXP_PROJECT_YEARS` | 项目管理年限 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.EXP_SYSTEM_SCALE` | 经手系统规模 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.WT_EQUIP_MFG` | 设备制造能力 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.WT_WATER_STANDARD` | 水质标准与法规 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.HYGIENE_LICENSE` | 涉水产品卫生许可批件 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.SPECIAL_OPERATION_CERT` | 特种作业证 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.LANGUAGE_LEVEL` | 语言熟练度 | （未要求） | 客户未写外语要求 | 客户/HR 确认 |
| `F.COMPETENCY` | 职业素养 | （列名不判，需结构化面试量表） | 素质类没有数据项，对所有人不可判 | 客户/HR 确认 |
| `F.JD_DUTY_ITEMS` | 职责条目 | （待客户补） | 客户稿没有这一项，也没有画像默认值 | 客户/HR 确认 |
| `F.JD_DELIVERY_SCOPE` | 交付范围 | 成套（供货 + 调试） | 客户未写交付范围；按公司画像的成套供货口径 | 客户/HR 确认 |
| `F.DECISION_AUTHORITY` | 决策权限 | 按课级主管权限：停线、让步接收、供应商扣款需报部门主管 | 客户未写决策权限；按课级主管惯例 | 客户/HR 确认 |
| `F.BUDGET_OWNERSHIP` | 预算与成本责任 | 部门品质成本与不良损失 | 客户未写预算责任；按岗位职责推断 | 客户/HR 确认 |
| `F.CROSS_DEPT` | 跨部门接口 | 生产 / 工程 / 采购 / 客户 | 客户未写跨部门接口；按公司组织推断 | 客户/HR 确认 |
| `F.JD_ACTIVITY_TEXT` | 内容 | （按职责条目执行，频次待定） | 客户的事务表述表为空 | 客户/HR 确认 |
| `F.JD_ACTIVITY_FREQ` | 频次(日/周/月/年/偶发) | （按职责条目执行，频次待定） | 客户的事务表述表为空 | 客户/HR 确认 |
| `F.SHIFT` | 班制 | 生产两班倒；办公室常白班；品质/工程岗随产线跟班 | 客户稿没有班制；按公司画像（一线岗才触发） | 客户/HR 确认 |
| `F.JD_ENVIRONMENT` | 环境(噪音/粉尘/温度) | 有噪音（压接/注塑）、少量粉尘与助焊剂气味；通风区域作业 | 客户稿没有作业环境；按公司画像 | 客户/HR 确认 |
| `F.JD_PHYSICAL_DEMAND` | 体力/站立/搬运 | 巡检需站立走动；无重物搬运（≤10kg） | 客户稿没有体力要求；按公司画像 | 客户/HR 确认 |
| `F.JD_PPE` | 劳保/防护 | 进车间护目镜 + 静电手环；浸锡/注塑区耳塞 | 客户稿没有劳保配置；按公司画像 | 客户/HR 确认 |
| `F.JD_SITE_DUTY` | 驻场/驻厂要求 | 项目期常驻 | 客户未写驻场要求；按制造现场岗位惯例模拟 | 客户/HR 确认 |
| `F.JD_WORK_LOCATION` | 工作地点/厂区 | — | 客户 10 份 JD 全没写厂区；按公司画像 | 客户/HR 确认 |
| `F.JD_HEADCOUNT` | 编制/招聘人数 | 1 人 | 按公司画像编制口径（一个课/岗原则配 1 人，产线岗按编制） | 客户/HR 确认 |
| `F.AVAILABILITY` | 到岗日期 | ≤ 4 周 | 客户没给到岗周期；按 4 周上限 | 客户/HR 确认 |
| `F.SALARY` | 薪资 | 8~12K，预算上限 12K | 客户没给预算；按公司画像挂牌区间（判定前须换成客户真实预算） | 客户/HR 确认 |
| `F.AVG_TENURE` | 平均在职不低于 | ≥ 2 年 | HR 闸门；按「平均在职不低于 2 年」 | 客户/HR 确认 |
| `F.RECENT_SEGMENTS` | 近 5 年任职不超过 | 近 5 年 ≤ 3 家 | HR 闸门；按「近 5 年不超过 3 家」 | 客户/HR 确认 |
| `F.COMMUTE` | 可接受通勤 | 单程 ≤ 60 分钟（有厂车） | HR 闸门缺取值；按「有厂车、单程一小时」 | 客户/HR 确认 |
| `F.JD_HIRING_REASON` | 招聘原因 | 替补（原任离职） | 客户未说明；按公司画像的替补优先口径 | 客户/HR 确认 |
| `F.JD_PLANT_STAGE` | 基地/产线阶段 | 扩产（1→N） | 客户未写基地/产线阶段；按公司当前阶段模拟 | 客户/HR 确认 |
| `F.CLEARANCE` | 法律记录 / 无犯罪 | 品质/关务/财务等敏感岗做入职背调（无犯罪 + 学历核验） | 客户未提背调；按公司画像（敏感岗背调） | 客户/HR 确认 |
| `F.JD_CONFIDENTIALITY` | 保密/数据保密 | 接触客户图纸/BOM/体系文件的岗位签保密协议；竞业仅在涉密核心岗谈 | 客户未提保密；按公司画像 | 客户/HR 确认 |
| `F.JD_CONTRACT_TYPE` | 用工类型/合同 | 全职（劳动合同制） | 客户未写用工类型；按公司画像 | 客户/HR 确认 |
