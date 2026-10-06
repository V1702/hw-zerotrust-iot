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
# The CRL is REQUIRED: mosquitto.conf sets crlfile, so a broker without one
# refuses to start (fail closed). Renewals re-stage it via reissue_crl.sh.
[ -f "$ROOT/certs/crl.pem" ] || { echo "[mosquitto] missing certs/crl.pem -- run deployment/scripts/reissue_crl.sh" >&2; exit 1; }
cp "$ROOT/certs/crl.pem" "$HERE/certs/crl.pem.tmp"
mv "$HERE/certs/crl.pem.tmp" "$HERE/certs/crl.pem"
echo "[mosquitto] TLS material + CRL staged -> config/mosquitto/certs/"
