#!/usr/bin/env bash
#
# reissue_crl.sh -- re-issue the CRL from the EXISTING intermediate CA.
#
#   usage:  deployment/scripts/reissue_crl.sh
#           DAYS_CRL=90 deployment/scripts/reissue_crl.sh
#
# WHY THIS EXISTS AND WHY IT IS NOT gen_pki.sh (P4.8, decision (b))
# =================================================================
# Before this script, `openssl ca -gencrl` lived in exactly ONE place in the
# repo: gen_pki.sh line ~183. So the only committed way to refresh an expiring
# CRL was to run gen_pki.sh -- which regenerates the whole PKI from the root
# down, minting a NEW ROOT CA and a NEW INTERMEDIATE. That is precisely the
# trap reissue_leaf.sh was written to close (P4.6 / F8), and the CRL had the
# same hole: a routine 30-day maintenance operation whose only tool was a
# fleet-invalidating rebuild.
#
# Rotating a CRL is routine. Rebuilding a root is not. They must not be the
# same command, and before this script they were.
#
# WHAT IS PRESERVED
# -----------------
#   * crl-db/index.txt and crl-db/crlnumber, which are the revocation LEDGER.
#     gen_pki.sh truncates index.txt (`: > crl-db/index.txt`); this script
#     never touches it, so previously revoked serials survive a refresh. A CRL
#     that silently drops a revocation is worse than an expired one -- an
#     expired CRL fails CLOSED and is noticed, a short CRL fails OPEN and is
#     not. The revocation count is asserted to be non-decreasing below.
#   * the root CA (2036) and the intermediate (2031) -- NOT touched.
#
# Only crl.cnf is rebuilt, because gen_pki.sh deletes it on the way out.
#
# NOTE: certs/ is gitignored and has never been committed. Everything this
# script writes is local to the host it runs on.
set -euo pipefail

export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CERTS="${ROOT_DIR}/certs"
cd "${CERTS}"

# The 30-day default is gen_pki.sh's, kept so a refresh does not silently
# change the validity window as a side effect. Raising it is a POLICY change
# about revocation freshness and belongs to the operator, not to this script --
# see the closing note about the recurrence.
DAYS_CRL="${DAYS_CRL:-30}"

for f in intermediate.crt intermediate.key ca-chain.crt; do
    [ -f "${f}" ] || { echo "missing ${CERTS}/${f} -- run gen_pki.sh first" >&2; exit 1; }
done
[ -f crl-db/index.txt ] || { echo "missing crl-db/index.txt (the revocation ledger)" >&2; exit 1; }
[ -f crl-db/crlnumber ] || { echo "missing crl-db/crlnumber" >&2; exit 1; }

# --------------------------------------------------------------------------- #
# 1. Read the CURRENT CRL, so the change can be diffed rather than asserted.
# --------------------------------------------------------------------------- #
OLD_REVOKED=0
if [ -f crl.pem ]; then
    OLD_LAST="$(openssl crl -in crl.pem -noout -lastupdate | cut -d= -f2)"
    OLD_NEXT="$(openssl crl -in crl.pem -noout -nextupdate | cut -d= -f2)"
    OLD_ISSUER="$(openssl crl -in crl.pem -noout -issuer | cut -d= -f2-)"
    OLD_REVOKED="$(openssl crl -in crl.pem -noout -text | grep -c 'Serial Number:' || true)"
    echo "==> current crl.pem"
    echo "    issuer      ${OLD_ISSUER}"
    echo "    lastUpdate  ${OLD_LAST}"
    echo "    nextUpdate  ${OLD_NEXT}"
    echo "    revoked     ${OLD_REVOKED}"
else
    echo "==> no existing crl.pem; issuing the first one"
fi

# --------------------------------------------------------------------------- #
# 2. Rebuild ONLY crl.cnf. index.txt / crlnumber are the ledger and survive.
#
#    index.txt.attr is created by `openssl ca` if absent, defaulting to
#    unique_subject = yes. It is written explicitly rather than inherited: the
#    dev PKI issues several leaves under the same OU, and silently depending on
#    an openssl default for whether that is allowed is how a refresh starts
#    failing on a machine with a different openssl build.
# --------------------------------------------------------------------------- #
[ -f crl-db/index.txt.attr ] || printf 'unique_subject = no\n' > crl-db/index.txt.attr

cat > crl.cnf <<EOF
[ ca ]
default_ca = CA_default

