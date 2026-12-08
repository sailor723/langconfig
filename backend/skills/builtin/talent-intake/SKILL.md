---
name: "talent-intake（步0·接料：一份 JD + 一池简历 → 5~10 人短名单 + 报告）"
description: >-
  用户一次丢来「一份 JD + 一批简历」，想在聊天里直接拿到一份可执行短名单和一份能转发的报告时使用。
  这一条把后面的四步串起来：JD 抽原子要求 → 简历批量入池 → 池内筛选 → 出名单与报告。
  它**不重算判定**，只负责把料接对、把流程跑完、把结果讲清楚。
tags: [talent, intake, pipeline, shortlist, report]
triggers:
  - "我有一份 JD 和一批简历，帮我挑几个人"
  - "这批简历里哪些值得面？给我 5 个"
  - "把这些简历过一下这个岗位，出一份报告"
  - "上次那个岗位又来了几份新简历"
allowed_tools: [bash, read_any_file, write_file, edit_file, grep, list_files, glob, skill]
author: LangConfig
version: "1.0"
---

# 步 0 · 接料（JD + 简历池 → 短名单 + 报告）

## 一句话规矩

**料没接对之前，不许出名单。** 三件事必须齐：JD 有逐字引用、简历全部落盘、池清单写出来。
缺一件就先补齐或如实告诉用户"卡在哪"，不要把空的当满的报。

## 第 0 步——先确认材料，再动手

向用户确认三样（缺的用一句话问，不要一次问五个问题）：

| 要什么 | 允许的形式 | 落到哪 |
|---|---|---|
| 一份 JD | pdf / docx / txt / 直接粘贴的文本 | `work/talent/jd_links/<JD>.yaml` + `_source/<JD>.txt` |
| 一池简历 | 一个目录（pdf/docx）、或用户逐份给的路径 | `work/talent/pools/<JD>.yaml` 里的 ids |
| 要几个人 | 5–10 的整数；没给就默认 5，并说明"默认 5，可改" | 传给短名单脚本的 `--target` |

**JD 的名字（`<JD>`）由你定**，规则：能一眼认出来源，例如 `RYRXVY5R`、`ACME-品质经理`。
定了名字后面所有产物都用它，不许中途改名。

## 第 1 步——JD 落成引用

```bash
cd /root/langconfig/backend && env -u PGPORT .venv/bin/python -m scripts.talent.llm_draft_jd \
  --name <JD> --doc <原始件路径>
```

- 跑完先看它报的三行：**抽出几条 / 引文找不到几条 / 行号不符几条**
- 有引文没通过 → 按"原文整行"修（`source_text` 必须是原文一整行，`verbatim` 必须落在里面），
  再跑一次核对；**不许为了让它通过而改客户原话**
- 它提议的**新要求**（`新:REQ-xxx`）不许自己拍板入池，列出来问用户："这条新要求要不要收进库？"

## 第 2 步——简历批量入池

```bash
cd /root/langconfig/backend && env -u PGPORT .venv/bin/python -m scripts.talent.ingest_cv_batch \
  --jd <JD> --dir <简历目录> --limit 0
```

- 先 `--dry` 跑一遍看 id 预览（`<JD>-<文件名>`），确认没有重名再真跑
- 每份都走：OCR → LLM 抽取（带逐字引文）→ ABox + cv_facts 落盘
- **失败必须报**：脚本会把失败清单写进池文件的 `failed` 字段，你要在回复里点名哪几份失败、卡在哪一步
- 池清单 `work/talent/pools/<JD>.yaml` 是后面筛选的唯一范围 —— 不许绕过它去全库挑

## 第 3 步——出名单与报告

```bash
cd /root/langconfig/backend && env -u PGPORT .venv/bin/python -m scripts.talent.shortlist_report \
  --jd <JD> --target <5~10>
```

产物两份，都要告诉用户路径：

- `work/talent/shortlist/<JD>.yaml` —— 机读（含逐条四态、排除理由）
- `work/talent/reports/<JD>-短名单.md` —— 人读（可直接转发）

规则（脚本已实现，你只负责解释）：

1. **先排除**：只有 `essential` 要求被判「不满足」才剔除；读不到 / 判不了的一律保留
2. **再排序**：满足条数 → 未知条数，确定性，不含人工偏好
3. **为凑数放宽要记账**：`relaxed_out` 里的人在报告第四节列着

## 第 4 步——交付时说什么（照这个结构，别写成一坨）

1. **一句话结论**：池 N 份 → 保留 M → 入名单 K 人（目标 T）
2. **名单**：逐个一行，写"满足几条 / 未知几条"，外加一句这个人最像的地方
3. **必须说明的三件事**（少一条都算交付不合格）：
   - 全池「未知」合计多少条 —— 那是**一面要问的**，不是不合格
   - 这是**池内**名单，没做全库交叉比对，换一批简历结论会变
   - 排序反映"证据写下来多少"，写得细的人会靠前，这是已知偏差
4. **失败的简历**：有哪几份没接进来、卡在哪

## 绝对不要做

- 不许用"分数"给候选人排名并说"这个人更优秀" —— 只报满足/未知条数
- 不许把「读不到」写成「不满足」
- 不许在 JD 引文没过校验的情况下出名单
- 不许跳过池清单、直接在全库 278 人里筛
- 不许替用户决定要几个人（他给 5 就 5，给 10 就 10，没给就 5 并说明）

## 交付前回检（不许跳）

```bash
cd /root/langconfig/backend && env -u PGPORT .venv/bin/python -m scripts.talent.check_component_catalog
```

红了的处理顺序：先看是哪一条 gate、再决定是改数据还是改代码；**不许为了让门禁绿去改 gate**。
