#!/usr/bin/env sh
set -eu
case "$HTTPS_PORT" in ''|*[!0-9]*) echo "HTTPS_PORT must be numeric" >&2; exit 1;; esac
envsubst '${HTTPS_PORT}' < /etc/nginx/templates/notes.conf.template > /tmp/default.conf
exec nginx "$@"
