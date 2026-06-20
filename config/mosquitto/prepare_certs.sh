#!/usr/bin/env bash
# Stage the broker's TLS material from the project dev PKI (certs/).
# The resulting config/mosquitto/certs/ is gitignored (keys never committed);
# run this once before `docker compose up` on a fresh clone.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
mkdir -p "$HERE/certs"
cp "$ROOT/certs/ca-chain.crt" "$HERE/certs/ca.crt"
cp "$ROOT/certs/gateway.crt" "$HERE/certs/server.crt"
cp "$ROOT/certs/gateway.key" "$HERE/certs/server.key"
echo "[mosquitto] TLS material staged -> config/mosquitto/certs/"
