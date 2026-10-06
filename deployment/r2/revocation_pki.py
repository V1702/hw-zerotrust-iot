"""R2 item 2 lab PKI: the R1 lab CA, staged for the DEFAULT broker.

    python -m deployment.r2.revocation_pki /pki /bcerts

Runs ``deployment.r1.pki_init`` into /pki, then stages what the default
``mosquitto.conf`` reads into /bcerts: ca.crt, server.crt/.key (the
``broker`` SAN cert) and crl.pem -- the CRL through
``core.zerotrust.crl_stage.stage``, the same code every later publish uses.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from core.zerotrust import crl_stage
from deployment.r1 import pki_init


def main(pki: str, bcerts: str) -> None:
    p, b = Path(pki), Path(bcerts)
    pki_init.main(str(p))
    b.mkdir(parents=True, exist_ok=True)
    for src, dst in (("ca.crt", "ca.crt"), ("broker.crt", "server.crt"),
                     ("broker.key", "server.key")):
        shutil.copy(p / src, b / dst)
        (b / dst).chmod(0o644)               # the broker runs as uid 1883
    print(crl_stage.stage(p / "crl.pem", b / "crl.pem"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
