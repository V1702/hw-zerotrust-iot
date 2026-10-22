"""R3 benign false-alarm reproducibility (diagnostic, not a gate). Step 2 ran it on the former
r3_diag.bit (vlsi/reports/r3_freeze_20261022T115001Z.json); the freeze ring is now in every
build and reads only after an authenticated DIAG frame, so it runs on r3_prod.bit.

    python -m vlsi.r3.host.freeze_runs [N_RESETS=10] [MAX_S=120]

Boot -1: 200 benign UNCAL ops, to check that its B0 matches the registered
production calibration (same locked rings). Boots 0..N-1: program (= full reset), load the
REGISTERED v1 calibration unchanged, workload on (benign, no stimulus), wait for the freeze
buffer to freeze (ALARM entry or margin quarantine) or MAX_S, then read the frozen 64-op
window. Writes vlsi/reports/r3_freeze_<utc>.json. Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import statistics
import struct
import sys
import time

from vlsi.r3.host import hw_stages, r3_hw, r3_ref

CAL = hw_stages.REPO / "vlsi" / "reports" / "r3_calibration_44cc1f127cb964ae.json"
CLK_HZ = 25_000_000


def frozen_window(b) -> dict:
    fst, cnt = b.rd(r3_hw.R_FZ_STATUS), b.rd(r3_hw.R_FZ_COUNT)
    words = b.hl.read_block(r3_hw.R_FZ, 1024)
    n = min(cnt, 64)
    recs = []
    for i in range(n):
        e = (fst - n + i) & 63
        recs.append(r3_ref.freeze_record(struct.pack(">16I", *words[16 * e:16 * e + 16])))
    return {"status": fst, "frozen": bool(fst >> 31), "by_margin_q": bool(fst >> 30 & 1),
            "records_written": cnt, "window": recs}


def main(argv: list[str]) -> int:
    n_resets = int(argv[0]) if argv else 10
    max_s = float(argv[1]) if len(argv) > 1 else 120.0
    if hw_stages.find_port_safe() is None:
        print("NOT-DONE: board not enumerated")
        return 2
    diag = hw_stages.BUILD / "r3_prod.bit"
    c = json.loads(CAL.read_text())
    cal = r3_ref.Calib(**{k: int(c[k]) for k in ("median", "mad", "k1", "w", "n", "q")})
    R = hw_stages.Run(hw_stages.REPO / "vlsi" / "reports" / "r3_freeze_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    hw_stages.enrolment(R)
    out = {"tier": "MEASURED-HW, loaded dev host", "bitstream": "vlsi/r3/build/r3_prod.bit",
           "bitstream_sha256": hashlib.sha256(diag.read_bytes()).hexdigest(),
           "calibration": str(CAL.relative_to(hw_stages.REPO).as_posix()), "calib": c | {"b0": None, "x": None},
           "max_s": max_s, "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    # boot -1: does the diag build's benign B0 match the registered calibration?
    R.boot(diag, R.helper)
    b = R.board
    b.diag(True)
    b.set_workload(True, stim=False)
    b0, xss = [], []
    for _ in range(200):
        xs, vec, _seq = b.capture_op()
        b0.append(vec[0])
        xss.append(xs)
    med = statistics.median_low(b0)
    out["uncal_check"] = {"n": 200, "median": med, "mad": statistics.median_low([abs(v - med) for v in b0]),
                          "min": min(b0), "max": max(b0), "sanity": hw_stages.ops_sanity(xss, b0)}
    print("uncal check", out["uncal_check"])

    runs = []
    for i in range(n_resets):
        info = R.boot(diag, R.helper)
        b = R.board
        b.diag(True)
        ack = b.ctl(r3_ref.CTL_CALIB, cal.arg())
        st = b.wait_state("TRUSTED", 2.0)
        seq_t, cyc_t = b.rd(r3_hw.R_SEQ), b.cycles()
        b.set_workload(True, stim=False)
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < max_s and not b.rd(r3_hw.R_FZ_STATUS) >> 31:
            time.sleep(0.02)
        wall = time.perf_counter() - t0
        st = b.status()
        b.set_workload(False)
        fz = frozen_window(b)
        ts = b.timestamps()
        last = fz["window"][-1] if fz["window"] else None
        run = {"reset": i, "program_s": info["program"]["elapsed_s"], "ack_ok": ack["ack_mac_ok"],
               "seq_at_trusted": seq_t, "cyc_at_trusted": cyc_t, "wall_s": round(wall, 3),
               "state": st.state, "alarm_ts": ts["alarm"], "ops_done": b.rd(r3_hw.R_OPS), **fz}
        if fz["frozen"] and last:
            run["first_event"] = {
                "kind": "MARGIN_Q" if fz["by_margin_q"] else "ALARM",
                "op_seq": last["seq"], "ops_since_trusted": last["seq"] - seq_t,
                "cyc": last["cyc"], "t_since_reset_s": last["cyc"] / CLK_HZ,
                "t_since_trusted_s": (last["cyc"] - cyc_t) / CLK_HZ}
        runs.append(run)
        print(i, st.state, run.get("first_event"), "last", {k: last[k] for k in ("b0", "dev", "hist", "mask", "nx")} if last else None)
        (R.raw / "freeze_partial.json").write_text(json.dumps(out | {"runs": runs}, indent=1))
    R.board.close()
    out["runs"] = runs
    path = hw_stages.REPO / "vlsi" / "reports" / f"r3_freeze_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    path.write_text(json.dumps(out, indent=1))
    print("wrote", path.relative_to(hw_stages.REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
