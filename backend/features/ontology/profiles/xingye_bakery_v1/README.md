# xingye_bakery_v1 —— 从一份业务文档建出来的第一份完整本体

> **这份 profile 的用途**：把 `db-ontology-build` 的 S0→S6 走完一遍，作为**参照实现**。
> 输入是 `backend/skills/builtin/db-ontology-build/examples/xingye-bakery/`（简报 + 生成器 + brief）；
> 输出是本目录（结构 / 含义 / 指标 / 样例 / 看板）。

## 一条竖切走完了什么

| 步 | 产物 | 门禁 | 结果 |
|---|---|---|---|
| S1 结构 | `ontology/01-structure.ttl`（10 类 / 56 属性 / 11 链接，含 6 个派生视图） | `check_structure.py` | **102 checks · 0 failed** |
| S2 含义 | `ontology/02-meaning.ttl`（3 个 `:physicalPredicate` 定义 + 2 组比率三件套） | `check_ontology_generic --family R` | PASS（R2 未声明 truth，NOT RUN 已点名） |
| S3 计算 | `metrics_ext.ttl`（17 条指标声明） | `--family C` | **compiled 16 · refused by name 1** |
| S4 护栏 | profile `guard` | `--family G` | PASS |
| S5 样例 | `samples.json`（8 条问题 + 手写 SQL 的第二条路径） | `check_samples.py` | **ALL SAMPLES PASS** |
| S6 看板 | `dashboard.json`（6 KPI / 4 面板 / 1 hole） | `check_dashboard.py` | **45 checks · 0 failed** |

## 这份本体最值得看的三处

1. **周报损率是一条拒绝，不是一个指标。**
   简报 §四 要「每家店每周的报损率」，简报 §三 说报损只有纸上的月底汇总。两句话在同一个文档里互相矛盾，
   本体的职责是把它说出来：
   `REFUSED weeklyWasteRate : 报损只有月度汇总（fact_waste_month 只有 month）→ 要让门店改成逐笔记`。
   它在看板上是一个 **hole**（D4 每次都会验"它现在仍然是拒绝"）。

2. **断货率的分子分母在同一个 grain 上。**
   断货是跨两张表的判定（销售在 `fact_sales`、实发在 `fact_store_daily_request`），所以判定落在
   视图 `v_store_sku_day` → `v_store_week`；指标只对视图的结果 count。7.385% 里的 1,836 与 24,860
   都是这一步的产物。**两个不同的分母口径**（有销售的格 vs 总配送次数）写在 `02-meaning.ttl` 里。

3. **派生量落在视图里，不在指标里。**
   `topup_qty = delivered − requested`、报损率的月内拉平，都在 `views.sql`。指标只做"对某一列求聚合"。
   这是 L21/L22 两条教训的实现。

## 重跑

```bash
P=backend/.venv/bin/python
S=backend/features/ontology/profiles/xingye_bakery_v1/xingye_bakery_v1_settings.json

# 造库（含六个故意栽进去的病理）+ 建视图
$P backend/skills/builtin/db-ontology-build/examples/xingye-bakery/gen_xingye_bakery.py --reset
PGPASSWORD=… psql -h 127.0.0.1 -p 5433 -U langconfig -d xingye_bakery -f backend/features/ontology/profiles/xingye_bakery_v1/views.sql

# 五道门禁
$P backend/features/ontology/gates/check_structure.py --profile "$PWD/$S"
$P backend/features/ontology/gates/check_ontology_generic.py --profile "$PWD/$S" --family R
$P backend/features/ontology/gates/check_ontology_generic.py --profile "$PWD/$S" --family C
$P backend/features/ontology/gates/check_samples.py --profile "$PWD/$S"
$P backend/features/ontology/gates/check_dashboard.py --profile "$PWD/$S"
```

> `check_dashboard.py` 只认**绝对路径**（它把 profile 当成相对 compiler 目录的路径解析）。

## 本版没做的（说清楚，不藏）

- **按门店看断货率**：分组比率要求分子分母同 grain，而"按门店"需要一个列属性承载 store_no；本版先给"按周"。
- **按品类看断货**：品类在 `dim_product`，要跨 `fact_sales` 聚合；本版只做了按品类的销售与报损。
- **目标值**：简报 §七 说运营总监没来，目标值待定 —— 所以本版没有任何阈值，看板也不说"应该压到多少"。
- **未识别商品归哪类**：业务方的决定，本版把它单列成「未识别」。

## 这份本体怎么"上线"的（答"要不要 apply"）

| 问题 | 答案 |
|---|---|
| 新建一个 key，要不要 apply？ | **不要。** 存在性来自目录：`installed()` 扫 `profiles/*/dashboard.json`，放下就能在 API 与 Ontology 活动里看见（`?refresh=true` 立刻重算） |
| 那 apply 管什么？ | **改一个已装的 key** 才必须走 `stage → 人 apply(confirmed=True)`：那条通道有逐字节回滚，且 `apply` 没有 `confirmed` 会直接拒绝 |
| 那新 key 还差什么才算"纳入工程纪律"？ | **`features/ontology/gates.json` 里的一条声明。** 不声明，整套 `scripts/ontology_gates.py` 会报 `has no gate declaration`——因为"没声明的门禁族不等于它过了" |
| 还差一个产物 | `ontology.html`（P2 检查标题必须等于 profile `title`）。用 `graph_view.py --title "<profile title>"` 生成，标题不一致会红 |

本 profile 的声明与实测（`scripts/ontology_gates.py --key xingye_bakery_v1` → **4 runs · 0 failed · 2 NOT RUN**）：

- `check_structure` 102/0 failed
- `check_ontology_generic` GATES PASS（R2 无 truth.json 的 `_definitions`、T1 无自带教程 —— 两条 NOT RUN 都点名）
- `check_samples` ALL SAMPLES PASS
- `check_dashboard` 45/0 failed
