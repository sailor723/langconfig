# PII 清洗（Curator）

> 这份文档回答一个问题：**候选人语料要经过什么，才允许进入判定链、数据库、ABox 和 LLM 上下文。**
> 结论先给：**清洗是唯一入口**，一次都不许绕；确定性层做批量，Curator agent 只做"规则认不出的残余"，
> 而 agent 的建议必须可审阅、可拒绝、可复核。

## 为什么要做（不是合规摆设）

语料是唯一会离开这栋楼的东西：它要进 OCR、进 LLM 上下文、进 `talent_db`、进 ABox、进 agent 工作区。
PII 一旦进去，后面每一步都在复制它 —— 之后无论怎么删原件，副本已经散出去了。

落项时的实测（2026-11-26，`work/talent/cv_text`）：

| 项 | 实测 |
|---|---|
| 正则可命中的手机号 | 2 个 |
| 18 位身份证号 | 2 个 |
| 文件名直接带姓 + 年限 | `【专案工程师_东莞 10-15K】徐__ 7年.txt`、`游__37岁专案.yaml` 一类 |
| 导出方"已打星"的 PII | `150****2242`、`eeee@*`、`黄* *` —— **打星不等于匿名**，前 3 位 + 后 4 位足以定位 |
| 照片 | 源是 PDF/DOCX，走 `pdftoppm` + OCR，照片就躺在中间产物里 |

## 三层结构

```
raw/（客户原件：work/talent/cv_text、cv_mock、uploads/）   ← 任何 agent 都读不到
   │
   ▼  ① 确定性层  python -m scripts.talent.curate_cv
       · 先剥图片（docx: word/media + a:blip；pdf: image xobject），只留 has_photo 事实
       · 再掩文本（标签字段 + 实体正则 + 公司名词形）
       · 每步记一条变换：rule / class / before_sha256 / after（原文不落日志）
   ▼
masked/（backend/data/talent/masked，agent 可读）        ← 判定链在这里读
   │
   ▼  ② Curator agent（只出 proposals，不改数据）
   ▼
proposals.yaml（work/talent/curation/）→ 人审 → 下一轮确定性层补规则
```

**为什么 `masked/` 落在 `backend/data/talent/`**：agent 的文件工具只在允许根里工作
（`backend/outputs/users/<id>`、`backend/data`、仓库 `data/`…），`work/` 不在其中；而 raw 语料正好在 `work/` 下
—— 这条路径选择本身就是权限设计：**agent 能读清洗后的，读不到原始的**。

## 策略：`work/talent/pii_policy.yaml`（派生，不是手写）

```bash
python -m scripts.talent.build_pii_policy          # 生成
python -m scripts.talent.build_pii_policy --check  # 门禁用（是否最新）
```

来源三份，缺一不可：`field_schema.yaml`（80 字段）× `component_catalog.yaml`（维度→属性→prop）
× `requirement_library.yaml`（61 条要求、13 个被判 attribute）。派生规则只有一句：

> **判定链读的字段，按判定粒度保留；不被判的身份字段，一律删或代名化。**

落成四类操作：

| class | 含义 | 例子（80 字段里的实测分布） |
|---|---|---|
| `redact` | 删除，不还原 | 身份证、银行卡、籍贯、婚育、政治面貌、民族、身高体重、JD 审批人姓名（**5 字段 + 7 类实体**） |
| `pseudonymise` | 换代号，凭 vault 可逆 | 姓名→`CAND-`、电话/邮箱→`CONTACT-`、公司→`ORG-`、院校→`SCHOOL-`（**6 字段**） |
| `generalise` | 降到判定粒度 | 出生日期→年龄、薪资→K 区间、地址→城市、校名→院校代号（**6 字段**） |
| `keep` / `keep_fact_only` | 判定要读的，别动 | 年龄/性别/学历/专业/年限/技能/证书/班制…（**61 + 2**） |

关键的一条是**不拍脑袋**：`REQ-A-AGE-RANGE` 是 25~40 岁 → 年龄必须留；但出生日期、身份证前 6 位（籍贯）
必须删。同理性别只有在 JD 有客观必要（涉密/更衣）时才用 —— `field_schema` 里原本就有这条 note。

## 确定性层：`scripts/talent/curate_cv.py`

