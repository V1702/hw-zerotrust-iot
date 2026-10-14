"""Round 4 (E): device keys live on their OWN token; the CA token holds only the CA key.

    deployment/ca/ca.sh session-proof     (in the CA container; never prints a PIN)

Through the gateway's own providers (gateway.api.dependencies): the CA signer binds the
CA token, the KeyManager binds the device-key token; a throwaway device's session key is
provisioned (KeyManager.provision_session_key, the production call), the object lists of
BOTH tokens are read back, then the throwaway key is destroyed.
PASS = the CA token's object list is EXACTLY one private key, labelled
ztiot-intermediate-ca, before and after; the session key appeared on the device token.
Run with ZT_SESSION_HSM_TOKEN_LABEL unset on a SCRATCH CA volume (ca_proof mutation), the
key lands on the "CA" token and the check FAILS.
"""
from __future__ import annotations

import json
import os
import sys
import time

import PyKCS11 as P

CA_KEY = "ztiot-intermediate-ca"
LIB = os.environ["ZT_HSM_PKCS11_LIB"]


def objects(label: str, pin: str) -> list[dict]:
    lib = P.PyKCS11Lib()
    lib.load(LIB)
    slot = next(s for s in lib.getSlotList(tokenPresent=True)
                if lib.getTokenInfo(s).label.strip() == label)
    se = lib.openSession(slot, P.CKF_SERIAL_SESSION)
    mine = True
    try:
        se.login(pin)
    except P.PyKCS11Error as e:          # the KeyManager's live login (per application)
        if e.value != P.CKR_USER_ALREADY_LOGGED_IN:
            raise
        mine = False
    rows = []
    for o in se.findObjects([]):
        c, lab = se.getAttributeValue(o, [P.CKA_CLASS, P.CKA_LABEL])
        rows.append({"class": P.CKO.get(c, c),
                     "label": "".join(map(chr, lab)) if isinstance(lab, (list, tuple)) else str(lab)})
    if mine:
        se.logout()
    se.closeSession()
    return rows


def ca_only(rows: list[dict]) -> bool:
    priv = [r["label"] for r in rows if r["class"] == "CKO_PRIVATE_KEY"]
    others = [r for r in rows if r["class"] in ("CKO_SECRET_KEY",)]
    return priv == [CA_KEY] and not others


def main() -> int:
    ca_label, ca_pin = os.environ["HSM_TOKEN_LABEL"], os.environ["HSM_PIN"]
    s_label = os.environ.get("ZT_SESSION_HSM_TOKEN_LABEL")
    s_pin = os.environ.get("ZT_SESSION_HSM_PIN")
    from gateway.api import dependencies as deps
    km = deps.get_key_manager()
    R: dict = {"ca_token": ca_label, "device_token": s_label,
               "key_manager_token": km.hsm.token_label if hasattr(km.hsm, "token_label") else None}
    if s_label:                                      # leftovers of an interrupted proof
        stale = [r["label"] for r in objects(s_label, s_pin) if r["label"].startswith("session-e-proof-")]
        for lab in stale:
            h = km.hsm.find_key(lab)
            if h is not None:
                km.hsm.destroy_key(h)
        R["stale_proof_keys_removed"] = stale
    dev = f"e-proof-{int(time.time())}"
    R["ca_objects_before"] = objects(ca_label, ca_pin)
    km.provision_session_key(dev)
    label = km.session_label(dev)
    R["session_key_label"] = label
    R["ca_objects_with_key"] = objects(ca_label, ca_pin)
    if s_label:
        R["device_objects_with_key"] = objects(s_label, s_pin)
    h = km.hsm.find_key(label)
    if h is not None:
        km.hsm.destroy_key(h)
    R["ca_objects_after"] = objects(ca_label, ca_pin)
    if s_label:
        R["device_objects_after"] = objects(s_label, s_pin)
    R["checks"] = {
        "ca_token_exactly_one_private_key_the_ca_key": all(
            ca_only(R[k]) for k in ("ca_objects_before", "ca_objects_with_key", "ca_objects_after")),
        "session_key_on_device_token": bool(s_label) and any(
            r["label"] == label for r in R.get("device_objects_with_key", [])),
        "session_key_not_on_ca_token": not any(r["label"] == label for r in R["ca_objects_with_key"]),
    }
    R["pass"] = all(R["checks"].values())
    print(json.dumps(R, indent=1))
    return 0 if R["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
