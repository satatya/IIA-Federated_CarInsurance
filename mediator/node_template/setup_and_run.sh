#!/bin/bash
set -e
cd "$(dirname "$0")"
NODE_NAME=${NODE_NAME:-rto}
PORT=${PORT:-8001}
export NODE_NAME
if [ ! -s "$NODE_NAME.db" ]; then
  echo "$NODE_NAME.db not found in $(pwd)"
  echo "Copy the database from your node bundle into this folder, then rerun."
  exit 1
fi
[ -x venv/bin/python ] || python3 -m venv venv
source venv/bin/activate
pip install -q --disable-pip-version-check -r requirements.txt
echo "========================================================="
echo " $NODE_NAME agency node"
echo "========================================================="
[ -z "$NODE_TOKEN" ] && echo " NOTE: NODE_TOKEN is not set, so the node is read-only."
echo " Dashboard: http://localhost:$PORT/"
echo " Tunnel, in a second terminal:"
echo "   ssh -o ServerAliveInterval=30 -p 443 -R0:127.0.0.1:$PORT a.pinggy.io"
echo " Starting on port $PORT. Press Ctrl+C to stop."
exec python3 -m uvicorn node_api:app --host 0.0.0.0 --port "$PORT"
