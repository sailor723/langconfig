# ECS 升级记录（8.216.107.126）

2026-12-10 一次真实的升级：把本机（笔记本）的 `98b99e16` + dsn 模板化（`0bb66892`）装到 ECS 上，
把三个本体库搬过去，并让它跑起来。**留这份记录是为了下一次不用重新摸一遍。**

## 升级前它是什么样

| 项 | 值 |
|---|---|
| 机器 | Ubuntu 24.04.5，8 核，原生 PostgreSQL 16.16（**5432**），Node v22.23.4，Python 3.12 系统 + `.venv` 3.13.18 |
| 代码 | `/root/langconfig`，分支 **`talent/wt-v3`**，HEAD `810c547e`，**本地领先 origin/main 11 个提交、落后 36 个** |
| 服务 | `langconfig.service`（uvicorn :8765，root，EnvironmentFile=.env）+ `caddy`（:80/:443 反代 8765） |
| 库 | `langconfig` 在 alembic `041_tool_retirement`（= 本地 head），另有 chinook/tpch/… 一串本体库 |
| 缺 | **`esg_labor` 与 `cream_pilot` 两个库根本没有** |

## 做了什么（按顺序，每步都可重跑）

1. **备份**（`/root/backups/pre-upgrade-*`）：`git bundle --all`（含那 11 个只在服务器上的 talent 提交）、
   `pg_dump langconfig`、`.env` 副本、`work/talent` 打包。
   **bundle 已拉到本机** `work/deploy/backup/repo-all-branches.bundle`——服务器推不了 GitHub（https 无凭据），
   所以离机备份只能这么来。
2. **代码**：`git stash push -u -- work/talent`（两处未提交的 talent 产物）→ `git merge --no-ff origin/main`
   → **零冲突**（两边只在一个文件上重叠：`scripts/talent/pick_final.py`）→ `git stash pop` 还原那两处改动。
   合并后 HEAD `74579391`，历史里同时有 talent 与 origin/main 两条线。
3. **前端依赖 + 构建**：`npm install`（新增 d3 系列 5 个包）→ `npm run build` → `dist/index.html` 更新。
4. **数据库**：`alembic upgrade head`（本就 041，无变化）；`createdb` 两个库 + `pg_restore`：
   `esg_labor` 56 张表/视图、`cream_pilot` 47 张。
   *坑*：dump 放在 `/root/backups/`，`sudo -u postgres` 读不了（目录权限）→ 复制到 `/tmp/restore` 并 `chmod 644`。
5. **`.env`**：补 `ONTOLOGY_DB_PASSWORD`（从 `POSTGRES_PASSWORD` 取值；`HOST/PORT/USER` 本来就有）。
   系统 systemd 的 `EnvironmentFile` **不做变量展开**，所以必须写字面值。
6. **`seed_all.py`**：tools 95 / deep agents 83 / skills 130。
7. **重启**：`systemctl restart langconfig`，`/docs` 200。
8. **Caddy**：Caddyfile 里只有三个**旧 spot IP** 的 sslip 主机名，没有当前 IP → 加
   `8-216-107-126.sslip.io`，`caddy validate` + `reload`。现在 HTTPS 有真证书。

## 验收（实测）

- `https://8-216-107-126.sslip.io/signin` → **200**；`/` → 401（要登录，正常）
- 三个看板在 ECS 上**真编译真取数**：`esg_labor_v1` 22 图 / 20 KPI、`esg_os_v1` 23 图、
  `cream_pilot` 43 图 / 16 KPI，**没有任何面板编译失败**
- 两个 ESG builder：`399 · esg_os_v1`、`400 · esg_labor_v1`，各 13 个工具、prompt 就位

## 踩到的两个坑（下一版该修）

1. **`deep_agents_merge.sql` 用写死的 id**：`SELECT 397, …` 带了
   `AND NOT EXISTS (… WHERE id = 397)` 的护栏——ECS 上 **id 397 已经被 `Talent · 0 接料` 占了**，
   于是这条 INSERT **静默变成 `INSERT 0 0`**，agent 就是不出现，而 `seed_all.py` 照样报成功。
   **今天的绕过**：把那条语句的 id 换成 `(SELECT max(id)+1 …)` 再执行 → 得到 id 400。
   **该修的是导出端**：按 name 插入、id 交给序列，或者护栏命中时自动换一个空闲 id 并打日志。
2. **profile 的 dsn 写死 `127.0.0.1:5433` + 本机口令**：ECS 上是 5432 且口令不同，报错长得像「数据不在」。
   已提交 `0bb66892`：三个 profile 改成 `${ONTOLOGY_DB_*:-本机默认}` 模板，本机行为不变，ECS 由 `.env` 覆盖。

## 还没做的

- ECS 上那份 `talent/wt-v3` 合并提交（`74579391`）**只在服务器上**；推 GitHub 需要凭据。
  离机保险是 `work/deploy/backup/post-upgrade-*.bundle`（64 MB，含全部分支）。
- `git status` 仍有两条未提交的 talent 产物改动（升级前就是脏的，stash pop 还原回来）与两个 `.env.bak`。
- 没有做「本机 → ECS」的单向同步脚本；这次是一步步手工做的，步骤即上面 1–8。
