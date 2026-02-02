#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# Ensure venv is available
if [ ! -d "purnew_env" ]; then
  echo "Virtual environment not found at ./purnew_env" >&2
  exit 1
fi

# Activate env
source purnew_env/bin/activate

# Default to offline-friendly quotes to avoid yfinance hangs; override with OFFLINE_QUOTES=0
export OFFLINE_QUOTES="${OFFLINE_QUOTES:-1}"
PORT="${PORT:-8000}"
HOST="${HOST:-127.0.0.1}"

exec uvicorn server:app --host "${HOST}" --port "${PORT}" --log-level warning
