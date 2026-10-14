#!/bin/sh
# In-container dispatcher for deployment/ca/ca.sh. Never prints a PIN.
set -eu
cd /repo
cmd="${1:-}"
[ $# -gt 0 ] && shift
case "$cmd" in
  init-token)
    [ -n "${ZT_CA_SO_PIN:-}" ] || { echo "init-token: ZT_CA_SO_PIN must be given for this one call (it is never stored)" >&2; exit 2; }
    if softhsm2-util --show-slots | grep -Eq "Label:[[:space:]]+${HSM_TOKEN_LABEL}[[:space:]]*$"; then
      echo "init-token: REFUSED -- token ${HSM_TOKEN_LABEL} already exists on the volume" >&2; exit 3
    fi
    softhsm2-util --init-token --free --label "$HSM_TOKEN_LABEL" \
      --so-pin "$ZT_CA_SO_PIN" --pin "$HSM_PIN" >/dev/null
    echo "init-token: token ${HSM_TOKEN_LABEL} initialised" ;;
  import-once|selftest|sign-csr|revoke)
    exec python -m core.zerotrust.ca_cli "$cmd" "$@" ;;
  start)            # the gateway's CA-dependent start-up: bootstrap + readiness
    exec python -m gateway.startup ;;
  gateway)          # python -m gateway, handed off from the host (gateway/__main__.py)
    exec python -m gateway "$@" ;;
  reissue-crl)
    export BROKER_CRL=/broker-certs/crl.pem
    exec bash /repo/deployment/scripts/reissue_crl.sh ;;
  list-objects)
    exec pkcs11-tool --module "$ZT_HSM_PKCS11_LIB" --token-label "$HSM_TOKEN_LABEL" \
      --login --pin "$HSM_PIN" --list-objects ;;
  key-attrs)        # read back every CA-key attribute + the token's object list
    exec python /repo/deployment/ca/key_attrs.py read ;;
  harden-key)       # C_SetAttributeValue(UNWRAP=false, DECRYPT=false) in place; never re-imports
    exec python /repo/deployment/ca/key_attrs.py harden ;;
  session-proof)    # device keys on their own token; CA token = exactly the CA key
    exec python /repo/deployment/ca/session_token_proof.py ;;
  extract)          # MUST fail three ways: the key is sensitive and not extractable
    exec python /repo/deployment/ca/extract_attempt.py ;;
  mut-extractable)  # mutation control ONLY (refuses on a token holding the CA key)
    exec python /repo/deployment/ca/mut_extractable.py ;;
  *)
    echo "usage: ca.sh {init-token|import-once|selftest|start|gateway|sign-csr|revoke|reissue-crl|list-objects|key-attrs|harden-key|session-proof|extract} ..." >&2
    exit 2 ;;
esac
