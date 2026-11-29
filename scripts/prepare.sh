#!/usr/bin/env sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
if [ ! -f .env ]; then
    umask 077
    password=$(openssl rand -hex 24)
    printf 'COMPOSE_PROJECT_NAME=devops-stack\nDB_PASSWORD=%s\nHTTPS_PORT=8443\nHTTP_PORT=8080\nADMINER_PORT=8081\n' "$password" > .env
    echo "Created .env with a random database password."
fi
sh nginx/generate-cert.sh
docker compose config --quiet
echo "Prepared. To deploy explicitly: docker compose up -d --build --wait"
