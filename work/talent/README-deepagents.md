# Talent 深代理与技能总览

> 读到的事实来源：`backend/skills/builtin/talent-*/SKILL.md`（5 份）、
> `deep_agent_templates` 表 id 385–391、`work/talent/*`、`backend/scripts/talent/*`。
> 巡检日期 2026-12-08。

## 一、一张图

```
Deepagent 模板（prompt 1.9–4.6k，tools=[]，绑定 1 个 skill）
  └→ skill("<名字>") 读 SKILL.md 的规矩
      └→ bash: cd /root/langconfig/backend && env -u PGPORT .venv/bin/python -m scripts.talent.<脚本>
          ├→ 读 work/talent/*.yaml（字段 schema、要求库、组件目录、公司画像、评分模型）
          ├→ 读写 ABox（backend/features/ontology/profiles/talent_v1/abox.ttl）
          └→ 过门禁 check_component_catalog（当前 500+ 项）
```

两个必须知道的环境细节：**所有脚本都要带 `env -u PGPORT`**（否则连错库，脚本会以为数据不在）；
**仓库路径 `/root/langconfig` 硬编码在 prompt 里**。

## 二、五个活动（activity = 内置技能）

| 步 | 技能 | 行数 | 产物 | 一句话规矩 |
|---|---|---|---|---|
| 1 | `talent-jd-draft` | 260 | `work/talent/jd_links/<JD>.yaml` + `_source/<JD>.txt` | 客户原话一个字不许改，每条带行号可回查 |
| 2 | `talent-jd-final` | 192 | `jd_docs/<JD>.定稿.md`、`<JD>.fields.json`、`<JD>.待补清单.md` | 客户写了的照抄、没写的标「未写」，我方建议只进附录 |
| 3 | `talent-cv-shortlist` | 339 | `work/talent/shortlist/<JD>.yaml` | **只排除不挑选**（简历只覆盖 16% 数据项） |
| 4 | `talent-interview` | 341 | 一面记录 + `open_questions/<JD>.md` | 缺什么问什么，问完写不进字段等于没问 |
| 5 | `talent-final-pick` | — | 最终名单（≤5）+ 每人一句理由 | 四态排序，数据不够就说「现在挑不出来」 |

### 各步要点

**步 1 · JD 起草**（内部 6 段：环境 → 原文落盘 → 切原子要求 → 挂要求库 → 过门禁 → 交付回检）
- 优先**复用要求库**，不许就地发明新 ID；匹配不上才提议新 ID
- OCR 的错字、表格错位**要留着**，不许修（修了就回查不到）
- 两条"看着像绿的红"：门禁绿但引文跨行断句 / 门禁绿但新要求未入库

**步 2 · JD 定稿**
- `role_type` 未定就 **NOT RUN**，不许猜模板；经理岗（`manager.yaml`）/员工岗（`staff.yaml`）走不同段，`_common.yaml` 共用
- 客户原文 / HR 侧 / 我方建议 **三种来源分开放**
- 空白字段按"不填会怎样"分 A/B/C 三级，变成业务方真会填的回填表
- **定稿是重新生成出来的，不是手改的**

**步 3 · 短名单**
- 三档：读到且冲突 → 排除；读不到 → 保留；判不了 → 保留
- 目标人数来自 `jd_inputs/<JD>.yaml` 的 `shortlist_target: {min, max, asked_by}`；每次为凑数放宽都要记账
- **报排除，不报排序**

**步 4 · 一面**
- 一次访谈两份产物：① 补齐 JD 要的数据（主产品，第 5 步 8 成数据靠这步）② 一段整体评语（不进计算）
- 先出候选人档案 `cv_docs/<名>.定稿.md` 再打电话
- 模拟访谈允许，但**每份 JD 单独授权**（`interview_policy.yaml`），产物全程标「模拟」

**步 5 · 选人**
- 排序由脚本确定（满足条数 → 未知多少），agent 不重算
- 人数不在这步定（第 5b 步按 `final_input.final_max` 切）

## 三、五个深代理模板

| id | 名称 | 绑定技能 | 模型 | 状态 |
|---|---|---|---|---|
| 386 | Talent · 1 JD 起草 | talent-jd-draft | deepseek-v4-flash, T=0 | usage 0 |
| 391 | Talent · 2 JD 定稿 | talent-jd-final | 同上 | usage 0 |
| 385 | Talent · 3 短名单 | talent-cv-shortlist | 同上 | usage 0 |
| 388 | Talent · 4 一面 | talent-interview | 同上 | usage 0 |
| 390 | Talent · 5 选人 | talent-final-pick | 同上 | usage 0 |
| 389 | Talent · 4b | 已并入 4，停用 | — | 勿用 |

模板 `tools=[]`、`subagents=0`、`agent_docs≈5.3k`。**79 个模板全部 `usage_count=0`、`last_used_at=NULL`**：
这套 agent 从未通过平台入口跑过，实际产出都是直接跑 `python -m scripts.talent.*` 得到的。
**结论：复用的核心是脚本 + SKILL.md 的规矩，不是模板本身。**

## 四、五条贯穿全部技能的设计哲学

1. **不确定就说不知道**：`未知` ≠ `不满足`；缺失必须是 null，不是 0
2. **结论必须可回查**：能追到"原文第几行、逐字是什么"
3. **排序不是筛选**：短名单只做排除；分数只在第 5 步按确定规则算
4. **前提不满足就 NOT RUN**：`role_type` 未定、授权未给、数据未到，停下并说明，不许猜
5. **产物新鲜度可验证**：文件带输入指纹，输入一变旧产物过期，门禁会红

## 五、两层分工与实测（2026-12-08，RYRXVY5R × G Dong）

| 环节 | 负责 | 实测 |
|---|---|---|
| 读 JD → 原子要求 | LLM | 7 条；4 条引文过不了逐字校验，人工复核后 7/7 |
| 读简历 → 数据项 | LLM | 修掉截断后：年限/学历/专业命中；词表扩容后技能 3 → 9 条 |
| 判定 | 本体 | 学历/年限判对；专业因"点名口径"判不满足（已知设计取舍） |
| 拒答 | 本体 | 属性/组件未建的 3 条一律「不可判」，不猜 |
| 收口 | LLM | 会替本体拒答的格子硬答（如把 EPCIC 项目管理当生产管理） |

同一材料、同一 prompt、temp=0，LLM 两次跑有 **2/7 格翻面**；本体侧的错误则全部可定位到文件。

## 六、复用判断

- **可直接用**：步 1、步 2（只依赖 JD + 模板 + 要求库）
- **改造后可用**：步 3、4、5（需候选库、英文简历、行业词表）
- **不要用**：4b

本轮已为复用做掉的事：`component_catalog` 54 → 64 个组件（新增水处理工艺/设备制造/工程交付三类）、
`requirement_library` 68 → 69 条（+`REQ-D-LOCALIZATION`）、`promote_cv`（草稿 → ABox，默认 dry）、
`judge_all` 去重（同一要求被引用两次时"带取值者优先"）。
