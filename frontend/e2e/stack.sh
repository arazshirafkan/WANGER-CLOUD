#!/usr/bin/env bash
# Starts a real API and worker on an empty database for the end-to-end tests. Mock integrations only.
# The database "wanger_e2e" is dropped on every start.
set -euo pipefail
cd "$(dirname "$0")/../../backend"
admin="${E2E_DATABASE_ADMIN_URL:-postgresql://wanger:wanger@localhost:5432/postgres}"
data="$(mktemp -d)"
export WANGER_DATABASE_URL="${admin/postgresql:/postgresql+psycopg:}"
export WANGER_DATABASE_URL="${WANGER_DATABASE_URL%/*}/wanger_e2e"
export WANGER_DATA_DIR="$data" WANGER_ENABLE_LOCAL_RUNTIME=true WANGER_RETRY_BASE_SECONDS=0.2 WANGER_LOG_LEVEL=WARNING
export WANGER_LOGIN_RATE_LIMIT_PER_MINUTE=100 WANGER_RATE_LIMIT_PER_MINUTE=6000
uv run --frozen python - "$admin" <<'PY'
import sys
import psycopg
with psycopg.connect(sys.argv[1], autocommit=True) as db:
    db.execute("DROP DATABASE IF EXISTS wanger_e2e WITH (FORCE)")
    db.execute("CREATE DATABASE wanger_e2e")
PY
uv run --frozen alembic upgrade head
uv run --frozen python -m app.worker &
worker=$!
uv run --frozen uvicorn --factory app.main:create_app --port "${E2E_API_PORT:-8100}" --log-level warning &
api=$!
trap 'kill $worker $api 2>/dev/null; wait; rm -rf "$data"' EXIT
trap 'exit 0' INT TERM
wait -n
