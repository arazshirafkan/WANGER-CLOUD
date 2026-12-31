#!/usr/bin/env bash
# Writes one compressed database dump. Usage: scripts/backup.sh [directory]
# The encryption keys in .env are NOT part of it. Keep them in a different place than the dumps.
set -euo pipefail
cd "$(dirname "$0")/.."
dir="${1:-backups}"
umask 077
mkdir -p "$dir"
file="$dir/wanger-$(date -u +%Y%m%dT%H%M%SZ).dump"
trap 'rm -f "$file.part"' EXIT
docker compose exec -T postgres pg_dump -U wanger -Fc wanger > "$file.part"
docker compose exec -T postgres pg_restore --list < "$file.part" > /dev/null
mv "$file.part" "$file"
echo "$file"
