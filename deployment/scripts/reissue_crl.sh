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
# R2 FU4: SIGNED THROUGH THE HSM. The CRL is no longer made by
# `openssl ca -gencrl` with certs/intermediate.key: core/zerotrust/reissue_crl.py
# builds it from the SAME ledger (crl-db/index.txt + crlnumber) and the
# intermediate's key signs it INSIDE the token (PKCS#11 C_Sign; SoftHSM with
# ZT_HSM_BACKEND=pkcs11 ZT_HSM_PKCS11_LIB=... HSM_TOKEN_LABEL=... HSM_PIN=...).
# R2 Step 4 (2026-10-13): NO key file is read, ever; the key exists only in the
# ztiot-ca-token volume, and on this host the script runs INSIDE the CA container
# (deployment/ca/ca.sh reissue-crl). openssl still VERIFIES the result against
# ca-chain.crt below, and nothing is backed up or installed unless it verifies.
#
# NOTE: certs/ is gitignored and has never been committed. Everything this
# script writes is local to the host it runs on. ZT_CERTS_DIR overrides it
# (the Docker lab runs this script against its own /pki).
set -euo pipefail

export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CERTS="${ZT_CERTS_DIR:-${ROOT_DIR}/certs}"
cd "${CERTS}"
_native() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi; }
PY() { PYTHONPATH="$(_native "${ROOT_DIR}")" "${PYTHON:-python}" "$@"; }

# The 30-day default is gen_pki.sh's, kept so a refresh does not silently
# change the validity window as a side effect. Raising it is a POLICY change
# about revocation freshness and belongs to the operator, not to this script --
# see the closing note about the recurrence.
DAYS_CRL="${DAYS_CRL:-30}"

for f in intermediate.crt ca-chain.crt; do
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
# 2. index.txt / crlnumber are the ledger and survive. (index.txt.attr is kept
#    for `openssl ca` users of the same directory: unique_subject = no.)
# --------------------------------------------------------------------------- #
[ -f crl-db/index.txt.attr ] || printf 'unique_subject = no\n' > crl-db/index.txt.attr

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
# (the backup of the current crl.pem is taken just before the install below, so
#  a run that fails to sign -- no token key, Docker down -- leaves certs/ untouched)

# signed INSIDE the HSM token (no private key file is needed or read once the
# token holds the key); numbered from crl-db/crlnumber, which it advances
PY -m core.zerotrust.reissue_crl "$(_native "${CERTS}")" "$(_native "${CERTS}/crl.pem.new")" --days "${DAYS_CRL}"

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
# MONOTONE (R2 FU1): every serial of the current list must still be listed --
# a SET check, not a count (drop one + add one keeps the count and fails open).
# The only exception is a certificate the ledger shows has EXPIRED.
if [ -f crl.pem ] && ! PY -m core.zerotrust.crl_stage monotone "$(_native "${CERTS}/crl.pem")" "$(_native "${CERTS}/crl.pem.new")" --ledger "$(_native "${CERTS}/crl-db/index.txt")"; then
    echo "refusing to install: the new CRL drops a revoked serial (above)." >&2
    echo "A CRL that forgets a revocation fails OPEN and nobody notices." >&2
    rm -f crl.pem.new
    exit 1
fi

if [ -f crl.pem ]; then
    cp crl.pem "crl.pem.${STAMP}.bak"
    echo "    backup      crl.pem.${STAMP}.bak"
fi
# install DURABLY (fsync + rename + directory fsync, byte-identical read-back)
PY -m core.zerotrust.crl_stage stage "$(_native "${CERTS}/crl.pem.new")" "$(_native "${CERTS}/crl.pem")"
rm -f crl.pem.new

# --------------------------------------------------------------------------- #
# 4. Re-stage the broker's copy (R2 pre-task 3). The default mosquitto.conf
#    enforces crlfile /mosquitto/certs/crl.pem, which is the bind-mounted
#    config/mosquitto/certs/crl.pem. A renewal that refreshed only certs/
#    would leave the broker on the OLD CRL until it expired and the broker
#    started failing every handshake. Both copies are updated, then compared.
#    Staging and the broker reload are core/zerotrust/crl_stage.py -- the SAME
#    code the gateway's REVOKED path (CRLPublisher) runs: atomic copy,
#    byte-identical read-back, SIGHUP via docker compose if the broker is up.
# --------------------------------------------------------------------------- #
PY -m core.zerotrust.crl_stage stage "$(_native "${CERTS}/crl.pem")" "$(_native "${BROKER_CRL:-${ROOT_DIR}/config/mosquitto/certs/crl.pem}")" --reload "${ZT_BROKER_RELOAD:-default}"
echo "==> broker copy staged (byte-identical) and reload requested"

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
