#!/usr/bin/env bash
# Ставит исполнитель черновиков как systemd --user таймер (Linux или WSL с systemd).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNITS="$HOME/.config/systemd/user"
CONF="$HOME/.config/job-search"

if ! systemctl --user show-environment > /dev/null 2>&1; then
    echo "systemctl --user недоступен. В WSL включите systemd: в /etc/wsl.conf"
    echo "    [boot]"
    echo "    systemd=true"
    echo "затем в Windows: wsl --shutdown, и откройте WSL заново. docs/OPERATIONS.md, «Исполнитель черновиков»."
    exit 1
fi

mkdir -p "$UNITS" "$CONF"
sed "s|@REPO@|$REPO|g" "$REPO/drafter/job-search-drafter.service" > "$UNITS/job-search-drafter.service"
cp "$REPO/drafter/job-search-drafter.timer" "$UNITS/job-search-drafter.timer"

if [[ ! -e "$CONF/drafter.env" ]]; then
    (umask 077; cat > "$CONF/drafter.env" <<ENV
JOBS_URL=https://jobs.example.com
JOBS_TOKEN_NAME=js-draft
JOBS_TOKEN=
DRAFT_MODEL=opus
CLAUDE_BIN=$(command -v claude || true)
DRAFT_TIMEOUT=600
ENV
    )
    echo "создан $CONF/drafter.env — впишите JOBS_TOKEN"
fi
chmod 600 "$CONF/drafter.env"

systemctl --user daemon-reload
systemctl --user enable --now job-search-drafter.timer

if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)" != "yes" ]]; then
    echo "linger выключен: без него таймер не работает вне сессии. Выполните: loginctl enable-linger $USER"
fi
command -v claude > /dev/null || echo "claude не найден в PATH — укажите CLAUDE_BIN в $CONF/drafter.env"
echo "готово. Проверка: python3 $REPO/drafter/drafter.py --check"
