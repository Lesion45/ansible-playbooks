#!/usr/bin/env sh
set -eu
script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$script_dir/ssl"
if [ -s "$script_dir/ssl/server.key" ] && [ -s "$script_dir/ssl/server.crt" ]; then
    echo "Existing certificate retained: $script_dir/ssl/server.crt"
    exit 0
fi
umask 077
openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
    -keyout "$script_dir/ssl/server.key" \
    -out "$script_dir/ssl/server.crt" \
    -subj "/CN=devops-stack.local" \
    -addext "subjectAltName=DNS:devops-stack.local,DNS:localhost,IP:127.0.0.1"
chmod 600 "$script_dir/ssl/server.key"
echo "Created a local self-signed certificate. ssl/ is ignored by Git."
