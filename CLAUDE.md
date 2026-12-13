# LangConfig

Visual platform for building LangChain agents and LangGraph workflows.

> Note: `AGENTS.md` is the canonical agent instruction file for this repo.
> This file mirrors it (kept in sync; update both when facts change).

## Stack

- **Frontend:** React 19 + TypeScript + Tailwind CSS 4 + ReactFlow (`src/`)
- **Backend:** Python 3.13 + FastAPI + LangChain v1.0 + LangGraph + deepagents 0.7.1 (`backend/`)
- **Database:** PostgreSQL 16 + pgvector + Alembic

## Commands

```bash
# Start development
bash start.sh                      # One-shot launcher: backend :8765 + frontend :1421
cd backend && uv run python main.py  # API server only :8765
npm run dev                        # Frontend only :1421

# Database
docker-compose up -d postgres      # Start PostgreSQL (or native on :5432)
cd backend && uv run alembic upgrade head # Run migrations

# Testing
cd backend && uv run pytest        # Backend tests
npm run build                      # Frontend build check
```

## Key Paths

| Path | Purpose |
|------|---------|
| `backend/core/workflows/executor/` | Workflow execution engine (mixin package: `execution.py`, `builder.py`, `nodes.py`) |
| `backend/core/agents/factory/` | Normal-agent creation (`AgentFactory.create_agent`) |
| `backend/services/deepagent_factory/` | DeepAgent creation (`DeepAgentFactory.create_deep_agent`) |
| `backend/api/` | REST API routes (47 routers registered in `main.py`, 349 `/api/*` paths) |
| `backend/models/` | SQLAlchemy ORM models |
| `backend/services/` | Business logic services |
| `src/features/workflows/` | Workflow canvas UI |
| `src/features/agents/` | Agent builder UI |
| `src/hooks/` | React hooks (useWorkflowStream, etc.) |

## API

- Base URL: `http://localhost:8765`
- Swagger docs: `http://localhost:8765/docs`
- Key endpoints:
  - `POST /api/orchestration/execute` - Run workflow (SSE)
  - `POST /api/chat/message/stream` - Chat with an agent (SSE)
  - `POST /api/rag/upload` - Upload a document to a RAG collection
  - `GET /signin` - Sign-in page (session cookie); `POST /api/auth/login` / `logout`
  - `GET /api/users/me` - Who is calling (session cookie or Basic via the LAN gate; loopback = owner)
  - `GET /api/users` - Account list and management (admin only)

## Shell Commands (Important!)

Development happens on **macOS** or **WSL2 + Ubuntu** with **bash syntax** (Git Bash/WSL on Windows, plain bash on macOS).

```bash
# CORRECT (bash syntax)
test -f .env && echo "exists" || echo "missing"
ls -la .env 2>/dev/null
grep "PATTERN" file.txt
cat file.txt | head -20
```

**Python commands:** Always use the project venv for consistency:

```bash
cd backend && .venv/bin/python -m pip install package
cd backend && .venv/bin/python -c "import module"
```

Or with uv: `cd backend && uv run python -c "import module"`

**Environment files:** There is ONE `.env` file:
- `/.env` - Project root. Used by frontend, docker, AND backend (FastAPI loads it via `backend/config.py` → `load_dotenv(../../.env)` + pydantic-settings `env_file`).

All API keys and infrastructure config live in the root `.env`. The previous `backend/.env` has been removed — any secrets that used to live there must be moved to the root file.

## DSH trains, Carrier runs

This repository is both a product (Carrier / LangConfig) and the thing an outside
harness authorises. The division is deliberate and was learned the hard way:

- **DSH (the harness) is where agents, skills, tools and prompts are built and
  validated.** It has the repository, a shell, the database, the browser and the test
  suite — i.e. every piece of evidence needed to decide whether a change is real.
- **Carrier is where those artefacts run.** An in-app agent sees only its own tool
  results: when a tool is not bound, a path is refused or a skill is stale, all it can
  report is "this failed". It cannot read `services/deepagent_factory/assembly.py`,
  restart the process, or reseed a tool row.

So the loop is: **an in-app agent reports what is missing → DSH fixes the platform →
refresh → verify with a real turn.** An agent that starts working around a platform
gap is a signal that the gap belongs to DSH, not that the agent needs more prompting.

What "train" means here, concretely:

| Artefact | Where it lives | How a change becomes visible |
|---|---|---|
| agent (prompt, tools, skills, guardrails) | `deep_agent_templates` | rewrite the row, then prove it with a real streaming turn |
| prompt body | same row, plus `backend/scripts/set_agent_prompt.py` | the machine tail is rebuilt from the row, never hand-edited |
| skill | `backend/skills/builtin/<id>/SKILL.md` | `POST /api/skills/reload-all` — a running registry does not notice a new file |
| native tool | `backend/tools/native_impl.py` + `SEEDABLE_TOOL_META` | `scripts/seeds/in/seed_builtin_tools.py --refresh`, then restart |
| behaviour that must not regress | `backend/tests/` | a guard test, because a prompt is not a gate |

