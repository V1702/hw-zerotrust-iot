"""The RTL-SIM device profile, shared by the core bench (vlsi/r3/tb/test_core.py) and the host
side of verify_r3's sim stage. Under R3_SIM each ring advances RATES[i] counts per clock (a
MODEL), so the PUF totals are RATES[i] << PUF_LOG2 and the response is known in advance; the
host enrols the simulated device's keys before the sim runs, then issues its nonces."""
from __future__ import annotations

from vlsi.r3.host import r3_ref

DEVICE_ID = "A7-210292B578F2A"
RATES = [37, 41, 33, 45, 39, 35, 43, 31, 47, 36, 42, 34, 44, 38, 40, 32]
PUF_LOG2 = 10


def helper() -> list[list[int]]:
    return r3_ref.choose_helper([float(r) for r in RATES])


def response(puf_log2: int = PUF_LOG2) -> bytes:
    return r3_ref.puf_response([r << puf_log2 for r in RATES], helper())
