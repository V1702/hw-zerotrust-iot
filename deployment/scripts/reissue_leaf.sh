#!/usr/bin/env bash
#
# reissue_leaf.sh -- re-issue ONE leaf certificate from the EXISTING dev CA.
#
#   usage:  deployment/scripts/reissue_leaf.sh gateway
#           deployment/scripts/reissue_leaf.sh device_001
#
# WHY THIS EXISTS AND WHY IT IS NOT gen_pki.sh (P4.6, finding F8)
# ===============================================================
# The gateway leaf expires 2026-11-06. gen_pki.sh is the obvious tool and the
# WRONG one: it regenerates the whole PKI from the root down, minting a NEW
# ROOT CA and a NEW INTERMEDIATE. That would invalidate every locally enrolled
# device, every recorded thumbprint in the identity store, and the trust anchor
# the gateway is checked against -- to fix a leaf with 86 days left on it.
#
# Rotating a leaf is a routine, 90-day-cadence operation. Rebuilding a root is
# not. They must not be the same command, and before this script they were.
#
# R2 Step 4: the intermediate's key is in the ztiot-ca-token; the leaf is signed there.
# Root CA (2036) and intermediate (2031) are NOT touched.
#
# WHAT IS PRESERVED, AND WHY EACH MATTERS
# ---------------------------------------
#   * the SAN set, VERBATIM. The gateway leaf carries DNS:localhost and
#     IP:127.0.0.1 because that is how the test suite, the benchmark and a
#     local operator reach it. Dropping DNS:localhost is what forced
#     tls_insecure_set(True) into this codebase originally (D4). It is the one
#     mistake this script can make, so the SAN is read OUT OF THE CERTIFICATE
#     BEING REPLACED rather than retyped.
#   * the CN, the EKU and the CRL distribution point, on the same principle.
#   * the intermediate's nameConstraints (§2.7 P5) -- unchanged, and the
#     verification step below fails loudly if the new leaf falls outside them.
#
# The old certificate and key are backed up next to the new ones with a
# timestamp, and BOTH fingerprints are printed: a rotation nobody can diff is
# a rotation nobody can audit.
#
# NOTE: certs/ is gitignored and has never been committed. Everything this
# script writes is local to the host it runs on.
set -euo pipefail

export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

# C-07: every run is on the record in logs/pki_lifecycle.log, failures included.
source "$(dirname "${BASH_SOURCE[0]}")/pki_log.sh"
pki_log_begin "reissue_leaf.sh ${1:-}"

NAME="${1:-}"
if [ -z "${NAME}" ]; then
    echo "usage: $0 <leaf-name>   (e.g. gateway, device_001)" >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CERTS="${ROOT_DIR}/certs"
cd "${CERTS}"

DAYS_LEAF="${DAYS_LEAF:-90}"
SUBJ_BASE="/C=US/O=ZTIOT/OU=ZeroTrust-IoT"

for f in "${NAME}.crt" intermediate.crt ca-chain.crt; do
    [ -f "${f}" ] || { echo "missing ${CERTS}/${f} -- run gen_pki.sh first" >&2; exit 1; }
done

# --------------------------------------------------------------------------- #
# 1. Read the CURRENT leaf. Every field below is inherited, never retyped.
# --------------------------------------------------------------------------- #
OLD_FP="$(openssl x509 -in "${NAME}.crt" -noout -fingerprint -sha256 | cut -d= -f2)"
OLD_END="$(openssl x509 -in "${NAME}.crt" -noout -enddate | cut -d= -f2)"
CN="$(openssl x509 -in "${NAME}.crt" -noout -subject -nameopt multiline \
      | sed -n 's/ *commonName *= *//p')"
SAN="$(openssl x509 -in "${NAME}.crt" -noout -ext subjectAltName \
      | tail -n +2 | tr -d ' \n' | sed 's/IPAddress:/IP:/g')"
EKU_TEXT="$(openssl x509 -in "${NAME}.crt" -noout -ext extendedKeyUsage | tail -n +2)"
case "${EKU_TEXT}" in
    *"Server Authentication"*) EKU="serverAuth" ;;
    *"Client Authentication"*) EKU="clientAuth" ;;
    *) echo "unrecognised EKU on ${NAME}.crt: ${EKU_TEXT}" >&2; exit 1 ;;
