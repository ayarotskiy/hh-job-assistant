#!/usr/bin/env bash
# Проверки перед выкаткой: синтаксис под системный python3, манифест расширения, стиль, типы, тесты.
# Dev-инструменты (ruff, mypy, pytest) ставит uv в .venv по uv.lock; рантайм от них не зависит.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
python3 -m py_compile server/*.py drafter/*.py
python3 -m json.tool extension/manifest.json > /dev/null
export PATH="$HOME/.local/bin:$PATH"
command -v uv > /dev/null || { echo "нужен uv: https://docs.astral.sh/uv/"; exit 1; }
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked mypy
uv run --locked pytest -q
