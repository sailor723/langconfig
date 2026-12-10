# cream_pilot 复现手册

整套东西能重来的最短路径。确定性来源：`gen_cream_pilot.py` 的 `SEED`（固定）与 `--reset`。

## 0. 前置

```bash
cd /Users/weiping/dev/Learn/langchain-ai/langconfig
PY=backend/.venv/bin/python
# 本机 shell 里有 PGPORT=5432，会盖掉脚本默认的 5433 —— 必须清掉
env -u PGPORT -u PGHOST -u PGDATABASE -u PGUSER -u PGPASSWORD ...
```

## 1. 建库（21 基表 + 25 视图）

```bash
env -u PGPORT -u PGHOST PGPASSWORD=langconfig_dev $PY \
  backend/scripts/mock/gen_cream_pilot.py --dbname cream_pilot --port 5433 --reset
```

输出末尾会打印每张表的行数与 `truth.json → work/pilot/truth.json`。

## 2. 四族门禁

```bash
cd backend
G=features/ontology/gates
P=features/ontology/profiles/cream_pilot/cream_pilot_settings.json
$PY $G/check_structure.py         --profile $P
$PY $G/check_samples.py           --profile $P
$PY $G/check_dashboard.py         --profile $P
$PY $G/check_ontology_generic.py  --profile $P --truth features/ontology/profiles/cream_pilot/truth.json
```

当前基线：structure **507** / samples **41 条全过** / dashboard / generic —— 全绿。
**NOT RUN 是结论不是通过**：generic 的 `T1 tutorial.json` 与窗口门禁会逐条列出。

## 3. 看板声明（用生成器，不手改 json）

```bash
$PY work/pilot/mk_cream_dashboard_v3.py     # 章节骨架与面板
# 之后对 dashboard.json 的增量修补（风险编号、业务名指标切换）是脚本化的，见下面的“增量”一节
```

## 4. 报告（方案第五节月报五段式）

```bash
$PY backend/scripts/build_ontology_report.py --key cream_pilot
# → work/cream_pilot/report.html
```

渲染器的三条规矩：占位符解析不了就拒写、散文里不许手打数字、表格的行就是指标的行。

## 5. 前端

```bash
npm run build      # 后端 :8765 服务 dist/
```

## 增量（在已有本体上继续改）

| 要改什么 | 改哪里 | 别忘了 |
|---|---|---|
| 加指标 | `metrics_ext.ttl` | `:grain`/`:universe`/`:aggregate` 必填；label 要能被自己的标签问出来（N1） |
| 加跨表维度 | 先在 `01-structure.ttl` 声明对象属性链（`:references`） | camel 名里不要出现 `by` |
| 加视图 | `gen_cream_pilot.py` 的视图段 + `01-structure.ttl` 建模 | `S1f` 会拦没建模的表 |
| 加面板 | 生成器 / `dashboard.json` | `bar` 一维、`stacked` 要两个指标、显示键必须是业务名 |
| 加红线 | `dashboard.json` 的 `policy` | 必须声明 `assumed` 或 `confirmed` |
| 加样本 | `samples.json` | 必须有第二条手写 SQL 路线 |

## 已知缺口（不要假装已解决）

1. **拒答率**：方案数据层点名，本 mock 无「客户拒答」事件 → 按名声明缺口，不造代理。
2. **促销/非促销拆分**：`fact_promotion` 只有 6 行登记，撑不起拆分分析（方案 R5 要求）。
3. **Value Ledger**：需要一次性/持续成本的财务口径（U10/U11），不在本数据集。
4. **NL 侧**：`nl.ask` 对部分问句会报出不存在的类名（如 `action 'ProgressWeighted'`）—— 是「人话 → 指标」这一层的缺陷，不是编译问题。已通过「标签即业务问句」绕开常见问法，根因未修。