Worked example (2026-11-11, the table-building agent): it reported 「我没有列目录的工具」 —
true, `glob` was in its config but the platform drops native fs tools when a disk backend is
active, and the SDK's set had no listing either. The fix was a `list_files` tool named so
that rule cannot remove it, a sandbox resolver for relative paths, and a reseed — none of
which the agent could do from inside a conversation. The handoff, not the prompting, was the
work.

## Detailed Docs

See `docs/` for architecture and design documentation:

| File | Contents |
|------|----------|
| `docs/system-architecture/system-architecture.md` | System design, five-layer model, agent landscape, storage strategy |
| `docs/installation/installation.md` | Install and update: local dev, team zip, and the seed out → push → pull → seed loop |
| `docs/usage.md` | User guide: the shell, the 14 activities, first-agent / first-workflow walkthroughs |
| `docs/system-architecture/` | How the system is built: storage map, data taxonomy, skill authoring, settings/tools design, audits, studies |
| `docs/tutorial/` | Training material: the 12-case run book and its HTML build, the deep-research report template, and **`dsh-carrier-fde-guide.md`**（FDE 培训总纲：DSH × Carrier 的分工、四步实操、证据链、60 秒视频脚本；同目录出 `.html` 与 A4 `.pdf`，由 `scripts/build_training_html.py --pdf` 生成） |
| `docs/installation/` | Install/update, Google OAuth, LAN access |
| `docs/assets/` | Diagrams for the run book (`.dot` sources + rendered `.svg/.png/.pdf`) |
| `docs/system-architecture/ecosystem-skills-plan-2026-11-09.md` | The upstream skill port: what was read, the ecosystem layer rules, and what the generated skills changed |
| `docs/system-architecture/skills-and-tools-review-2026-11-09.md` | Skills and tools review: the honest-skill test, and what to adopt / install next |
| `docs/system-architecture/sunhing-dashboards.md` | Sun Hing dashboard generation (deterministic generator, producer map, 28-KPI coverage, UI wiring) |
| `docs/system-architecture/data-agent.md` | **Ontology Studio（Operational Ontology）总文档（唯一权威，合并版；产品名 2026-11-26 由「数据 Agent」改为 Ontology Studio，同义第二名 Operational Ontology，类别词仍叫 data agent）**：概览十页 + 用户操作 + 过程与票制 + 架构与流水线 + Agent 与专家 + 声明 DSL/平台事实 + 数据边界 + 详解与附录；旧文档已删除、内容全并入本文（git 历史可追）；同一份 md 出三个视图：`data-agent.docx`（`scripts/build_data_agent_docs.py`）、`data-agent.html` + `data-agent.pdf`（`scripts/build_data_agent_html.py`） |
| `docs/system-architecture/dsh-carrier-boundary.md` | **边界与判据：能力在 DSH，状态在 Carrier**——新东西该放哪边、可见与可控的差、两处该反过来把状态留在 DSH 的情形、三条验收测试；以及维持这条边界的那几道门禁在哪 |
| `docs/system-architecture/db-tools-review.md` | 数据库工具盘点与整理：DDL/DML/查询/元数据/校验/LangGraph 编译图查询，重复入口与保留理由 |
| `docs/cases/CREAM-PILOT-CASE.md` | **案例一 cream（含一页简报）**：烘焙稀奶油扩品试点 —— 原件十章逐条映射（判定四档 / U7 阈值 / U15 品类权重 / 三层归集 / 6 个月转化 / R1–R10）、数据形状（22 表 + 25 视图 / 20 家试点 vs 全库 80 家）、43 面板 8 节的章节映射、文档体裁为什么进报告、复现命令 |
| `docs/cases/ESG-CASE.md` | **案例二 ESG（含两份一页简报：合规官版 / Sponsor 版）**：同一企业两页 —— 合规评分（问卷 20 主张 → 106 指标 / 34 面板 / 11 节，KPI 区 ②标准指标 ③差距 ④行动计划）与项目经营（流程图 13 节点 → 65 指标 / 23 面板 / 7 节）；按名拒绝 6 条、缺数据 7 条（含该从哪个系统取） |
| `docs/talent/` | 招聘流水线（talent）：`PROCESS.md` 是五步流程的唯一权威，`decisions/` 是决定与理由，`reviews/` 是一次性复盘，`archive/` 是已被取代的过程稿（只读） |
| `docs/installation/lan-access.md` | Letting other people use this instance over the network: the LAN gate, the /signin page and its sessions, what stays shared, and why per-user data is a rebuild |
| `docs/talent/CURATION.md` | **PII 清洗（Curator）**：策略怎么派生（`pii_policy.yaml` ← field_schema × requirement_library）、确定性层（`curate_cv.py`：剥图/代名化/泛化）、门禁（`check_pii.py` 四条断言）、Curator agent 的边界（只出 proposals，不碰 raw 与 vault）、实测漏检与已知缺口 |
| `docs/system-architecture/REFACTORING.md` | Backend refactor status (god-module splits, verification methodology, security-fix pass) |
| `docs/system-architecture/OKF_MINIMAL_PROFILE.md` | OKF knowledge-bundle profile (local-only, not committed) |
| `docs/system-architecture/PAGEINDEX_OKF_DESIGN.md` | PageIndex + OKF knowledge design note (local-only, not committed) |
| `backend/README.md` | Backend-specific setup |
