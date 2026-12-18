# Эксплуатация job-search

Установка на сервер, выкатка и настройка исполнителя черновиков. Конкретные адреса и секреты здесь не
приводятся: сервер — `<VPS>` (в `deploy.sh` — переменная `JOBS_SSH`), адрес сервиса — `<JOBS_URL>`.

## Начальные данные

`seed.json` (формат — в README) хранится вне репозитория, например в `~/.config/job-search/`
(`seed*.json` в `.gitignore`). Повторный импорт дублей не создаёт.

## Первая установка на сервер

    useradd --system --home /opt/job-search --shell /usr/sbin/nologin jobs
    git clone <репозиторий> /opt/job-search && chown -R jobs: /opt/job-search
    cp /opt/job-search/deploy/job-search.service /etc/systemd/system/
    systemctl daemon-reload && systemctl enable --now job-search
    # seed.json скопировать в /var/lib/job-search/, импортировать и удалить:
    runuser -u jobs -- env JOBS_DB=/var/lib/job-search/jobs.db python3 server/jobs.py import /var/lib/job-search/seed.json

Сервис подключается к порталу строкой `jobs` в `services.yaml` репозитория портала (доступ только admin)
и путём `api: [/api/*]` для API; конфигурация прокси руками не правится.

Часовой пояс окна поиска (8–22) и дат отклика задаётся переменной `JOBS_TZ` в юните (по умолчанию
`Asia/Novosibirsk`).

## Выкатка

    JOBS_SSH=root@<VPS> ./deploy.sh              # проверки, push, git pull на сервере, перезапуск
    JOBS_SSH=root@<VPS> ./deploy.sh --status     # какой коммит крутится локально и на сервере
    JOBS_SSH=root@<VPS> ./deploy.sh --pull-only  # только git pull --ff-only и перезапуск, без проверок и push

`./check.sh` (его зовёт `deploy.sh`) требует локальный `uv`; `--pull-only` проверки не запускает.
Перед выкаткой, которая меняет схему, — копия базы:
`cp /var/lib/job-search/jobs.db /var/lib/job-search/jobs.db.bak-<дата>`. Схема дополняется при старте
(`CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ADD COLUMN`).

## Токены API

Расширение ходит с токеном `js-ext`, исполнитель — с `js-draft`. Токены выпускает портал
(`./deploy.sh --token jobs <имя>` в репозитории портала); значение берётся из секретов портала и вводится
в окошке расширения или в `drafter.env`. Без `Remote-User`, равного настройке `drafter_user`
(по умолчанию `js-draft`), `/api/drafts/*` отвечает 403.

## Расширение Chrome

`chrome://extensions` → «Режим разработчика» → «Загрузить распакованное» → каталог `extension/`. В окошке
расширения — адрес сервиса `<JOBS_URL>`, имя токена `js-ext` и токен; они хранятся в `chrome.storage.local`.
Затем на `/criteria` — порог, стоп-слова, плюсы и URL поиска.

## Исполнитель черновиков

Работает на машине пользователя: таймер systemd --user раз в ~90 секунд запускает `drafter.py`.

    drafter/install.sh                       # юниты в ~/.config/systemd/user, drafter.env, таймер
    $EDITOR ~/.config/job-search/drafter.env # JOBS_URL=<JOBS_URL>, JOBS_TOKEN (права 600, иначе отказ)
    python3 drafter/drafter.py --check       # очередь на сервере и claude --version
    journalctl --user -u job-search-drafter  # лог: номер, время, стоимость, обрезанная ошибка

Настройки `drafter.env`: `JOBS_URL`, `JOBS_TOKEN_NAME=js-draft`, `JOBS_TOKEN`, `DRAFT_MODEL=opus`,
`CLAUDE_BIN`, `DRAFT_TIMEOUT=600`. Нужен systemd --user; чтобы таймер работал без открытой сессии —
`loginctl enable-linger $USER`.
