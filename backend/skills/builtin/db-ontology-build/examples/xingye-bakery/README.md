# 星野烘焙 —— 一份完整的 S0 输入样例（文档 + 库 + brief）

> **这份目录为什么存在**：`db-ontology-build` 的 S0 说"输入是一份业务文档**和**一个数据库"。文档里这句话很像常识，但没人见过**一份真的**：多长、写到什么颗粒度、哪些东西必须由业务方说、哪些必须留空。
>
> 这里给一份完整的、可复跑的：**业务文档 → 生成的库 → 反省出的 brief**。三步都能在五分钟内重跑。

## 三个文件、三步

| # | 文件 | 是什么 | 谁产出 |
|---|---|---|---|
| 1 | `brief.md` | **业务文档**（访谈整理稿）。一页半，业务语言，**故意留三处模糊** | 业务方 + FDE 整理 |
| 2 | `gen_xingye_bakery.py` | 按这份简报生成数据库的**确定性生成器**（seed 固定） | 人写一次，之后每次一样 |
| 3 | `xingye_bakery.dataset.json` | 把 `brief.md` 的每条断言变成**一条查询** | 与 2 同源 |
| 4 | `xingye_bakery.brief.json` | `introspect_db.py` 的真实输出（S1 的输入） | 脚本产出 |

```bash
cd <repo>
P=backend/.venv/bin/python
D=backend/skills/builtin/db-ontology-build/examples/xingye-bakery

# 1) 造库（drop/create + 填数据）
$P $D/gen_xingye_bakery.py --reset

# 2) 证明这份数据仍然说着简报说过的话（28 条断言）
PGHOST=127.0.0.1 PGPORT=5433 PGUSER=langconfig PGPASSWORD=••• PGDATABASE=xingye_bakery \
  $P backend/skills/builtin/generate-mock-dataset/scripts/check_dataset.py --spec $D/xingye_bakery.dataset.json
# → 28 checks, 0 failed

# 3) 反省成 brief（S1 的输入）
$P backend/skills/builtin/db-ontology-build/scripts/introspect_db.py \
   --dsn "host=127.0.0.1 port=5433 dbname=xingye_bakery user=langconfig" \
   --sample-nulls --out $D/xingye_bakery.brief.json
```

**凭据从不进 spec**：`xingye_bakery.dataset.json` 只写"哪一份数据集"，host/port/user/password 由 `PGHOST/PGPORT/PGUSER/PGPASSWORD` 给——这是 `check_dataset.py` 的规矩，也是本仓库的规矩。

## 数据形状（实测）

| 表 | 行数 | 说明 |
|---|---|---|
| `dim_store` | 27 | 7 个城市；含面积、有无现烤间、`is_franchise` |
| `dim_product` | 12 | 4 个品类（面包 / 蛋糕 / 西点 / 饮品），含成本价与零售价 |
| `fact_store_daily_request` | 23,805 | 每天每店每商品：申请量、实发量 |
| `fact_sales` | 49,897 | 收银流水，**时间到分钟** |
| `fact_waste_month` | 282 | 报损：**只有月、门店、品类**，没有发生时间 |

窗口：2026-03-02（周一）起 12 周（84 天），3 个自然月。

## 故意栽进去的六个病理（每个都对应简报里的一句话）

| # | 病理 | 在数据里怎么体现 | 本体必须怎么处理 |
|---|---|---|---|
| P1 | **报损没有发生时间** | `fact_waste_month` 只有 `month` 列 | **按周/按日看报损 → 按名拒绝**，理由"只有月度汇总" |
| P2 | **电话补送不登系统** | 1,007 行 `delivered_qty > requested_qty` | 断货率的**分母**成为一个必须问的问题 |
| P3 | **断货事件** | 1,836 个 (店, 商品, 日)：1,055 个压根没有要货行，781 个实发为 0 | 定义能算，但"没有要货行算不算"**必须问** |
| P4 | **一条缺失记录** | `S014` 在 2026-04-11 全空（销售、要货都没有） | 任何"每店每周"的分母不能假设 27×7 |
| P5 | **未识别商品** | 120 条销售 `sku IS NULL` | "按品类"之前先决定它归哪一类 |
| P6 | **恒定列** | `dim_store.is_franchise` 只有 1 个取值（全是直营） | **不许当维度建模**——建了等于没建 |

## 这份样例最值钱的地方

**它自带一个必须被拒绝的请求。**

简报四·2 要「每家店每周的报损率」，而简报三说报损只有月度汇总。所以正确的交付是：

```
REFUSED  weeklyWasteRate  : 报损只有月度汇总（fact_waste_month 无发生时间）
                            → 只能给月度 wasteRate；要按周，得先让门店改成逐笔记
```

这句话写进拒绝清单，比硬算一个"周报损率"有价值得多——它把"做不到"提前变成了与业务方的契约。

**第二值钱的是三条已经吵定的口径**（简报五）：成本价、周一起算、断货定义。S0 的 `answers.json` 里它们可以标 `assumed: false`，直接进声明，不需要再问。

## 三处在课堂上会被问到的模糊

讲师用这份样例时，这三处一定有人问：

1. **断货率的分母**是"有需求的次数"还是"总配送次数"？
2. **门店之间差多少**，差在报损率还是断货率上？
3. 报损只有月粒度，**却要"按品类看哪个最亏"**——能做，但交付物上必须写"只能按月，不能按周"。

## 重跑一次会怎样

生成器 seed 固定（`20261213`）、窗口固定（`2026-03-02` 起 84 天）、不读时钟。所以**任何一台机器上重跑，行数与每个数字都一样**——这就是为什么 `dataset.json` 里能写死 `2073` 和 `781`。

改了生成器就要重跑第 2 步；红了说明改坏了故事，不是改坏了断言。

## 已经用它建出一份完整本体

`backend/features/ontology/profiles/xingye_bakery_v1/` 是这份输入走完 S1→S6 的结果：10 个类、
17 条指标声明、8 条样例、4 个面板、1 个 hole（周报损率）。五道门禁：结构 102 checks 绿、
R/C/G 全过、样例全过、看板 45 checks 绿。想了解"输入最终该长成什么样"，读那份 profile 的 README。
