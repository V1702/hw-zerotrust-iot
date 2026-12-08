#!/usr/bin/env bash
# deployment/ca/ca.sh -- run ONE CA operation in the CA container (R2 Step 4).
#
#   deployment/ca/ca.sh selftest          gateway CA binds to the token key
#   deployment/ca/ca.sh start             gateway CA-dependent start-up (bootstrap)
#   deployment/ca/ca.sh gateway [--check|--serve ...]   THE gateway (python -m gateway
#                                         on the host hands off to this; see gateway/__main__.py)
#   deployment/ca/ca.sh reissue-crl       CRL signed via PKCS#11, staged to BOTH copies
#   deployment/ca/ca.sh sign-csr ...      issue a leaf (reissue_leaf.sh calls this)
#   deployment/ca/ca.sh revoke --cert /certs/x.crt
#   deployment/ca/ca.sh list-objects | extract
#   ZT_CA_SO_PIN=... deployment/ca/ca.sh init-token     (once; SO PIN never stored)
#   deployment/ca/ca.sh import-once --key /import/intermediate.key   (once, ever)
#
# Docker Desktop must be running: without it NO certificate can be issued or
# revoked and the CRL cannot be renewed (fail closed -- nothing falls back to a
# key file). Paths inside the container: certs/ = /certs, broker copy = /broker-certs.
set -euo pipefail
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../.." && pwd)"
VOLUME="${ZT_CA_TOKEN_VOLUME:-ztiot-ca-token}"   # override ONLY for the fail-closed mutations
_native() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi; }

# C-07: every run is on the record in logs/pki_lifecycle.log, a Docker-down failure included.
source "${HERE}/../scripts/pki_log.sh"
pki_log_begin "ca.sh ${1:-}"

docker info >/dev/null 2>&1 || { echo "ca.sh: FAIL CLOSED -- Docker is not running" >&2; exit 4; }
[ -n "${ZT_CA_SKIP_PRECHECK:-}" ] || docker volume inspect "${VOLUME}" >/dev/null 2>&1 || {
    echo "ca.sh: FAIL CLOSED -- volume ${VOLUME} is missing; it is never auto-created" >&2; exit 4; }
SESSION_VOLUME="${ZT_SESSION_TOKEN_VOLUME:-ztiot-session-token}"
[ -n "${ZT_CA_SKIP_PRECHECK:-}" ] || docker volume inspect "${SESSION_VOLUME}" >/dev/null 2>&1 || {
    echo "ca.sh: FAIL CLOSED -- device-key token volume ${SESSION_VOLUME} is missing; it is never auto-created" >&2; exit 4; }
[ -f "${HERE}/ca.env" ] || { echo "ca.sh: FAIL CLOSED -- ${HERE}/ca.env (HSM_PIN) missing" >&2; exit 4; }

extra=()
[ -n "${ZT_CA_SO_PIN:-}" ] && extra+=(-e ZT_CA_SO_PIN)
[ -n "${ZT_CA_IMPORT_DIR:-}" ] && extra+=(-v "$(_native "${ZT_CA_IMPORT_DIR}"):/import:ro")
[ -n "${ZT_CA_WORK_DIR:-}" ] && extra+=(-v "$(_native "${ZT_CA_WORK_DIR}"):/work")
# ZT_CA_RUN_ENV="K=V ..." -- extra container env, used ONLY by ca_proof.py's mutations
for kv in ${ZT_CA_RUN_ENV:-}; do extra+=(-e "${kv}"); done
# ZT_CA_PASS_ENV="NAME ..." -- host variables passed through BY NAME (values never on a
# command line); ZT_CA_PUBLISH / ZT_CA_RUN_NAME -- the gateway hand-off only
for n in ${ZT_CA_PASS_ENV:-}; do extra+=(-e "${n}"); done
[ -n "${ZT_CA_PUBLISH:-}" ] && extra+=(-p "${ZT_CA_PUBLISH}")
[ -n "${ZT_CA_RUN_NAME:-}" ] && extra+=(--name "${ZT_CA_RUN_NAME}")
export ZT_CA_TOKEN_VOLUME="${VOLUME}" ZT_SESSION_TOKEN_VOLUME="${SESSION_VOLUME}"
# The CA volume is mounted by SUBPATH (its one token dir), never with the session volume
# nested inside it (that created an empty zt-session/ dir IN the CA volume). Count the
# token dirs (a dir holding token.object) read-only -- only if the volume exists, because
# `docker run -v` would CREATE a missing one. init-token on an empty volume uses ca-init.
service=ca
export ZT_CA_TOKEN_SUBDIR="${ZT_CA_TOKEN_SUBDIR:-absent}"
if docker volume inspect "${VOLUME}" >/dev/null 2>&1; then
    tdirs="$(docker run --rm -v "${VOLUME}:/t:ro" --entrypoint sh ztiot-r1:dev -c         'for d in /t/*/; do [ -f "${d}token.object" ] && basename "$d"; done; true' | tr -d '')"
    n="$(printf '%s' "${tdirs}" | grep -c . || true)"
    if [ "${1:-}" = "init-token" ] && [ "${n}" = "0" ]; then
        service=ca-init
    elif [ "${n}" = "1" ]; then
        ZT_CA_TOKEN_SUBDIR="${tdirs}"
    elif [ "${1:-}" != "init-token" ]; then
        echo "ca.sh: FAIL CLOSED -- volume ${VOLUME} holds ${n} token dirs, need exactly 1" >&2; exit 4
    fi
fi
set +e
docker compose -f "$(_native "${HERE}/docker-compose.ca.yml")" run --rm -T "${extra[@]}" "${service}" "$@"
rc=$?
set -e
if [ "${1:-}" = "reissue-crl" ] && [ ${rc} -eq 0 ]; then
    # the container staged both copies with reload=none; SIGHUP the host broker
    cd "${ROOT}"
    PYTHONPATH="$(_native "${ROOT}")" "${PYTHON:-python}" -c \
      "import json;from core.zerotrust.crl_stage import reload_broker;print(json.dumps(reload_broker()))"
fi
exit ${rc}
