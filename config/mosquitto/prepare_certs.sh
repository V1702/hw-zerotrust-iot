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
# Same staging code as reissue_crl.sh and the gateway's REVOKED path
# (atomic copy + byte-identical read-back); no reload: the broker isn't up yet.
_native() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi; }
PYTHONPATH="$(_native "$ROOT")" "${PYTHON:-python}" -m core.zerotrust.crl_stage stage     "$(_native "$ROOT/certs/crl.pem")" "$(_native "$HERE/certs/crl.pem")"
echo "[mosquitto] TLS material + CRL staged -> config/mosquitto/certs/"
