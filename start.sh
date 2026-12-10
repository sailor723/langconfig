#!/bin/bash
# Start LangConfig — kills previous processes, then starts PostgreSQL + BE + FE
#
# Usage:  ./start.sh            # everything: PostgreSQL + backend (:8765) + frontend (:1421)
#         ./start.sh --be       # backend only (PostgreSQL started first)
#         ./start.sh --fe       # frontend only
#
# One command starts both halves — that is the default (no argument).
#
# Options (env vars):
#   UVICORN_WORKERS=1   uvicorn worker processes (default 1 — see the note in
#                       start_backend: the Graph activity's threads/checkpointers
#                       are in-process, so >1 breaks HITL resume)
#   LANGCONFIG_LAN_ACCESS=on   let a second person on the network use this
#                       instance (Basic auth; docs/reference/lan-access.md).
#                       Read from .env, not the shell.

set -e

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BE_DIR="$ROOT_DIR/backend"
FE_DIR="$ROOT_DIR"

SELF_PID=$$
# PID files persist across runs (NOT deleted on exit) so a re-run can stop the
# previous uvicorn/vite instance, and so you can stop manually:
#   kill $(cat /tmp/langconfig-be.pid) $(cat /tmp/langconfig-fe.pid)
BE_PIDFILE="/tmp/langconfig-be.pid"
FE_PIDFILE="/tmp/langconfig-fe.pid"

# ── ancestor guard ───────────────────────────────────────────────────────────
# A restart can be requested from *inside* the app: an agent whose tool is a
# real shell runs `./start.sh` during a chat turn, and the listener on :8765 —
# the backend hosting that very turn — became the first thing this script
# killed. Measured twice: the turn vanished mid-tool (the UI spun, then said
# "Load failed"), and because LangGraph re-runs an unfinished tool call when the
# thread resumes, the next message killed the freshly started backend again.
#
# SELF_PID already protected the script from killing itself. This extends that
# to the script's ancestors: a process that sits *above* us in the tree (the
# backend, the shell that called us) is hosting this command and must not be
# terminated by it.
# Parent of a PID, whatever this machine offers. `ps` is the obvious tool but it
# is not always usable (a stripped container, or a sandbox that denies it), and a
# guard that silently degrades to nothing is the failure this whole block exists
# to prevent — so fall back to /proc (Linux) and then to `lsof` (already required
# for the port lookups, and able to report a parent PID with -F R).
parent_of_pid() {
    local p="$1" ppid=""
    ppid=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
    if [ -n "$ppid" ]; then
        printf '%s\n' "$ppid"; return 0
    fi
    if [ -r "/proc/$p/stat" ]; then
        # Field 4 is the parent PID; the command name (field 2) may contain
        # spaces and parentheses, so cut everything through the last ")" first.
        ppid=$(awk '{ sub(/.*\) /, ""); print $2 }' "/proc/$p/stat" 2>/dev/null)
        if [ -n "$ppid" ]; then
            printf '%s\n' "$ppid"; return 0
        fi
    fi
    if command -v lsof >/dev/null 2>&1; then
        ppid=$(lsof -p "$p" -F pR 2>/dev/null | sed -n 's/^R//p' | head -1)
        if [ -n "$ppid" ]; then
            printf '%s\n' "$ppid"; return 0
        fi
    fi
    return 1
}

ancestor_pids() {
    local p="$1" guard=0 ppid
    while [ "${p:-0}" -gt 1 ] 2>/dev/null && [ "$guard" -lt 64 ]; do
        ppid=$(parent_of_pid "$p") || break
        [ -z "$ppid" ] && break
        printf '%s\n' "$ppid"
        p="$ppid"
        guard=$((guard + 1))
    done
}

PROTECTED_PIDS=" $(ancestor_pids "$SELF_PID" | tr '\n' ' ')$SELF_PID "

# Nothing could name a single parent: the guard can still protect this script,
# but not the process that called it. Recorded so kill_old can say so, instead
# of the reader assuming ancestry was checked.
if ! parent_of_pid "$SELF_PID" >/dev/null 2>&1; then
    PS_BLOCKED=1
fi

is_protected_pid() {
    case "$PROTECTED_PIDS" in
        *" $1 "*) return 0 ;;
    esac
    return 1
}

