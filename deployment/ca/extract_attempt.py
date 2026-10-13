"""Try to get the CA private key OUT of the token, three ways. Each must fail.

    deployment/ca/ca.sh extract      (prints JSON; exit 0 only if ALL were refused)

1. raw C_GetAttributeValue(CKA_PRIVATE_EXPONENT)          -> CKR_ATTRIBUTE_SENSITIVE
2. C_WrapKey with a fresh AES key (CKM_AES_KEY_WRAP_PAD) -> CKR_KEY_UNEXTRACTABLE
3. pkcs11-tool --read-object --type privkey: recorded, NOT counted -- OpenSC
   refuses private-key reads by itself ("not (yet) supported", rc 0), so it says
   nothing about the token.
Also reads back CKA_TOKEN / CKA_SENSITIVE / CKA_EXTRACTABLE / CKA_PRIVATE.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import PyKCS11 as P

LIB, LABEL, PIN = (os.environ["ZT_HSM_PKCS11_LIB"], os.environ["HSM_TOKEN_LABEL"],
                   os.environ["HSM_PIN"])
KEY = os.environ.get("ZT_EXTRACT_LABEL", "ztiot-intermediate-ca")


def main() -> int:
    lib = P.PyKCS11Lib()
    lib.load(LIB)
    slot = next(s for s in lib.getSlotList(tokenPresent=True)
                if lib.getTokenInfo(s).label.strip() == LABEL)
    se = lib.openSession(slot, P.CKF_SERIAL_SESSION | P.CKF_RW_SESSION)
    se.login(PIN)
    keys = se.findObjects([(P.CKA_CLASS, P.CKO_PRIVATE_KEY), (P.CKA_LABEL, KEY)])
    out: dict = {"objects_found": len(keys)}
    k = keys[0]
    names = ["CKA_TOKEN", "CKA_SENSITIVE", "CKA_EXTRACTABLE", "CKA_PRIVATE",
             "CKA_SIGN", "CKA_ALWAYS_SENSITIVE", "CKA_NEVER_EXTRACTABLE"]
    vals = se.getAttributeValue(k, [getattr(P, n) for n in names])
    out["attributes"] = {n: bool(v) for n, v in zip(names, vals)}
    # the RAW call: PyKCS11's getAttributeValue maps CKR_ATTRIBUTE_SENSITIVE to None
    t = P.LowLevel.ckattrlist(1)
    t[0].SetType(P.CKA_PRIVATE_EXPONENT)
    rv = se.lib.C_GetAttributeValue(se.session, k, t)
    out["get_private_exponent"] = {"rv": P.CKR.get(rv, hex(rv)),
                                   "refused": rv == P.CKR_ATTRIBUTE_SENSITIVE}
    try:
        wk = se.generateKey([(P.CKA_CLASS, P.CKO_SECRET_KEY), (P.CKA_KEY_TYPE, P.CKK_AES),
                             (P.CKA_VALUE_LEN, 32), (P.CKA_TOKEN, P.CK_FALSE),
                             (P.CKA_WRAP, P.CK_TRUE)], P.Mechanism(P.CKM_AES_KEY_GEN))
        blob = se.wrapKey(wk, k, P.Mechanism(P.CKM_AES_KEY_WRAP_PAD))
        out["wrap_key"] = {"refused": False, "wrapped_len": len(blob)}
    except P.PyKCS11Error as e:
        out["wrap_key"] = {"refused": True, "error": str(e)}
    se.logout()
    p = subprocess.run(["pkcs11-tool", "--module", LIB, "--token-label", LABEL, "--login",
                        "--pin", PIN, "--read-object", "--type", "privkey", "--label", KEY],
                       capture_output=True)
    out["pkcs11_tool_read_object"] = {
        "rc": p.returncode, "stdout_bytes": len(p.stdout),
        "stderr": p.stderr.decode(errors="replace").replace(PIN, "<pin>").strip()[-300:],
        "key_bytes_out": len(p.stdout), "counted": False}
    a = out["attributes"]
    out["all_refused"] = (out["get_private_exponent"]["refused"] and out["wrap_key"]["refused"]
                          and out["pkcs11_tool_read_object"]["key_bytes_out"] == 0
                          and a["CKA_TOKEN"] and a["CKA_SENSITIVE"] and not a["CKA_EXTRACTABLE"])
    print(json.dumps(out, indent=1))
    return 0 if out["all_refused"] else 1


if __name__ == "__main__":
    sys.exit(main())
