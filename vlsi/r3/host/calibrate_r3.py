"""R3 calibration of the on-die detector: benign-only, per (board serial, production bitstream).

    python -m vlsi.r3.host.calibrate_r3          # board attached, bitstreams built

Measures B0 of 200 benign ops on the PRODUCTION bitstream (UNCAL: ciphertext closed, no
stimulus), and writes the median and MAD. k1, W, n, Q are the values PRE-DECLARED in
R3_PLAN.md section 4 before any R3 data; they are copied, never fitted. Writes
vlsi/reports/r3_calibration_<prod sha16>.json and prints the config/boards.yaml entry to add
under the board's serial (the registry is edited by hand and committed BEFORE verify_r3, so
the calibration verify_r3 loads is the registered one and nothing is chosen during the run).
Tier of the numbers: MEASURED-HW. No attack data enters.
"""
from __future__ import annotations

import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

from vlsi.r3.host import hw_stages, r3_hw

K1, W, N, Q = 8, 16, 4, 3                     # pre-declared (R3_PLAN.md section 4)
N_CAL = 200


def main() -> int:
    raw = Path(hw_stages.REPO / "vlsi" / "reports" / "r3_calib_raw")
    raw.mkdir(parents=True, exist_ok=True)
    R = hw_stages.Run(raw)
    if hw_stages.find_port_safe() is None:
        print("NOT-DONE: board not enumerated")
        return 2
    hw_stages.enrolment(R)                          # helper + keys (memory only)
    R.boot(R.prod, R.helper)
    b = R.board
    assert b.status().state == "UNCAL"
    b.diag(True)                                    # capture reads need the authenticated DIAG frame
    b.set_workload(True, stim=False)
    b0, seqs, xss = [], [], []
    for _ in range(N_CAL):
        xs, vec, seq = b.capture_op()
        b0.append(vec[0])
        seqs.append(seq)
        xss.append(xs)
    sane = hw_stages.ops_sanity(xss, b0)
    if not sane["pass"]:
        # a torn or unphysical count must never become a calibration (fail closed)
        (raw / "calibration_refused.json").write_text(json.dumps({"sanity": sane, "b0": b0, "x": xss}, indent=1))
        b.close()
        print(f"REFUSED: counts fail the sanity gates {sane}")
        return 3
    med = int(statistics.median_low(b0))
    mad = max(1, int(statistics.median_low([abs(v - med) for v in b0])))
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    out = {"board_serial": hw_stages.BOARD_SERIAL, "bitstream": "vlsi/r3/build/r3_prod.bit",
           "bitstream_sha256": sha, "median": med, "mad": mad, "k1": K1, "w": W, "n": N, "q": Q,
           "n_ops": N_CAL, "op_seq_range": [min(seqs), max(seqs)], "b0": b0, "x": xss,
           "sanity": sane,
           "captured_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "tier": "MEASURED-HW", "attack_data_used": False,
           "k1_w_n_q_source": "pre-declared in R3_PLAN.md section 4 before any R3 data"}
    path = hw_stages.REPO / "vlsi" / "reports" / f"r3_calibration_{sha[:16]}.json"
    path.write_text(json.dumps(out, indent=1))
    b.close()
    print(f"wrote {path.relative_to(hw_stages.REPO)}  median {med}  MAD {mad}  "
          f"(B0 range {min(b0)}..{max(b0)})")
    print("\nadd under boards: 210292B578F2A: r3_detector: in config/boards.yaml:\n")
    print(f"      {sha}:\n        bitstream: vlsi/r3/build/r3_prod.bit\n"
          f"        calibration: {path.relative_to(hw_stages.REPO).as_posix()}\n"
          f"        evidence: >-\n          R3 on-die detector, benign-only, {N_CAL} ops on the "
          f"production bitstream (UNCAL, no stimulus); median {med}, MAD {mad}; k1/W/n/Q "
          f"pre-declared ({K1}/{W}/{N}/{Q}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
