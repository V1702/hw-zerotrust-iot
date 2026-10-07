"""Re-issue the CRL from the revocation ledger, signed THROUGH THE HSM (R2 FU4).

    python -m core.zerotrust.reissue_crl CERTS_DIR OUT_PEM [--days 30]

What ``openssl ca -gencrl`` did in ``reissue_crl.sh``, but the signature is made
by the intermediate's key INSIDE the token (PKCS#11 ``C_Sign`` through
``HSMInterface.sign_pkcs1_sha256``; ``ZT_HSM_BACKEND=pkcs11`` +
``ZT_HSM_PKCS11_LIB`` select SoftHSM), so no CA private key has to exist on disk.
``ca_signer.load_ca`` binds the token's key to ``intermediate.crt`` with a
signature self-test; it reads ``intermediate.key`` ONLY if the token does not hold
the key yet (first import), and refuses to sign if neither exists.

Contents are the ledger's: every ``R`` line of ``crl-db/index.txt``, with its
recorded revocation date and reason, numbered from ``crl-db/crlnumber`` (hex, the
NEXT number), which is then advanced durably -- exactly the openssl contract, so
the gateway's own publishes and this tool keep one number sequence.
Writes OUT_PEM durably and prints a JSON summary. The caller (reissue_crl.sh)
verifies the signature against ca-chain.crt with openssl, checks the set is
monotone, installs and stages.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

from core.zerotrust.revocation_ledger import RevocationLedger, write_durable

_REASONS = {
    "unspecified": x509.ReasonFlags.unspecified,
    "keyCompromise": x509.ReasonFlags.key_compromise,
    "CACompromise": x509.ReasonFlags.ca_compromise,
    "affiliationChanged": x509.ReasonFlags.affiliation_changed,
    "superseded": x509.ReasonFlags.superseded,
    "cessationOfOperation": x509.ReasonFlags.cessation_of_operation,
    "certificateHold": x509.ReasonFlags.certificate_hold,
}


def _hsm():
    from core.hsm.hsm_interface import HSMInterface
    hsm = HSMInterface(pkcs11_lib_path=os.environ.get("ZT_HSM_PKCS11_LIB", ""),
                       token_label=os.environ.get("HSM_TOKEN_LABEL", "ztiot-token"),
                       pin=os.environ.get("HSM_PIN", "123456"))
    hsm.connect()
    return hsm


def reissue(certs: Path, out: Path, days: int = 30, hsm=None) -> dict:
    from core.zerotrust.ca_signer import load_ca
    hsm = hsm or _hsm()
    signer = load_ca(hsm, certs / "intermediate.crt", certs / "intermediate.key",
                     certs / "ca-chain.crt")
    ledger = RevocationLedger(certs / "crl-db" / "index.txt",
                              certs / "crl-db" / "crlnumber")
    number = ledger.crlnumber()
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    b = (x509.CertificateRevocationListBuilder()
         .issuer_name(signer.cert.subject)
         .last_update(now)
         .next_update(now + datetime.timedelta(days=days))
         .add_extension(x509.CRLNumber(number), critical=False))
    revoked = ledger.revoked()
    for serial in sorted(revoked):
        e = revoked[serial]
        rb = (x509.RevokedCertificateBuilder().serial_number(serial)
              .revocation_date(ledger.revocation_time(serial)))
        reason = e.revoked_at.split(",", 1)[1] if "," in e.revoked_at else None
        if reason in _REASONS and reason != "unspecified":
            rb = rb.add_extension(x509.CRLReason(_REASONS[reason]), critical=False)
        b = b.add_revoked_certificate(rb.build())
    crl = b.sign(private_key=signer.key, algorithm=hashes.SHA256())
    pem = crl.public_bytes(serialization.Encoding.PEM)
    write_durable(out, pem)
    ledger.advance_crlnumber(number)
    return {"out": str(out), "crl_number": number, "revoked": len(revoked),
            "next_update": crl.next_update_utc.isoformat(),
            "signed_by": "HSM token key " + repr(signer.key._label),
            "hsm_backend": getattr(hsm, "backend", None),
            "key_file_present": (certs / "intermediate.key").exists()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.zerotrust.reissue_crl")
    ap.add_argument("certs")
    ap.add_argument("out")
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args(argv)
    try:
        print(json.dumps(reissue(Path(a.certs), Path(a.out), a.days)))
        return 0
    except Exception as exc:                              # noqa: BLE001 -- the shell reports it
        print(f"reissue_crl: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
