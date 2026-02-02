#!/usr/bin/env bash
set -e
cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New
if [ -f uvicorn.pid ]; then
  pid=$(cat uvicorn.pid)
  if [ -n "$pid" ]; then
    if ps -p "$pid" > /dev/null 2>&1; then
      kill "$pid" || true
      sleep 1
    fi
  fi
fi
if pgrep -f "server:app" > /dev/null 2>&1; then
  pkill -f "server:app" || true
  sleep 1
fi
if [ -f ./purnew_env/bin/activate ]; then
  source ./purnew_env/bin/activate
fi
export DEV_NO_CACHE=1
export PYTHONUNBUFFERED=1
export PYTHONPATH="$(pwd)"
nohup ./purnew_env/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000 --log-level info > server.log 2>&1 &
echo $! > uvicorn.pid
sleep 2
echo "PID: $(cat uvicorn.pid)"
echo "---- server.log (tail) ----"
tail -n 200 server.log || true