# ── port helpers ─────────────────────────────────────────────────────────────
# Which tool can name the process LISTENING on a port?
#
# `lsof` is the clearest, and it is what this script assumed — but it is NOT installed on a default
# WSL2 Ubuntu, and its absence was invisible: the lookup discarded stderr and `|| true` swallowed
# the failure, so no PID was ever found, nothing was killed, and the whole symptom was
# "⚠️ Port 1421 is still busy after 5s" followed by Vite refusing to start (strictPort: true, so it
# will not fall back to another port). One check here turns that into a message naming the fix.
#
# `ss` comes from iproute2, which is present on Ubuntu by default, so the fallback chain covers a
# stock WSL install without any extra package.
PORT_TOOL=""
for port_tool in lsof fuser; do
    if command -v "$port_tool" >/dev/null 2>&1; then PORT_TOOL="$port_tool"; break; fi
done
if [ -z "$PORT_TOOL" ] && command -v ss >/dev/null 2>&1; then PORT_TOOL="ss"; fi

# PIDs listening on a port, one per line; empty when the port is free.
#
# Empty and "no tool to ask" are different answers, so callers check PORT_TOOL when that matters.
# `ss -ltnp` only names processes it is allowed to see, so a listener owned by another user may
# come back empty — the manual hint in kill_old covers that case.
listeners_on_port() {
    local port="$1"
    case "$PORT_TOOL" in
        lsof)  lsof -ti:"$port" -sTCP:LISTEN 2>/dev/null || true ;;
        fuser) fuser -n tcp "$port" 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+$' || true ;;
        ss)    ss -ltnp 2>/dev/null | grep -E "[.:]$port\b" \
                   | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true ;;
        *)     true ;;
    esac
}

# Warn once, not once per call, since kill_old runs for both the backend and the frontend.
PORT_TOOL_WARNED=""
warn_no_port_tool() {
    [ -n "$PORT_TOOL" ] && return 0
    [ -n "$PORT_TOOL_WARNED" ] && return 0
    PORT_TOOL_WARNED=1
    echo "  ⚠️  no lsof/fuser/ss available — cannot tell whether a port is free, or stop what holds it."
    echo "      Install one (Ubuntu/WSL):  sudo apt install -y lsof"
    echo "      Otherwise a previous server keeps the port and the new one exits with"
    echo "      \"Port 1421 is already in use\"."
    return 0
}
# ── end port helpers ─────────────────────────────────────────────────────────

# ── LAN access helpers ───────────────────────────────────────────────────────
# LAN mode (docs/reference/lan-access.md) is configured in .env rather than on
# the command line, so the backend and this script read one source of truth.

