#!/usr/bin/env bash
# Creates .env with fresh random secrets. Never overwrites an existing file.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -e .env ] && { echo ".env already exists, nothing changed" >&2; exit 1; }
gid=$(stat -c %g /var/run/docker.sock 2>/dev/null || echo 999)
umask 077
sed -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|" \
    -e "s|^WANGER_ENCRYPTION_KEYS=.*|WANGER_ENCRYPTION_KEYS=v1:$(openssl rand -base64 32)|" \
    -e "s|^DOCKER_GID=.*|DOCKER_GID=$gid|" .env.example > .env
echo "Created .env. Store a copy of WANGER_ENCRYPTION_KEYS somewhere safe."
