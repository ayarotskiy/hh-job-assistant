#!/usr/bin/env bash
# Выкатка через репозиторий: сервер тянет ту же ветку, видно, какой коммит крутится.
#
#   ./deploy.sh           проверки, push, git pull на сервере, перезапуск сервиса
#   ./deploy.sh --status  коммит локально и на сервере, состояние сервиса
#   ./deploy.sh --pull-only  только git pull на сервере и перезапуск: без проверок и push
#                            (выкатывает то, что уже лежит в ветке сервера — master)
# Сервер: JOBS_SSH (обязательна, например root@your-vps). Первая установка — docs/OPERATIONS.md.
# Проверки (./check.sh) требуют локальный uv; --pull-only выкатывает без проверок.
set -euo pipefail
HOST="${JOBS_SSH:?set JOBS_SSH, e.g. root@your-vps}"
DIR=/opt/job-search
cd "$(dirname "${BASH_SOURCE[0]}")"

remote_head() { ssh "$HOST" "cd $DIR && runuser -u jobs -- git rev-parse --short HEAD"; }

case "${1:-}" in
    "") ;;
    --status)
        echo "локально: $(git rev-parse --short HEAD) $(git status --porcelain | wc -l) несохранённых"
        echo "сервер:   $(remote_head)"
        ssh "$HOST" "echo \"job-search: \$(systemctl is-active job-search || true)\""
        exit 0 ;;
    --pull-only)
        ssh "$HOST" "cd $DIR && runuser -u jobs -- git pull --ff-only && systemctl restart job-search"
        srv="$(remote_head)"
        echo "выкачено: $srv"
        loc="$(git rev-parse --short HEAD)"
        [[ "$srv" == "$loc" ]] || echo "на сервере $srv, локально $loc — ветка не в master или не запушена?"
        exit 0 ;;
    *) echo "неизвестный ключ: $1"; exit 64 ;;
esac

[[ -n "$(git status --porcelain)" ]] && { echo "есть незакоммиченное — сначала коммит"; git status --short; exit 1; }
./check.sh
git push -q origin HEAD
ssh "$HOST" "cd $DIR && runuser -u jobs -- git pull --ff-only && systemctl restart job-search"
echo "выкачено: $(remote_head)"