env_value() {
    local key="$1"
    [ -f "$ROOT_DIR/.env" ] || return 0
    grep -E "^[[:space:]]*${key}=" "$ROOT_DIR/.env" 2>/dev/null \
        | tail -n 1 \
        | cut -d= -f2- \
        | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' \
              -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

lan_access_enabled() {
    case "$(env_value LANGCONFIG_LAN_ACCESS | tr '[:upper:]' '[:lower:]')" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

# Best-effort LAN address of this machine, for the URL to hand to the second user.
lan_ip() {
    local ip=""
    if command -v ipconfig >/dev/null 2>&1; then
        # macOS: the primary interface is en0; en1 covers a docked/USB adapter.
        ip="$(ipconfig getifaddr en0 2>/dev/null || true)"
        [ -n "$ip" ] || ip="$(ipconfig getifaddr en1 2>/dev/null || true)"
    fi
    if [ -z "$ip" ] && command -v hostname >/dev/null 2>&1; then
        # Linux/WSL2 (-I is unsupported on macOS, hence the ordering above).
        ip="$(hostname -I 2>/dev/null | awk '{print $1}')" || true
    fi
    printf '%s' "${ip:-<this-machine-ip>}"
}
# ── end LAN access helpers ───────────────────────────────────────────────────


kill_old() {
    local name="$1" port="$2" pidfile="$3"

    # 1) Stop via PID file first. SIGTERM lets the uvicorn reloader shut down
    #    its worker cleanly (SIGKILL is only the last resort).
    #    A PID that is one of our ancestors is the process running this very
    #    command (see the ancestor guard above): leave it alone and say so,
    #    rather than killing the run that asked for the restart.
    if [ -f "$pidfile" ]; then
        old_pid=$(cat "$pidfile")
        if is_protected_pid "$old_pid"; then
            echo "  ⏭️  Not stopping $name (PID $old_pid): it is running this command."
        elif kill -0 "$old_pid" 2>/dev/null; then
            echo "  Stopping previous $name (PID $old_pid)..."
            kill "$old_pid" 2>/dev/null || true
            for _ in 1 2 3 4 5; do
                kill -0 "$old_pid" 2>/dev/null || break
                sleep 1
            done
            kill -9 "$old_pid" 2>/dev/null || true
        fi
    fi

    # 2) Kill anything still LISTENING on the port. Restrict to LISTEN state —
    #    `lsof -i:PORT` alone also matches outbound sockets, e.g. the Vite dev
    #    server's ws-proxy connections to the backend on 8765, which would
    #    wrongly take down the frontend too.
    warn_no_port_tool
    local pids
    pids=$(listeners_on_port "$port")
    if [ -n "$pids" ]; then
        for p in $pids; do
            if is_protected_pid "$p"; then
                echo "  ⏭️  Not stopping the listener on port $port (PID $p): it is running this command."
            else
                echo "  Stopping process on port $port (PID $p)..."
                kill -9 "$p" 2>/dev/null || true
                if [ -n "${PS_BLOCKED:-}" ]; then
                    echo "      (ps is unavailable, so start.sh could not check whether PID $p is an"
                    echo "       ancestor of this script — it only knows it is not itself.)"
                fi
            fi
        done
    fi

    # 3) Wait until the port is actually free so the new server can bind.
    if [ -z "$PORT_TOOL" ]; then
        echo "      If it still fails, stop the old server by hand:  kill \$(cat $pidfile)"
        return 0
    fi
    for _ in 1 2 3 4 5; do
        if [ -z "$(listeners_on_port "$port")" ]; then
            return 0
        fi
        sleep 1
    done
    echo "  ⚠️  Port $port is still busy after 5s"
    local holder
    holder=$(listeners_on_port "$port" | head -1)
    if [ -n "$holder" ] && is_protected_pid "$holder"; then
        echo "      The holder (PID $holder) is running this command — this start.sh was"
        echo "      invoked from inside the app. Do not restart the stack from a chat"
        echo "      turn: it would kill the turn that asked for it. Run start.sh from a"
        echo "      terminal instead, then continue the conversation."
    fi
    return 1
}

start_postgres() {
    echo "── PostgreSQL ────────────────────────────"
    # The DB mode is driven by POSTGRES_PORT in the root .env:
    #   5432 = native Homebrew postgresql@16,  5433 = Docker (pgvector/pgvector:pg16)
    PG_PORT="$(grep -E '^POSTGRES_PORT=' "$ROOT_DIR/.env" 2>/dev/null | head -1 | cut -d= -f2)"
    PG_PORT="${PG_PORT:-5432}"

    if [ "$PG_PORT" = "5433" ]; then
        # Docker mode: keep the langconfig-postgres container running
        if docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep -q "langconfig-postgres.*5433"; then
            echo "  ✅ Docker PostgreSQL already running on :5433"
            return 0
        fi
        echo "  Starting Docker PostgreSQL (pgvector/pgvector:pg16)..."
        (cd "$ROOT_DIR" && docker compose up -d postgres)
        for _ in 1 2 3 4 5; do
            if [ "$(docker inspect langconfig-postgres --format '{{.State.Health.Status}}' 2>/dev/null)" = "healthy" ]; then
                echo "  ✅ Docker PostgreSQL healthy on :5433"
                return 0
            fi
            sleep 2
        done
        echo "  ⚠️  Docker PostgreSQL not healthy — the backend may fail to connect"
        return 0
    fi

    # Native mode (default): PostgreSQL 16 on :5432.
    # Resolve pg_isready across platforms: Linux/WSL2 packages put it in PATH,
    # Homebrew keeps it inside the keg.
    PG_READY="$(command -v pg_isready 2>/dev/null || true)"
    if [ -z "$PG_READY" ]; then
        for candidate in /usr/lib/postgresql/16/bin/pg_isready \
                         /opt/homebrew/opt/postgresql@16/bin/pg_isready \
                         /usr/local/opt/postgresql@16/bin/pg_isready; do
            if [ -x "$candidate" ]; then
                PG_READY="$candidate"
                break
            fi
        done
    fi
    if [ -n "$PG_READY" ] && "$PG_READY" -h 127.0.0.1 -p 5432 >/dev/null 2>&1; then
        echo "  ✅ PostgreSQL already running on :5432"
        return 0
    fi

    # Start it the way this OS does. Each attempt is `|| true` so a missing
    # service manager (or a sudo password prompt) can never abort the script
    # via `set -e` — the readiness loop below reports the real outcome.
    case "$(uname -s)" in
        Linux)
            # WSL2 / Ubuntu: a system service, not Homebrew.
            echo "  Starting PostgreSQL via service (postgresql)..."
            sudo service postgresql start >/dev/null 2>&1 \
                || sudo systemctl start postgresql >/dev/null 2>&1 \
                || true
            ;;
        *)
            echo "  Starting PostgreSQL via brew services (postgresql@16)..."
            brew services start postgresql@16 >/dev/null 2>&1 || true
            ;;
    esac

    for _ in 1 2 3 4 5; do
        if [ -n "$PG_READY" ] && "$PG_READY" -h 127.0.0.1 -p 5432 >/dev/null 2>&1; then
            echo "  ✅ PostgreSQL ready on :5432"
            return 0
        fi
        sleep 2
    done
    echo "  ⚠️  PostgreSQL not ready on :5432 — start it manually, then re-run:"
    case "$(uname -s)" in
        Linux) echo "        sudo service postgresql start   (or: sudo systemctl start postgresql)" ;;
        *)     echo "        brew services start postgresql@16" ;;
    esac
}

