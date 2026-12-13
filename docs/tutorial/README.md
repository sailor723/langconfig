# 培训材料

给学员读的东西都在这个目录，按顺序：

| # | 文件 | 讲什么 | 什么时候看 |
|---|---|---|---|
| 1 | **`agent-training-runbook.md`** | 主线教材：12 个案例，从 `create_agent` 到深度研究/内容创作/CSV·Excel 分析，每个案例都有实测证据 | 上课、复建、验收 |
| 2 | `deep-research-agents.md` | 深度研究的**报告模板**：骨架、写作规则、引用规范、agent 契约 | 写案例 10 时对照 |
| 3 | **`dsh-carrier-fde-guide.md`** | FDE 培训总纲：DSH 与 Carrier 的分工、平台资产清单、四步实操（每步带「什么算通过」）、证据链、60 秒视频脚本 | 新同学入门第一课、对客介绍 |
| 4 | **`fde-class-curriculum.md`** | FDE **认证课 · 三天（1 线上 + 2 线下）**：装 DSH 与 Carrier → 基础 Agent 教程 → 追问与机会卡 → 用 DSH 建 Deep Agent → 跑起来验掉；含时间表、机会卡模板、五维打分、准入与毕业标准 | 带班上课、自己复建 |
| 5 | **`fde-class-day1-script.md`** | Day 1 **讲师逐字稿**：能直接念的台词、每段的「学员会卡在哪」与标准处置、一句话检查、应急预案 | 第一次上课的人 |
| 6 | **`fde-class-day3-script.md`** | Day 3 **讲师逐字稿**：建 → 验 → 交；含五个技能病历（视情况而定 / 手打数字 / 说绑了没绑 / 改了没生效 / 尾巴被手改）、复算挑战与应急预案 | 第一次上 Day 3 的人 |
| 7 | `training-day.md` | **给组织者**：当天的环境、账号、开场与收尾，含一条可直接发群里的消息 | 办培训班之前 |

生成物：`agent-training-runbook.html`（由 `scripts/build_training_html.py` 从 md 构建，图内联，**别手改**）。

```bash
backend/.venv/bin/python scripts/build_training_html.py   # → docs/tutorial/agent-training-runbook.html

# 任何同目录的 md 都走同一套样式与 PDF 通道
backend/.venv/bin/python scripts/build_training_html.py \
    --src=docs/tutorial/dsh-carrier-fde-guide.md \
    --out=docs/tutorial/dsh-carrier-fde-guide.html --pdf --pdf-scale=0.75
```

其它文档的归属：

| 目录 | 放什么 |
|---|---|
| `docs/system-architecture/` | 系统怎么搭的：架构、存储、数据分类、审计、多租户、Deep Agent 研究等 |
| `docs/installation/` | 安装、更新、Google OAuth、局域网访问 |
| `docs/assets/` | 教材用的图（`.dot` 源文件 + 渲染出的 `.svg/.png/.pdf`） |
| `docs/usage.md` | 平台使用手册（面向普通用户） |
