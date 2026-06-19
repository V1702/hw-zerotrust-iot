#!/usr/bin/env bash
#
# gen_pki.sh -- Generate the development PKI for the Zero-Trust IoT gateway.
#
#   Root CA          RSA-4096, 10-year validity, self-signed
#   Intermediate CA  RSA-4096,  5-year validity, signed by Root CA
#   3 device certs   RSA-2048,  1-year validity, signed by Intermediate (clientAuth)
#   Gateway server   RSA-2048,  1-year validity, signed by Intermediate (serverAuth)
#
# Output: certs/ (relative to the repo root)
#
# Works on Linux/macOS and on Windows via Git-Bash (OpenSSL 3.x).
set -euo pipefail

# On Windows/Git-Bash (MSYS), stop POSIX paths in -subj/-addext from being
# rewritten into Windows paths (e.g. "/C=US/..." -> "C:/Program Files/...").
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

# Resolve repo root (this script lives in deployment/scripts/).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CERTS="${ROOT_DIR}/certs"
mkdir -p "${CERTS}"
cd "${CERTS}"

DAYS_10Y=3650
DAYS_5Y=1825
DAYS_1Y=365
SUBJ_BASE="/C=US/O=ZTIOT/OU=ZeroTrust-IoT"

echo "==> Output directory: ${CERTS}"

# --------------------------------------------------------------------------- #
# 1. Root CA (RSA-4096, 10 years, self-signed)
# --------------------------------------------------------------------------- #
echo "==> [1/4] Root CA"
openssl genrsa -out ca.key 4096
openssl req -x509 -new -nodes -key ca.key -sha256 -days "${DAYS_10Y}" \
    -subj "${SUBJ_BASE}/CN=ZTIOT Root CA" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out ca.crt

# --------------------------------------------------------------------------- #
# 2. Intermediate CA (RSA-4096, 5 years, signed by Root)
# --------------------------------------------------------------------------- #
echo "==> [2/4] Intermediate CA"
openssl genrsa -out intermediate.key 4096
openssl req -new -key intermediate.key \
    -subj "${SUBJ_BASE}/CN=ZTIOT Intermediate CA" \
    -out intermediate.csr
printf "basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n" > intermediate.ext
openssl x509 -req -in intermediate.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -sha256 -days "${DAYS_5Y}" \
    -extfile intermediate.ext \
    -out intermediate.crt

# Full chain used to verify leaf certificates.
cat intermediate.crt ca.crt > ca-chain.crt

# Helper: issue a leaf cert (clientAuth or serverAuth) signed by the intermediate.
# usage: issue_leaf <name> <cn> <eku>
issue_leaf() {
    local name="$1" cn="$2" eku="$3"
    echo "    - ${name} (${eku})"
    openssl genrsa -out "${name}.key" 2048
    openssl req -new -key "${name}.key" -subj "${SUBJ_BASE}/CN=${cn}" -out "${name}.csr"
    printf "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=%s\nsubjectAltName=DNS:%s\n" "${eku}" "${cn}" > "${name}.ext"
    openssl x509 -req -in "${name}.csr" \
        -CA intermediate.crt -CAkey intermediate.key -CAcreateserial \
        -sha256 -days "${DAYS_1Y}" \
        -extfile "${name}.ext" \
        -out "${name}.crt"
}

# --------------------------------------------------------------------------- #
# 3. Three test device certificates (clientAuth)
# --------------------------------------------------------------------------- #
echo "==> [3/4] Device certificates"
issue_leaf device_001 "ztiot-device-001" "clientAuth"
issue_leaf device_002 "ztiot-device-002" "clientAuth"
issue_leaf device_003 "ztiot-device-003" "clientAuth"

# --------------------------------------------------------------------------- #
# 4. Gateway server certificate (serverAuth)
# --------------------------------------------------------------------------- #
echo "==> [4/4] Gateway server certificate"
issue_leaf gateway "gateway.ztiot.local" "serverAuth"

# Clean up CSRs, extension and serial scratch files.
rm -f ./*.csr ./*.srl ./*.ext

# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #
echo "==> Verifying device + gateway certificates against the chain"
for crt in device_001.crt device_002.crt device_003.crt gateway.crt; do
    openssl verify -CAfile ca-chain.crt "${crt}"
done

echo "==> PKI generation complete. Files in ${CERTS}:"
ls -1 "${CERTS}"