start_backend() {
    echo "── Backend ──────────────────────────────"
    kill_old "backend" 8765 "$BE_PIDFILE"
    # The root .env is the single source of truth for API keys. Unset provider
    # key vars that may be exported in the shell so a stale value can't
    # silently override .env (pydantic-settings prefers os.environ).
    unset GOOGLE_API_KEY GEMINI_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY \
          DEEPSEEK_API_KEY MINIMAX_API_KEY AGNES_API_KEY TAVILY_API_KEY \
          SERPER_API_KEY 2>/dev/null || true
    echo "  Starting backend..."
    cd "$BE_DIR"
    # ── pre-flight: LangGraph node signatures ────────────────────────────────
    # LangGraph builds a node's input from the annotation on its first parameter.
    # A node declared `state: MessagesState` receives ONLY `messages`; any other
    # field the function reads (semantics, sql_database, a plan, a connection
    # override) is silently absent — no exception, no log line. That is how a
    # semantics node once wrote its business rules and `generate_query` never saw
    # them, and every test looked like "the model ignores the rules".
    #
    # `check_states.py` is ast-only (no imports, no DB, no model), so it costs
    # milliseconds and catches the mistake before it becomes a measurement.
    # SKIP_STATE_CHECK=1 starts anyway (a broken signature is a bug, not a crash).
    if ! .venv/bin/python langgraph/check_states.py; then
        echo ""
        echo "  ❌ check_states: a LangGraph node reads a field its State cannot carry."
        echo "     That node will silently receive an empty state at runtime."
        echo "     Fix the annotation, or start with SKIP_STATE_CHECK=1 to ignore it."
        if [ "${SKIP_STATE_CHECK:-0}" != "1" ]; then
            cd "$ROOT_DIR"
            return 1
        fi
    fi
    # Worker count. DEFAULT IS 1 — deliberately.
    #
    # The Graph activity (code-defined LangGraph assistants) keeps its threads,
    # runs and checkpointers in PROCESS MEMORY. With more than one uvicorn
    # worker those registries are per-process, so a request for a thread can
    # land on a worker that has never seen it ("unknown thread"), and a
    # human-in-the-loop pause and its resume can end up in different processes.
    # Measured with 2 workers: 4 of 6 requests for the same thread failed.
    #
    # 1 worker is enough for concurrency here because the SSE endpoints are
    # async (they await the graph stream rather than blocking the event loop).
    # Raise it only if you accept degraded Graph-activity behaviour:
    #     UVICORN_WORKERS=2 ./start.sh
    #
    # Reload is disabled: uvicorn's --reload and --workers are mutually
    # exclusive, and the reloader has wedged the worker before. Restart via
    # start.sh to pick up code changes (project rule).
    WORKERS="${UVICORN_WORKERS:-1}"
    # `python -m uvicorn`, not `.venv/bin/uvicorn`. A console script carries its
    # interpreter as an absolute path on line 1, so a venv that was copied from
    # another machine, or whose uv-managed Python has since been replaced, fails
    # with "cannot execute: required file not found" — while `.venv/bin/python`
    # itself still works, which makes it look like uvicorn is missing. Going
    # through the module sidesteps the shebang entirely.
    SKIP_STARTUP_API_TEST=true .venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port 8765 --workers "$WORKERS" &
    echo $! > "$BE_PIDFILE"
    echo "  Backend PID: $(cat "$BE_PIDFILE") (workers=$WORKERS)"
    if [ "$WORKERS" != "1" ]; then
        echo "  ⚠️  workers=$WORKERS — the Graph activity keeps threads in memory;"
        echo "      HITL resume and thread lookups can hit the wrong process."
    fi
    sleep 3
    # Quick health check
    for i in 1 2 3; do
        if curl -sf http://127.0.0.1:8765/api/chat/health >/dev/null 2>&1; then
            echo "  ✅ Backend healthy on http://localhost:8765"
            break
        fi
        sleep 2
    done
    cd "$ROOT_DIR"
}

