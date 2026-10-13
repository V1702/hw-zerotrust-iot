"""MUTATION CONTROL for extract_attempt.py ONLY: put a throwaway RSA key with
CKA_SENSITIVE=false / CKA_EXTRACTABLE=true on a SCRATCH token, so the
extraction check is shown to SUCCEED when the protection is absent.

Refuses unless ZT_CA_MUTATION=1 and the token holds NO CA key (never the real token).
"""
from __future__ import annotations

import os
import sys

import PyKCS11 as P
from cryptography.hazmat.primitives.asymmetric import rsa

if os.environ.get("ZT_CA_MUTATION") != "1":
    sys.exit("mut_extractable: refused (ZT_CA_MUTATION=1 not set)")
lib = P.PyKCS11Lib()
lib.load(os.environ["ZT_HSM_PKCS11_LIB"])
slot = next(s for s in lib.getSlotList(tokenPresent=True)
            if lib.getTokenInfo(s).label.strip() == os.environ["HSM_TOKEN_LABEL"])
se = lib.openSession(slot, P.CKF_SERIAL_SESSION | P.CKF_RW_SESSION)
se.login(os.environ["HSM_PIN"])
if se.findObjects([(P.CKA_LABEL, "ztiot-intermediate-ca")]):
    sys.exit("mut_extractable: refused -- this token holds the CA key")
n = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_numbers()
b = lambda x: x.to_bytes((x.bit_length() + 7) // 8, "big")          # noqa: E731
se.createObject([(P.CKA_CLASS, P.CKO_PRIVATE_KEY), (P.CKA_KEY_TYPE, P.CKK_RSA),
                 (P.CKA_TOKEN, P.CK_TRUE), (P.CKA_LABEL, "mut-extractable"),
                 (P.CKA_PRIVATE, P.CK_TRUE), (P.CKA_SENSITIVE, P.CK_FALSE),
                 (P.CKA_EXTRACTABLE, P.CK_TRUE), (P.CKA_SIGN, P.CK_TRUE),
                 (P.CKA_MODULUS, b(n.public_numbers.n)),
                 (P.CKA_PUBLIC_EXPONENT, b(n.public_numbers.e)),
                 (P.CKA_PRIVATE_EXPONENT, b(n.d)), (P.CKA_PRIME_1, b(n.p)),
                 (P.CKA_PRIME_2, b(n.q)), (P.CKA_EXPONENT_1, b(n.dmp1)),
                 (P.CKA_EXPONENT_2, b(n.dmq1)), (P.CKA_COEFFICIENT, b(n.iqmp))])
print("mut_extractable: throwaway extractable key created on the scratch token")