esac
CRL_URI="$(openssl x509 -in "${NAME}.crt" -noout -ext crlDistributionPoints \
          | sed -n 's/.*URI:\(.*\)/\1/p' | tr -d ' \n')"

echo "==> re-issuing ${NAME}"
echo "    CN          ${CN}"
echo "    SAN         ${SAN}          <-- inherited, not retyped"
echo "    EKU         ${EKU}"
echo "    CRL         ${CRL_URI}"
echo "    old expiry  ${OLD_END}"
echo "    old sha256  ${OLD_FP}"

if [ -z "${SAN}" ]; then
    echo "refusing: could not read the existing SAN. Issuing without it would" >&2
    echo "silently re-open the D4 defect (hostname verification off)." >&2
    exit 1
fi

# --------------------------------------------------------------------------- #
# 2. Back up, then issue.
# --------------------------------------------------------------------------- #
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
cp "${NAME}.crt" "${NAME}.crt.${STAMP}.bak"
[ -f "${NAME}.key" ] && cp "${NAME}.key" "${NAME}.key.${STAMP}.bak"
echo "    backup      ${NAME}.{crt,key}.${STAMP}.bak"

openssl genrsa -out "${NAME}.key.new" 2048 2>/dev/null
openssl req -new -key "${NAME}.key.new" -subj "${SUBJ_BASE}/CN=${CN}" \
    -out "${NAME}.csr.new"
{
    printf "basicConstraints=CA:FALSE\n"
    printf "keyUsage=critical,digitalSignature,keyEncipherment\n"
    printf "extendedKeyUsage=%s\n" "${EKU}"
    printf "subjectAltName=%s\n" "${SAN}"
    [ -n "${CRL_URI}" ] && printf "crlDistributionPoints=URI:%s\n" "${CRL_URI}"
} > "${NAME}.ext.new"

# R2 Step 4: signed INSIDE the ztiot-ca-token (PKCS#11), in the CA container.
# No CA key file exists on this host. ${NAME}.ext.new above stays the record of
# the extensions asked for; ca_cli.py sign-csr applies the same set.
"${ROOT_DIR}/deployment/ca/ca.sh" sign-csr --csr "/certs/${NAME}.csr.new" \
    --out "/certs/${NAME}.crt.new" --eku "${EKU}" --san "${SAN}" \
    --crl-uri "${CRL_URI}" --days "${DAYS_LEAF}"

# --------------------------------------------------------------------------- #
# 3. VERIFY BEFORE INSTALLING. A leaf that does not chain is worse than an
#    expiring one: it fails now instead of in 90 days.
# --------------------------------------------------------------------------- #
openssl verify -CAfile ca-chain.crt "${NAME}.crt.new"
NEW_SAN="$(openssl x509 -in "${NAME}.crt.new" -noout -ext subjectAltName \
          | tail -n +2 | tr -d ' \n' | sed 's/IPAddress:/IP:/g')"
if [ "${NEW_SAN}" != "${SAN}" ]; then
    echo "refusing to install: SAN changed" >&2
    echo "  was ${SAN}" >&2
    echo "  now ${NEW_SAN}" >&2
    rm -f "${NAME}".{crt,key,csr,ext}.new
    exit 1
fi

mv "${NAME}.crt.new" "${NAME}.crt"
mv "${NAME}.key.new" "${NAME}.key"
rm -f "${NAME}.csr.new" "${NAME}.ext.new" ./*.srl

NEW_FP="$(openssl x509 -in "${NAME}.crt" -noout -fingerprint -sha256 | cut -d= -f2)"
NEW_END="$(openssl x509 -in "${NAME}.crt" -noout -enddate | cut -d= -f2)"
echo "==> re-issued"
echo "    new expiry  ${NEW_END}   (${DAYS_LEAF} days)"
echo "    new sha256  ${NEW_FP}"
echo "    old sha256  ${OLD_FP}"
echo "==> record BOTH fingerprints: a rotation nobody can diff is a rotation"
echo "    nobody can audit."
