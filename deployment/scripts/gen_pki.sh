#!/usr/bin/env bash
#
# gen_pki.sh -- Generate the development PKI for the Zero-Trust IoT gateway.
#
#   Root CA          RSA-4096, 10-year validity, self-signed
#   Intermediate CA  RSA-4096,  5-year validity, signed by Root CA, name-constrained
#   3 device certs   RSA-2048, 90-day  validity, signed by Intermediate (clientAuth)
#   Gateway server   RSA-2048, 90-day  validity, signed by Intermediate (serverAuth)
#   crl.pem          CRL issued by the Intermediate (empty unless REVOKE is set)
#
# Output: certs/ (relative to the repo root)
#
# NOTE (§2.7): certs/ is gitignored and has never been committed. Everything
# this script writes is local to the host it runs on, including ca.key -- which
# is exactly the limitation docs/PKI_PRODUCTION.md describes. Regenerating
# invalidates every locally enrolled device and any pinned thumbprint.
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
# §2.7 P5: leaves are 90 days, not 365. docs/PKI_PRODUCTION.md has told
# operators to "target 90 days or less" since D4 while this script issued
# 1-year certificates -- the doc and the generator now agree. A 1-year manual
# certificate is a scheduled outage; check_pki() warns 30 days out.
DAYS_LEAF=90
SUBJ_BASE="/C=US/O=ZTIOT/OU=ZeroTrust-IoT"
# Device namespace the intermediate is constrained to. Kept as a variable so
# the constraint and the CNs issued below cannot drift apart.
DEVICE_DNS_SUFFIX="ztiot.local"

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
# pathlen:0 was already here (verified, not re-added) -- the intermediate may
# not issue further CAs.
#
# §2.7 P5 adds nameConstraints, limiting the intermediate to the ZTIOT device
# namespace so a leaked intermediate key cannot mint a certificate for an
# unrelated domain. Two things about this are load-bearing:
#
#   * every name any leaf actually carries must be inside a permitted subtree,
#     or chain verification fails for VALID certificates. That includes
#     DNS:localhost and IP:127.0.0.1, which the D4 gateway SAN needs -- losing
#     them is what forced tls_insecure_set(True) into the codebase originally.
#     Device leaves are therefore issued as <id>.ztiot.local (their CN stays
#     the bare device id, which is what the policy engine authorises on).
#   * it is NOT marked critical. A critical nameConstraints extension is
#     rejected outright by verifiers that do not implement it, and the
#     constraint is a defence-in-depth measure here, not the thing standing
#     between the fleet and an attacker. OpenSSL enforces it either way.
printf "basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\nnameConstraints=permitted;DNS:.%s,permitted;DNS:localhost,permitted;IP:127.0.0.1/255.255.255.255\n" \
    "${DEVICE_DNS_SUFFIX}" > intermediate.ext
openssl x509 -req -in intermediate.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -sha256 -days "${DAYS_5Y}" \
    -extfile intermediate.ext \
    -out intermediate.crt

# Full chain used to verify leaf certificates.
cat intermediate.crt ca.crt > ca-chain.crt

# Helper: issue a leaf cert (clientAuth or serverAuth) signed by the intermediate.
# usage: issue_leaf <name> <cn> <eku> [extra_san,...]
#
# The 4th argument appends additional subjectAltName entries, already prefixed
# (e.g. "DNS:localhost,IP:127.0.0.1"). A server certificate must carry every
# name it is actually reached by: before D4 the gateway leaf had only
# DNS:gateway.ztiot.local, so any client connecting to "localhost" -- which is
# how the whole test suite reaches it -- failed hostname verification. That is
# why tests/integration/benchmark.py had disabled verification outright. The
# fix is the SAN, never tls_insecure_set().
# usage: issue_leaf <name> <cn> <eku> <full_san>
#
# The 4th argument is now the COMPLETE subjectAltName list, already prefixed
# (e.g. "DNS:localhost,IP:127.0.0.1"). It used to be an *addition* to an
# implicit "DNS:${cn}", which cannot work once the intermediate is
# name-constrained: a bare device id like "ztiot-device-001" is not inside
# .ztiot.local and would make its own certificate unverifiable.
issue_leaf() {
    local name="$1" cn="$2" eku="$3" san="$4"
    echo "    - ${name} (${eku}) SAN=${san}"
    openssl genrsa -out "${name}.key" 2048
    openssl req -new -key "${name}.key" -subj "${SUBJ_BASE}/CN=${cn}" -out "${name}.csr"
    printf "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=%s\nsubjectAltName=%s\ncrlDistributionPoints=URI:http://pki.%s/crl.pem\n" \
        "${eku}" "${san}" "${DEVICE_DNS_SUFFIX}" > "${name}.ext"
    openssl x509 -req -in "${name}.csr" \
        -CA intermediate.crt -CAkey intermediate.key -CAcreateserial \
        -sha256 -days "${DAYS_LEAF}" \
        -extfile "${name}.ext" \
        -out "${name}.crt"
}