```bash
python -m scripts.talent.curate_cv --raw work/talent/cv_text            # 默认输出 backend/data/talent/masked
python -m scripts.talent.curate_cv --raw … --dry-run                    # 只报数
python -m scripts.talent.curate_cv --raw … --limit 5                    # 先拿 5 份试
```

第一次全量跑（270 份，0.5 秒）：**删除 260 · 代名化 3,719 · 泛化 224 · 未知 0 · 含照片 0**。

它做三件事，顺序不能换：**先剥图 → 再掩文本 → 再报数**。图片必须在任何 OCR 之前消失，因为照片是最强的
再识别手段，而且打码后的文件仍可被逆向。

幂等是硬要求：掩过的值（`CAND-xxxx` / `34岁` / `15-20K` / 城市级地址 / `[已删除]`）再跑一次逐字节不变——
否则第二次跑会自己告自己，门禁也就失去意义。

## 门禁：`scripts/talent/check_pii.py`

```bash
python -m scripts.talent.check_pii                 # 默认扫 backend/data/talent/masked
```

| 断言 | 意思 |
|---|---|
| **G1 无 PII** | 实体正则（手机/座机/身份证/银行卡/邮箱/微信/URL/星号版/导出水印）+ `redact`/`pseudonymise` 标签字段，0 命中 |
| **G2 无图片** | 0 个图像文件、0 处 base64、docx 0 个 `word/media`、pdf 0 个 image 对象 |
| **G3 vault 隔离** | vault 不在扫描范围、被 `.gitignore` 覆盖、权限不是 777 |
| **G4 策略最新** | `pii_policy.yaml` 与生成器一致 |

当前状态：**PASS · 扫了 270 个文件 · 无 PII · 无图片 · vault 隔离 · 策略最新**。

G1 的判据必须**按 class 分流**，否则会自己告自己：`generalise` 字段的最优解就是"城市级地址 / K 区间"，
`keep` 字段本来就要留；只有 `redact` / `pseudonymise`（且未代号化、未删除）才算违规。

## Vault：可逆的钥匙必须在工作区之外

```
pii_vault/                # 仓库根，gitignored，chmod 700
  salt.bin                # 代号 = HMAC(salt, 原文)[:4]，无 salt 不可反推
  mapping.csv             # code ↔ sha256 ↔ 原文
  access.log              # 谁、何时、为什么解了哪一个 code
```

- 代号**不含人口属性**：`CAND-3f9a` 而不是 `F-45-黄`（落项时文件名 `黄___7年` 就是反例）。
- 解匿只有一条路：`Vault.resolve(code, why=…, actor=…)`，**每次都写 access.log**。
- 提示词与工具都拿不到 vault：`pii_scan` 会显式拒绝 `pii_vault/`。

## Curator agent（id 随安装而变，按名字找「Curator（数据清洗）」）

**它是什么**：看 `masked/`，把规则认不出的残余写成 `generated/proposals.yaml`。
**它不是什么**：不是清洗器。它不改语料、不碰 raw、不碰 vault、不能 apply 自己的建议。

| 能力 | 实现 |
|---|---|
| **真的清洗** | `pii_curate(dry_run=?, limit=?)` —— 就是 `curate_cv.py` 的同一份实现（`curate_batch()`），洗完**自带门禁结论** |
| 看还剩什么 | `pii_scan(path)` —— 只回规则名 + 值的 sha256 前 12 位 + 位置，**不回原文** |
| 读上下文 | `read_any_file`（平台自己的读文件工具） |
| 落盘 | `write_file("generated/proposals.yaml")`，流水线再拷进 `work/talent/curation/` |
| 没有 | shell、数据库、vault、`apply` |

### `pii_curate` 的路径边界（唯一的缝）

原始语料在沙箱之外 —— 任何 agent 都不该浏览 raw。所以 `pii_curate` 只认两种输入：

| 调用 | 行为 |
|---|---|
| `pii_curate()`（不传 path） | 清洗**平台配置的那个目录**：`LANGCONFIG_TALENT_RAW`，默认 `work/talent/cv_text` |
| `pii_curate(path="…")` | 仍走沙箱校验 —— agent 不能借这个参数把任意路径塞进来 |

输出固定 `backend/data/talent/masked`（agent 可读），vault 固定 `pii_vault/`（工作区之外）。
**每次正式清洗都会先清空输出目录**（`clean=True`）：不 clean 的话上一轮产物会留在里面，门禁把旧文件也数进去。

