#!/usr/bin/env bash
# Replaces the database with a dump. Usage: scripts/restore.sh FILE --replace-all-data
set -euo pipefail
file="$(realpath "${1:?usage: scripts/restore.sh FILE --replace-all-data}")"
[ "${2:-}" = "--replace-all-data" ] || { echo "This deletes the current data. Add --replace-all-data to continue." >&2; exit 1; }
cd "$(dirname "$0")/.."
docker compose exec -T postgres pg_restore --list < "$file" > /dev/null
docker compose stop api worker
docker compose exec -T postgres pg_restore -U wanger -d wanger --clean --if-exists --single-transaction --exit-on-error < "$file"
docker compose run --rm migrate
docker compose start api worker
echo "Restored $file"