start_frontend() {
    echo "── Frontend ─────────────────────────────"
    kill_old "frontend" 1421 "$FE_PIDFILE"
    # FRONTEND=preview serves the built bundle from dist/ instead of running the
    # dev server, which transforms modules on demand — markedly faster to load,
    # and markedly faster still on WSL, where each file read crosses into the
    # Windows filesystem. It needs `npm run build` first (and again after any
    # pull that touches the frontend); without dist/ the preview server starts
    # and immediately exits, which is why the check below reports honestly.
    if [ "${FRONTEND:-dev}" = "preview" ]; then
        if [ ! -d "$FE_DIR/dist" ]; then
            echo "  ✗ FRONTEND=preview needs a build first:  cd $FE_DIR && npm run build"
            return 1
        fi
        echo "  Starting frontend (preview — built bundle from dist/)..."
        cd "$FE_DIR"
        npm run preview &
    else
        echo "  Starting frontend (dev server)..."
        cd "$FE_DIR"
        npm run dev &
    fi
    echo $! > "$FE_PIDFILE"
    echo "  Frontend PID: $(cat "$FE_PIDFILE")"
    sleep 4
    # Ask whether the server WE STARTED is alive, not merely whether the port answers.
    #
    # `npm run dev` exits immediately when the port is taken, so a dead PID here is the real
    # signal. Curling the port alone is a false positive in exactly the case that matters: a stale
    # frontend still holding 1421 answers the request, so a start that failed outright reported
    # "✅ Frontend running" and the old instance — serving whatever it was started with — stayed.
    fe_pid="$(cat "$FE_PIDFILE")"
    if ! kill -0 "$fe_pid" 2>/dev/null; then
        echo "  ✗ Frontend did not stay running (PID $fe_pid exited) — see the Vite output above."
        if curl -sf http://localhost:1421/ >/dev/null 2>&1; then
            echo "    Something IS serving 1421: an older frontend that was never stopped."
            warn_no_port_tool
            echo "    Stop it and re-run:  bash start.sh --fe"
        fi
        cd "$ROOT_DIR"
        return 1
    fi
    # Vite binds to ::1 (IPv6 loopback) on macOS, so check `localhost`, not 127.0.0.1
    if curl -sf http://localhost:1421/ >/dev/null 2>&1; then
        echo "  ✅ Frontend running on http://localhost:1421"
    else
        echo "  ⏳ Frontend starting (may need a few more seconds)..."
    fi
    cd "$ROOT_DIR"
}

echo ""
echo "╔══════════════════════════════════════════╗"
echo "║        LangConfig — Quick Start          ║"
echo "╚══════════════════════════════════════════╝"
echo ""

