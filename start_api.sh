#!/usr/bin/env bash
# Start the SCOPE query API
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Use the project venv explicitly; a bare `uvicorn` can resolve to the
# system Python, whose FastAPI/Starlette versions do not match.
PY=".venv/bin/python"
[ -x "$PY" ] || PY="python3"

echo "Starting SCOPE Query API on http://localhost:8000"
echo "Docs: http://localhost:8000/docs"

exec "$PY" -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
