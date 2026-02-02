#!/usr/bin/env bash
cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New ; exit 1
if [ -f ./purnew_env/bin/activate ]; then source ./purnew_env/bin/activate; fi
export DEV_NO_CACHE=1
export PYTHONUNBUFFERED=1
export PYTHONPATH=/mnt/c/Users/Admin/OneDrive/Documents/Pur-New
nohup python -m uvicorn server:app --host 127.0.0.1 --port 8001 --reload --log-level debug > server_8001.log 2>&1 ;&
echo  > uvicorn_8001.pid
sleep 1
echo "--- PID ---"
cat uvicorn_8001.pid
sleep 1
echo "--- tail server_8001.log ---"
tail -n 200 server_8001.log ; true