# --------------------------------------------------------------------------- #
# 3. Three test device certificates (clientAuth)
# --------------------------------------------------------------------------- #
echo "==> [3/4] Device certificates"
# CN stays the bare device id -- that is what MTLSConfig.get_device_id_from_cert
# returns and what the policy engine authorises on. The SAN moves inside the
# constrained namespace so the leaf verifies under the intermediate's
# nameConstraints. Client certificates are never hostname-checked, so the SAN
# is an identifier here, not a reachability claim.
issue_leaf device_001 "ztiot-device-001" "clientAuth" "DNS:ztiot-device-001.${DEVICE_DNS_SUFFIX}"
issue_leaf device_002 "ztiot-device-002" "clientAuth" "DNS:ztiot-device-002.${DEVICE_DNS_SUFFIX}"
issue_leaf device_003 "ztiot-device-003" "clientAuth" "DNS:ztiot-device-003.${DEVICE_DNS_SUFFIX}"

# --------------------------------------------------------------------------- #
# 4. Gateway server certificate (serverAuth)
# --------------------------------------------------------------------------- #
echo "==> [4/4] Gateway server certificate"
# localhost / 127.0.0.1 are how the test suite, the benchmark and a local
# operator reach this gateway. They are in the SAN so those clients can verify
# properly instead of switching verification off.
# The D4 SAN set, verbatim and complete. Do not drop an entry: DNS:localhost is
# the name the whole test suite reaches the gateway by, and losing it silently
# re-opens the defect D4 closed.
issue_leaf gateway "gateway.ztiot.local" "serverAuth" \
    "DNS:gateway.${DEVICE_DNS_SUFFIX},DNS:localhost,IP:127.0.0.1"

# --------------------------------------------------------------------------- #
# 5. CRL (§2.7 P3) -- issued by the intermediate, empty by default.
#
# An EMPTY CRL is the correct default and is not a no-op: it is what lets an
# operator arm ZT_PKI_CRL and have revocation actually enforced before anything
# needs revoking. Set REVOKE to a space-separated list of leaf names to revoke
# them, e.g.  REVOKE="device_002" deployment/scripts/gen_pki.sh
# --------------------------------------------------------------------------- #
echo "==> [5/5] Certificate revocation list"
REVOKE="${REVOKE:-}"
mkdir -p crl-db
: > crl-db/index.txt
[ -f crl-db/crlnumber ] || echo 1000 > crl-db/crlnumber

cat > crl.cnf <<'EOF'
[ ca ]
default_ca = CA_default

[ CA_default ]
dir             = .
database        = ./crl-db/index.txt
crlnumber       = ./crl-db/crlnumber
certificate     = ./intermediate.crt
private_key     = ./intermediate.key
default_md      = sha256
default_crl_days= 30
EOF

for name in ${REVOKE}; do
    echo "    - revoking ${name}"
    openssl ca -config crl.cnf -revoke "${name}.crt" -batch
done

openssl ca -config crl.cnf -gencrl -out crl.pem -batch
echo "    - crl.pem written ($(openssl crl -in crl.pem -noout -text | grep -c 'Serial Number:' || true) revoked)"

# Clean up CSRs, extension and serial scratch files.
rm -f ./*.csr ./*.srl ./*.ext ./crl.cnf

# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #
echo "==> Verifying device + gateway certificates against the chain"
for crt in device_001.crt device_002.crt device_003.crt gateway.crt; do
    openssl verify -CAfile ca-chain.crt "${crt}"
done

echo "==> PKI generation complete. Files in ${CERTS}:"
ls -1 "${CERTS}"
