#!/bin/sh

# Activate the virtual environment
. purnew_env/bin/activate

# Add the project directory to the Python module path
export PYTHONPATH=/mnt/c/Users/Admin/OneDrive/Documents/Pur-New

# Disable caching in dev to avoid 304 / stale assets
export DEV_NO_CACHE=1

# Debugging: Print the PYTHONPATH
echo "PYTHONPATH: $PYTHONPATH"

# Run the program (use SSL if certs exist)
if [ -f cert.pem ] && [ -f key.pem ]; then
	uvicorn server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
else
	uvicorn server:app --host 0.0.0.0 --port 8000
fi