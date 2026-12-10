#!/usr/bin/env bash
# 在 ECS 上先跑这一份：只读，不改任何东西。把输出贴回来决定下一步。
#
#   ssh root@8.216.107.126 'bash -s' < work/deploy/recon.sh
#
# 它回答五个问题：机器什么样、代码在哪一版、服务怎么起的、库是什么版本、
# 上次部署留下了什么（.env / venv / dist / 备份）。
set -u

echo "══ 1. 机器 ══"
cat /etc/os-release 2>/dev/null | grep -E '^(PRETTY_NAME|VERSION_ID)=' || true
uname -r; echo "cpu: $(nproc) 核"; free -g | awk 'NR<=2'; df -h / | tail -1

echo
echo "══ 2. 代码 ══"
for d in /root/langconfig /opt/langconfig /srv/langconfig /root/app /home/*/langconfig; do
  [ -d "$d/.git" ] || continue
  echo "repo: $d"
  git -C "$d" log -1 --format='  HEAD %h %ad %s' --date=short
  git -C "$d" status --porcelain | head -5 | sed 's/^/  dirty: /'
  git -C "$d" remote -v | head -2 | sed 's/^/  /'
  ls -la "$d" | head -12 | sed 's/^/  /'
done

echo
echo "══ 3. 服务怎么起的 ══"
systemctl list-units --type=service --state=running 2>/dev/null \
  | grep -iE 'langconfig|carrier|uvicorn|gunicorn|nginx|caddy|postgres|redis' || echo "  （没有匹配的 systemd 单元）"
echo "-- 监听 --"
(ss -lntp 2>/dev/null || netstat -lntp) | head -20
echo "-- 进程 --"
ps -eo pid,etime,cmd 2>/dev/null | grep -iE 'uvicorn|main.py|node|caddy|nginx' | grep -v grep | head -10

echo
echo "══ 4. 数据库 ══"
(psql --version 2>/dev/null || sudo -u postgres psql --version 2>/dev/null) || echo "  psql 不在 PATH"
sudo -u postgres psql -Atc "select datname, pg_size_pretty(pg_database_size(datname)) from pg_database where datistemplate=false" 2>/dev/null \
  || psql -Atc "select datname from pg_database where datistemplate=false" 2>/dev/null || echo "  读不到库列表"
for db in langconfig esg_labor cream_pilot talent_db; do
  echo -n "  $db alembic: "
  sudo -u postgres psql -d "$db" -Atc "select version_num from alembic_version" 2>/dev/null \
    || echo "(无)"
done

echo
echo "══ 5. 运行时与上次部署的痕迹 ══"
for c in node npm python3 uv git psql pg_dump caddy nginx java; do
  printf '  %-8s %s\n' "$c" "$(command -v $c || echo 缺)"
done
node -v 2>/dev/null; python3 -V 2>/dev/null
for d in /root/langconfig /opt/langconfig; do
  [ -d "$d" ] || continue
  echo "  .env: $([ -f "$d/.env" ] && echo 有（$(grep -c . "$d/.env") 行） || echo 无)"
  echo "  backend/.venv: $([ -x "$d/backend/.venv/bin/python" ] && "$d/backend/.venv/bin/python" -V 2>/dev/null || echo 无)"
  echo "  dist/: $([ -f "$d/dist/index.html" ] && echo 有 || echo 无)"
  echo "  requirement 摘要: $([ -f "$d/backend/requirements.txt" ] && wc -l < "$d/backend/requirements.txt") 行"
done
echo
echo "══ 完 ══"