[ CA_default ]
dir             = .
database        = ./crl-db/index.txt
crlnumber       = ./crl-db/crlnumber
certificate     = ./intermediate.crt
private_key     = ./intermediate.key
default_md      = sha256
default_crl_days= ${DAYS_CRL}
EOF

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
if [ -f crl.pem ]; then
    cp crl.pem "crl.pem.${STAMP}.bak"
    echo "    backup      crl.pem.${STAMP}.bak"
fi

openssl ca -config crl.cnf -gencrl -out crl.pem.new -batch
rm -f crl.cnf

# --------------------------------------------------------------------------- #
# 3. VERIFY BEFORE INSTALLING. Three checks, and the first two are not the
#    same check: a DN match is a NAME, and anyone can put a name in a file.
#    Only -verify checks the SIGNATURE.
# --------------------------------------------------------------------------- #
NEW_ISSUER="$(openssl crl -in crl.pem.new -noout -issuer | cut -d= -f2-)"
INT_SUBJ="$(openssl x509 -in intermediate.crt -noout -subject | cut -d= -f2-)"
if [ "${NEW_ISSUER}" != "${INT_SUBJ}" ]; then
    echo "refusing to install: issuer DN does not match the intermediate" >&2
    echo "  crl issuer   ${NEW_ISSUER}" >&2
    echo "  intermediate ${INT_SUBJ}" >&2
    rm -f crl.pem.new
    exit 1
fi

# The signature, checked against the chain that signs the live leaves.
openssl crl -in crl.pem.new -CAfile ca-chain.crt -noout -verify

NEW_REVOKED="$(openssl crl -in crl.pem.new -noout -text | grep -c 'Serial Number:' || true)"
if [ "${NEW_REVOKED}" -lt "${OLD_REVOKED}" ]; then
    echo "refusing to install: revocation count DROPPED ${OLD_REVOKED} -> ${NEW_REVOKED}." >&2
    echo "A CRL that forgets a revocation fails OPEN and nobody notices." >&2
    rm -f crl.pem.new
    exit 1
fi

mv crl.pem.new crl.pem

# --------------------------------------------------------------------------- #
# 4. Re-stage the broker's copy (R2 pre-task 3). The default mosquitto.conf
#    enforces crlfile /mosquitto/certs/crl.pem, which is the bind-mounted
#    config/mosquitto/certs/crl.pem. A renewal that refreshed only certs/
#    would leave the broker on the OLD CRL until it expired and the broker
#    started failing every handshake. Both copies are updated, then compared.
# --------------------------------------------------------------------------- #
BROKER_CERTS="${ROOT_DIR}/config/mosquitto/certs"
mkdir -p "${BROKER_CERTS}"
cp crl.pem "${BROKER_CERTS}/crl.pem.tmp"
mv "${BROKER_CERTS}/crl.pem.tmp" "${BROKER_CERTS}/crl.pem"
if ! cmp -s crl.pem "${BROKER_CERTS}/crl.pem"; then
    echo "broker CRL copy differs from certs/crl.pem after staging" >&2
    exit 1
fi
echo "==> broker copy staged: config/mosquitto/certs/crl.pem (byte-identical)"
# A running broker only re-reads crlfile on SIGHUP. Not running = nothing to do.
if command -v docker >/dev/null 2>&1         && docker compose -f "${ROOT_DIR}/docker-compose.yml" ps -q mosquitto 2>/dev/null | grep -q .; then
    docker compose -f "${ROOT_DIR}/docker-compose.yml" kill -s HUP mosquitto >/dev/null         && echo "==> broker sent SIGHUP (reloads the CRL)"
fi

NEW_LAST="$(openssl crl -in crl.pem -noout -lastupdate | cut -d= -f2)"
NEW_NEXT="$(openssl crl -in crl.pem -noout -nextupdate | cut -d= -f2)"
echo "==> re-issued"
echo "    issuer      ${NEW_ISSUER}   (signature VERIFIED against ca-chain.crt)"
echo "    lastUpdate  ${NEW_LAST}"
echo "    nextUpdate  ${NEW_NEXT}   (${DAYS_CRL} days)"
echo "    revoked     ${OLD_REVOKED} -> ${NEW_REVOKED}"
echo
echo "==> THIS IS A RENEWAL, NOT A FIX. CRL checking fails CLOSED, so when"
echo "    nextUpdate passes, EVERY mTLS handshake breaks. At ${DAYS_CRL} days"
echo "    that recurs on a timer. An unattended system that needs a human on a"
echo "    ${DAYS_CRL}-day clock is not unattended -- see P48_RESULT.md."