# Parse args
if [ "$1" = "--be" ]; then
    start_postgres
    start_backend
elif [ "$1" = "--fe" ]; then
    start_frontend
else
    start_postgres
    start_backend
    start_frontend
fi


# ── dist/ staleness guard ────────────────────────────────────────────────────
# The backend serves `dist/` (backend/main.py mounts it) and the vite dev server on :1421 serves
# `src/` LIVE. Two front ends, only one of them follows the code — so "just refresh" is true on
# :1421 and false on :8765. Measured 2026-12-10: dist/ was built 2025-11-27 while src/ had two
# weeks of changes, and every UI fix looked broken to whoever had :8765 open. Nothing warned,
# because nothing compared the two.
check_dist_freshness() {
    local dist_index="$ROOT_DIR/dist/index.html"
    if [ ! -f "$dist_index" ]; then
        echo "  ⚠ dist/ 没有构建产物 —— :8765 将没有前端可服务（npm run build）"
        return
    fi
    # BSD find and GNU find both support -newer; -quit is GNU-only, so take the head instead.
    local newer
    newer=$(find "$ROOT_DIR/src" "$ROOT_DIR/index.html" "$ROOT_DIR/vite.config.ts" \
                 -type f -newer "$dist_index" 2>/dev/null | head -1)
    if [ -n "$newer" ]; then
        echo ""
        echo "  ⚠ dist/ 比源码旧 —— :8765 会给你**旧页面**（:1421 不受影响）"
        echo "    最新改动：${newer#$ROOT_DIR/}"
        echo "    重建：npm run build   或开发时直接用 http://localhost:1421"
    else
        echo "  ✓ dist/ 与源码同步（:8765 与 :1421 都是当前代码）"
    fi
}

echo ""
echo "Done. Use Ctrl+C to stop."
echo ""
echo "  Backend:  http://localhost:8765  (docs: http://localhost:8765/docs)"
echo "  Frontend: http://localhost:1421  (vite · 实时跟随源码)"
check_dist_freshness

# LAN mode changes what you hand to the second user: the built bundle served by
# the backend, behind a Basic-auth challenge. Saying so here is the difference
# between "it works" and "it 401s and I don't know why".
if lan_access_enabled; then
    echo ""
    echo "  LAN (accounts): http://$(lan_ip):8765"
    # Who can sign in lives in the `users` table, not in .env: the .env entries
    # were imported on the first boot and are ignored from then on. So this says
    # where accounts are managed instead of listing a file that no longer decides
    # anything — the boot log above reports the real count.
    echo "    Sign in at /signin with your own account (7-day session; sign out in"
    echo "    the user menu). Admin: user icon -> Users, to add, disable or"
    echo "    re-password people. Passwords are hashed; minimum 8 characters."
    echo "    Scripts can still use: curl -u <name>:<password> http://<ip>:8765/api/..."
    if [ -z "$(env_value LANGCONFIG_LAN_USERS)" ] && [ -z "$(env_value LANGCONFIG_LAN_PASSWORD)" ]; then
        echo "    First boot only: with no .env credential and an empty users table,"
        echo "    every LAN request is REFUSED (503) — deliberate: an enabled gate"
        echo "    with no key must not fall open. Create the first admin with:"
        echo "      cd backend && .venv/bin/python scripts/create_user.py admin '<pw>' --admin"
    fi
    if [ ! -f "$ROOT_DIR/dist/index.html" ]; then
        echo "    ⚠️  dist/index.html is missing — LAN users would reach the API but see"
        echo "        no UI. Run: cd $ROOT_DIR && npm run build"
    fi
    echo "    Accounts are separate; the data is not: projects, files, chat history,"
    echo "    knowledge and API keys are shared by every account on this instance."
else
    echo ""
    echo "  LAN mode is off (LANGCONFIG_LAN_ACCESS in .env). Note what that means:"
    echo "  :8765 listens on all interfaces with NO authentication, so anything that"
    echo "  can reach this port can drive the app — unchanged from before LAN mode"
    echo "  existed. Set LANGCONFIG_LAN_ACCESS=on + a password to gate it, or see"
    echo "  docs/reference/lan-access.md."
fi
echo ""
