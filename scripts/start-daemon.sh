#!/usr/bin/env sh
# Start the DayForge daemon (WebSocket on 127.0.0.1:8765, dashboard on 127.0.0.1:5000).
set -e
cd "$(dirname "$0")/../daemon"
if [ -f .venv/bin/activate ]; then . .venv/bin/activate; fi
exec python3 main.py
