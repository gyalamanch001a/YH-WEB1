#!/usr/bin/env bash
set -e
cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New
if [ -f ./purnew_env/bin/activate ]; then
  source ./purnew_env/bin/activate
fi
export DEV_NO_CACHE=1
export PYTHONUNBUFFERED=1
export PYTHONPATH="$(pwd)"
# stop existing pid if running
if [ -f uvicorn.pid ]; then
  pid=$(cat uvicorn.pid)
  if ps -p "$pid" > /dev/null 2>&1; then
    kill "$pid" || true
    sleep 1
  fi
fi
nohup ./purnew_env/bin/python -m uvicorn server:app --host 0.0.0.0 --port 8000 --reload --log-level debug > server.log 2>&1 &
echo $! > uvicorn.pid
sleep 2
echo "PID: $(cat uvicorn.pid)"
echo "---- server.log head ----"
head -n 80 server.log || true
echo "---- server.log tail ----"
tail -n 80 server.log || true