一轮实测（agent 自己跑的）：

```
DRY-RUN: 5 份 · raw=work/talent/cv_text → backend/data/talent/masked
  删除 3 · 代名化 58 · 泛化 5 · 未知 0 · 含照片 0
CURATED: 270 份 · raw=work/talent/cv_text → backend/data/talent/masked
  删除 260 · 代名化 3,719 · 泛化 224 · 未知 0 · 含照片 0
  门禁：PASS · 扫了 270 个文件 · 无 PII · 无图片 · vault 隔离 · 策略最新
```

实测一轮（13 次工具调用、33 秒）：`pii_scan` 报 PASS，但它读了 3 份上下文后找出了 **9 条规则层漏检**
（中文校名原文 ×4、项目名里的客户公司 ×2、手机号残片、首行导出水印、半截姓名），2 条不确定进 `unknowns`。
它自己也写清了一句应该被记住的话：

> `pii_scan` 返回 PASS 只代表"没有命中规则"，**不代表你可以宣布这份干净**。

## 这套东西踩过的四个坑（都是实测，两个是 agent 自己报出来的）

1. **`read_file` 被平台剔掉了。** 第一版 seed 给它 `read_file`，但平台有"磁盘后端激活时丢掉 native fs 工具"
   的规则 → agent 手上没有读文件工具，却仍然报告"扫了 270 份 PASS"。守卫测试
   `test_curator_agent_seed_avoids_the_tools_the_platform_drops` 把它钉住：工具集只许用平台自己实现的
   `read_any_file` / `list_files`。
2. **`pii_scan` 曾经会在目录读不到时返回 PASS。** 静默假阴性比漏检更糟 —— 现在路径不存在、目录空、
   全是二进制都会明确报 `ERROR: … 这不算通过`。
3. **`curation_report.json` 曾把原始文件名与绝对路径抄进自己。** 报告里 `per_file[].source` 就是
   `【专案工程师…】徐__ 7年.txt` —— 掩了语料、漏了审计记录等于没掩。这次是 **Curator agent 自己把门禁 FAIL
   报回来的**（"失败项全部落在 curation_report.json 一个文件里"），修法是：报告只留 `source_sha` + 相对路径。
4. **`pii_curate` 的仓库根曾从 `__file__` 推。** 这个函数也会以"工具行代码副本"的身份运行，那时 `__file__`
   指向别处 —— 实测它把 agent 自己的工作区当成了语料目录，curate 出 471 个文件、还把 `skills/` 带了进去。
   现在锚点改成 `importlib.import_module("db.database").__file__`，汇总行也把 `raw=…` 打出来，漂移一眼可见。

## 已知缺口（诚实列出）

1. **准标识会残留**：年龄 + 性别 + 学校 + 雇主 + 岗位的组合仍可能重识别。策略只能逐字段写明"保留到什么粒度"。
2. **`vault` 的钥匙归属未定**：现在是"本机 owner 持有，客户按 access.log 申请"。需要客户拍板。
3. **照片只留 `has_photo` 事实**，不留图；如果某个岗位真的必须看照片，那是另一条流程（且要单独授权）。
4. **`work/talent/cv_mock`（77 份 YAML）与 `uploads/` 还没回溯清洗** —— 本轮只清了 `cv_text` 的 270 份。
5. **`proposals.yaml` 的应用是人工动作**：`apply` 到语料需要下一轮确定性层补规则（或人工改），
   没有"agent 直接改语料"这条路径，也不应该有。
6. **OCR 残片**（`性 Hl: 男`、`ot: 河南信阳`）会让标签匹配失效：这类会进 `unknowns`，靠 Curator 读上下文兜。

## 操作顺序（一次完整的清洗）

```bash
cd backend
python -m scripts.talent.build_pii_policy                 # ① 策略（改了 field_schema/要求库才需要）
python -m scripts.talent.curate_cv --raw ../work/talent/cv_text   # ② 确定性层
python -m scripts.talent.check_pii --vault ../pii_vault           # ③ 门禁（必须 PASS 才往下）
# ④ Curator 复核（agent 会话）：pii_scan → read_any_file → generated/proposals.yaml
cp outputs/users/1/*/agents/agent_*/generated/proposals.yaml ../work/talent/curation/   # ⑤ 提案入库（供人审）
pytest tests/test_pii_mask.py -q                          # ⑥ 埋雷回归
```
