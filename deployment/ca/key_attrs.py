"""Read back (and, once, harden) the CA key's PKCS#11 attributes. Never prints a PIN.

    deployment/ca/ca.sh key-attrs            read every attribute + the token's object list
    deployment/ca/ca.sh harden-key           C_SetAttributeValue(CKA_UNWRAP=false,
                                             CKA_DECRYPT=false), then read back

The CA key signs certificates and CRLs and nothing else. It was imported with
CKA_UNWRAP=true (the import template did not clear it). harden-key clears UNWRAP
and DECRYPT IN PLACE with C_SetAttributeValue. It never re-imports: if the token
refuses (e.g. CKR_ATTRIBUTE_READ_ONLY), it reports the refusal and exits 3.
"""
from __future__ import annotations

import json
import os
import sys

import PyKCS11 as P

LIB, LABEL, PIN = (os.environ["ZT_HSM_PKCS11_LIB"], os.environ["HSM_TOKEN_LABEL"],
                   os.environ["HSM_PIN"])
KEY = os.environ.get("ZT_EXTRACT_LABEL", "ztiot-intermediate-ca")

BOOL_ATTRS = ["CKA_TOKEN", "CKA_PRIVATE", "CKA_MODIFIABLE", "CKA_SENSITIVE",
              "CKA_EXTRACTABLE", "CKA_ALWAYS_SENSITIVE", "CKA_NEVER_EXTRACTABLE",
              "CKA_SIGN", "CKA_SIGN_RECOVER", "CKA_DECRYPT", "CKA_UNWRAP", "CKA_DERIVE",
              "CKA_LOCAL", "CKA_WRAP_WITH_TRUSTED", "CKA_ALWAYS_AUTHENTICATE"]
CLASSES = {P.CKO_PRIVATE_KEY: "private_key", P.CKO_PUBLIC_KEY: "public_key",
           P.CKO_SECRET_KEY: "secret_key", P.CKO_CERTIFICATE: "certificate",
           P.CKO_DATA: "data"}


def session():
    lib = P.PyKCS11Lib()
    lib.load(LIB)
    slot = next(s for s in lib.getSlotList(tokenPresent=True)
                if lib.getTokenInfo(s).label.strip() == LABEL)
    se = lib.openSession(slot, P.CKF_SERIAL_SESSION | P.CKF_RW_SESSION)
    se.login(PIN)
    return se


def attrs(se, k) -> dict:
    out = {}
    for n in BOOL_ATTRS:
        try:
            v = se.getAttributeValue(k, [getattr(P, n)])[0]
            out[n] = None if v is None else bool(v)
        except P.PyKCS11Error as e:
            out[n] = f"error: {e}"
    lab, kt = se.getAttributeValue(k, [P.CKA_LABEL, P.CKA_KEY_TYPE])
    out["CKA_LABEL"] = "".join(map(chr, lab)) if isinstance(lab, (list, tuple)) else str(lab)
    out["CKA_KEY_TYPE"] = P.CKK.get(kt, kt)
    return out


def objects(se) -> dict:
    rows = []
    for o in se.findObjects([]):
        c, lab = se.getAttributeValue(o, [P.CKA_CLASS, P.CKA_LABEL])
        rows.append({"class": CLASSES.get(c, c),
                     "label": "".join(map(chr, lab)) if isinstance(lab, (list, tuple)) else str(lab)})
    counts: dict = {}
    for r in rows:
        counts[r["class"]] = counts.get(r["class"], 0) + 1
    return {"token": LABEL, "objects": rows, "counts": counts,
            "private_keys": counts.get("private_key", 0)}


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "read"
    se = session()
    keys = se.findObjects([(P.CKA_CLASS, P.CKO_PRIVATE_KEY), (P.CKA_LABEL, KEY)])
    out: dict = {"mode": mode, "key_label": KEY, "keys_found": len(keys)}
    if len(keys) != 1:
        out["error"] = "expected exactly one CA private key"
        print(json.dumps(out, indent=1))
        return 2
    k = keys[0]
    out["before"] = attrs(se, k)
    rc = 0
    if mode == "harden":
        try:
            se.setAttributeValue(k, [(P.CKA_UNWRAP, P.CK_FALSE), (P.CKA_DECRYPT, P.CK_FALSE)])
            out["set_attribute_value"] = {"ok": True}
        except P.PyKCS11Error as e:
            out["set_attribute_value"] = {"ok": False, "refused": str(e)}
            rc = 3
        out["after"] = attrs(se, k)
        out["unwrap_false"] = out["after"]["CKA_UNWRAP"] is False
        out["decrypt_false"] = out["after"]["CKA_DECRYPT"] is False
        out["sign_still_true"] = out["after"]["CKA_SIGN"] is True
        out["sensitive_unextractable_kept"] = (out["after"]["CKA_SENSITIVE"] is True
                                               and out["after"]["CKA_EXTRACTABLE"] is False)
    out["token_objects"] = objects(se)
    se.logout()
    print(json.dumps(out, indent=1))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
