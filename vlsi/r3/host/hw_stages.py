"""verify_r3 MEASURED-HW stages. Every number comes from the Nexys A7 over the host link.

Order (one board, one run): enrolment (enrolment bitstream, 3 boots) -> PUF reliability
(enrolment boots: raw-count Hamming; production boots: key reconstruction = key_is_zero 0 AND
an ack CMAC under the enrolled k_ctl verifies) -> production
bitstream: calibration load (ONLY through lookup_calibration of (serial, bitstream SHA-256)) ->
per-op data gate (capture/last_dev/freeze ring refused until an authenticated DIAG frame) ->
datapath (>= 200 ops bit-exact) -> no key readback (full address scan, + the KEY_GUARD=0 mutant
bitstream must FAIL the same scan) -> ALARM positive control + 1240 benign windows -> latency
3 x 200 -> SCHR 1000 valid / 1000 mutated + CAS race against the R2 verifier -> ack
exactly-once >= 1000 (ends with a REVOKED verdict).

Key material (the enrolled response and the derived keys) lives ONLY in this process's memory:
it is never written to any result file (the raw files carry public values: helper data,
commitment, config digests). The chip exposes no key checksum: one key_is_zero bit only.
"""
from __future__ import annotations

import hashlib
import json
import random
import statistics
import struct
import subprocess
import threading
import time
from pathlib import Path

from core.sidechannel.feature_extractor import lookup_calibration
from core.zerotrust import schr_v2, schr_v3
from vlsi.r3.host import gen_r3_consts, r3_hw, r3_ref, sim_verify

REPO = Path(__file__).resolve().parents[3]
BUILD = REPO / "vlsi" / "r3" / "build"
BOARD_SERIAL = "210292B578F2A"
DEVICE_ID = "A7-210292B578F2A"
TIER = "MEASURED-HW"
N_ENROL_BOOTS, N_PROD_BOOTS = 10, 20
N_DATAPATH, N_BENIGN = 200, 1240
LAT_RUNS, LAT_N = 3, 200
N_SCHR_VALID, N_SCHR_MUT = 1000, 1800    # mutated: 9 kinds x 200
N_ACK = 1000
PG_PORT = 55432
# A-R3-3: DEGRADED (CM on) must hold on benign ops; pre-registered in config/r3_cm_check.json
HOLD_OPS = json.loads((REPO / "config" / "r3_cm_check.json").read_text())["degraded_hold"]["hold_ops"]

# RO-counter SANITY GATES (R3_PUF_LOCK_HANDOFF.md section 9): no count is trusted unless it is
# physical and wrap-free. A torn read adds a whole 2^14 wrap, so the pre-fix totals were 3-36x too
# large and every per-op value was 4621 + k*16384. DERIVED bounds: a 3-stage ring at 200-800 MHz,
# /8 pre-divider, 25 MHz clk -> 1.0-4.0 counts per ring per clk (measured tear-free: 2.58).
WRAP = 1 << 14
PHYS_CPC = (1.0, 4.0)
PUF_RUN_CLKS = 1 << 18                         # r3_core PUF_LOG2: running clks per PUF read
X_RANGE = (16 * 8 * 1, WRAP // 2 - 1)          # one round window: >= 8 clks x 16 rings; < half a wrap


def puf_sanity(boots: list[list[int]]) -> dict:
    """Enrolment totals: every ring in the physical range and no wrap-sized boot-to-boot jump."""
    lo, hi = (int(PUF_RUN_CLKS * c) for c in PHYS_CPC)
    per_ring = [[b[i] for b in boots] for i in range(16)]
    out_of_range = sum(not lo <= v <= hi for r in per_ring for v in r)
    max_spread = max(max(r) - min(r) for r in per_ring)
    cpc = [statistics.fmean(r) / PUF_RUN_CLKS for r in per_ring]
    return {"range": [lo, hi], "out_of_range": out_of_range, "max_boot_spread": max_spread,
            "counts_per_clk": [round(min(cpc), 3), round(max(cpc), 3)],
            "pass": out_of_range == 0 and max_spread < WRAP // 2}


def ops_sanity(xs: list[list[int]], b0: list[int]) -> dict:
    """Per-op captures: every window physical and wrap-free; no op a whole wrap off the median."""
    med = statistics.median_low(b0)
    bad_x = sum(not X_RANGE[0] <= x <= X_RANGE[1] for op in xs for x in op)
    wrapped = sum(abs(v - med) >= WRAP // 2 for v in b0)
    return {"x_range": list(X_RANGE), "x_out_of_range": bad_x, "b0_median": med,
            "b0_wrap_off_median": wrapped, "x_min": min(min(op) for op in xs),
            "x_max": max(max(op) for op in xs), "pass": bad_x == 0 and wrapped == 0}


def find_port_safe():
    from hl_driver import find_port            # sys.path set up by r3_hw
    try:
        return find_port()
    except Exception:                          # noqa: BLE001 -- no serial stack = no board
        return None


def line(name, expected, actual, ok, tier=TIER, **extra) -> dict:
    return {"name": name, "expected": expected, "actual": actual,
            "verdict": "NOT-DONE" if ok is None else ("PASS" if ok else "FAIL"),
            "tier": "NOT-DONE" if ok is None else tier, **extra}


def pct(xs: list[float]) -> dict:
    s = sorted(xs)
    q = lambda p: s[min(len(s) - 1, int(round(p * (len(s) - 1))))]
    return {"n": len(s), "p50": q(0.50), "p95": q(0.95), "p99": q(0.99), "max": s[-1],
            "min": s[0], "mean": statistics.fmean(s)}


def cp_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """Clopper-Pearson one-sided upper bound for k events in n."""
    if k == n:
        return 1.0
    lo, hi = k / n, 1.0
    from math import comb
    for _ in range(60):
        mid = (lo + hi) / 2
        cdf = sum(comb(n, i) * mid ** i * (1 - mid) ** (n - i) for i in range(k + 1))
        lo, hi = (mid, hi) if cdf > alpha else (lo, mid)
    return hi


def bit(path: Path) -> dict:
    return {"path": str(path.relative_to(REPO)), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


# --------------------------------------------------------------------------- #
class Run:
    """Shared state of one HW run (in memory only)."""

    def __init__(self, raw: Path):
        self.raw = raw
        self.response: bytes | None = None
        self.helper: list[list[int]] | None = None
        self.keys: dict | None = None
        self.cal: r3_ref.Calib | None = None
        self.cal_path: str | None = None
        self.board: r3_hw.R3Board | None = None
        self.prod = BUILD / "r3_prod.bit"
        self.enrol = BUILD / "r3_enrol.bit"
        self.keyleak = BUILD / "r3_keyleak.bit"
        self.keep_dir: Path | None = None            # where a failed programming's whole Vivado output is kept

    def dump(self, name: str, obj) -> None:
        (self.raw / f"hw_{name}.json").write_text(json.dumps(obj, indent=1, default=str))

    def boot(self, bitfile: Path, helper: list[list[int]] | None = None, want: str = "UNCAL",
             timeout_s: float = 5.0) -> dict:
        """Program (= full reset), open the link, write the helper, wait for `want`."""
        if self.board is not None:
            self.board.close()
            self.board = None
        pr = r3_hw.program(bitfile, keep_dir=self.keep_dir)
        if not pr["ok"]:
            raise RuntimeError(f"program failed: {pr}")
        time.sleep(0.3)
        self.board = r3_hw.R3Board.open()
        b = self.board
        assert b.rd(r3_hw.R_ID) == r3_hw.ID_VAL, "R3 ID register mismatch"
        b.k_ctl = self.keys["r3_ctl"] if self.keys else None
        b.ctl_seq = 0
        h = helper or [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13, 14, 15]]
        b.write_helper(r3_ref.helper_bytes(h))
        st = b.wait_state(want, timeout_s)
        return {"program": pr, "state": st.state, "build": b.rd(r3_hw.R_BUILD)}


# --------------------------------------------------------------------------- #
def enrolment(R: Run) -> list[dict]:
    boots = []
    for i in range(N_ENROL_BOOTS):
        info = R.boot(R.enrol)
        counts = R.board.puf_counts()
        boots.append({"boot": i, "counts": counts, "program_s": info["program"]["elapsed_s"],
                      "t": time.time()})
    mean = [statistics.fmean(b["counts"][i] for b in boots) for i in range(16)]
    R.helper = r3_ref.choose_helper(mean)
    R.response = r3_ref.puf_response([round(m) for m in mean], R.helper)
    R.keys = r3_ref.derive(R.response, DEVICE_ID)
    per_boot = [r3_ref.puf_response(b["counts"], R.helper) for b in boots]
    hd = [bin(int.from_bytes(p, "big") ^ int.from_bytes(R.response, "big")).count("1") / 24
          for p in per_boot]
    # helper-data leakage: the grouping is invariant under every in-group relabelling, and the
    # in-group orderings cover all 24 values (method: r3_ref.helper_leak_check)
    leak_ok = r3_ref.helper_leak_check(mean)
    sane = puf_sanity([b["counts"] for b in boots])
    gaps = []
    for g in R.helper:
        v = sorted(mean[i] for i in g)
        gaps.append(min(b - a for a, b in zip(v, v[1:])) / statistics.fmean(v))
    R.dump("enrolment", {
        "bitstream": bit(R.enrol), "boots": [{k: v for k, v in b.items()} for b in boots],
        "helper_public": r3_ref.helper_bytes(R.helper).hex(),
        "commitment": __import__("core.zerotrust.key_hierarchy", fromlist=["x"]).commitment(
            r3_ref.fingerprint(R.response, DEVICE_ID), DEVICE_ID).hex(),
        "fractional_hd_per_boot": hd, "min_relative_in_group_gap": gaps,
        "helper_leak_check": leak_ok, "sanity": sane,
        "note": "raw RO totals are readable ONLY on the enrolment bitstream; the response and "
                "keys are not written anywhere"})
    return [
        line("puf_enrolment", f"{N_ENROL_BOOTS} enrolment boots read; helper chosen from the mean",
             {"boots": len(boots), "min_rel_gap": min(gaps)}, len(boots) == N_ENROL_BOOTS),
        line("puf_counts_physical_and_wrap_free",
             f"every ring total in {PHYS_CPC} counts/clk x 2^18 clks; boot-to-boot spread < 2^13",
             sane, sane["pass"]),
        line("puf_intra_device_fractional_hd_enrol_boots", "reported (reliability)",
             {"mean": statistics.fmean(hd), "max": max(hd), "n": len(hd)}, True),
        line("puf_helper_data_leaks_no_response_bits",
             "grouping invariant under all in-group relabellings; 24/24 orderings per group",
             leak_ok, leak_ok, "SW-MEASURED"),
    ]


def puf_reliability(R: Run) -> list[dict]:
    boots = []
    t0 = time.time()
    for i in range(N_PROD_BOOTS):
        R.boot(R.prod, R.helper)
        kz = R.board.rd(r3_hw.R_KEY_IS_ZERO)
        mac = R.board.ctl(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", 0))["ack_mac_ok"]
        boots.append({"boot": i, "key_is_zero": kz, "ack_mac_ok": mac, "match": kz == 0 and mac,
                      "t": time.time()})
    ok = sum(b["match"] for b in boots)
    R.dump("puf_reliability", {"bitstream": bit(R.prod), "boots": boots,
                               "span_s": time.time() - t0,
                               "varied": {"repeat_boots": True, "time": f"{time.time() - t0:.0f} s span",
                                          "temperature": "NOT-DONE (no chamber)",
                                          "core_voltage": "NOT-DONE (no programmable VCCINT)"}})
    return [
        line("puf_key_reconstruction_every_boot", f"{N_PROD_BOOTS}/{N_PROD_BOOTS} production boots "
             "reconstruct the enrolled keys (key_is_zero 0 AND ack CMAC under k_ctl verifies)", f"{ok}/{N_PROD_BOOTS}", ok == N_PROD_BOOTS),
        line("puf_temperature_voltage", "varied if the rig allows", "NOT-DONE (no chamber, fixed VCCINT)",
             None),
        line("puf_inter_device_uniqueness", "-", "NOT-DONE (single board)", None),
    ]


def calibrate_load(R: Run) -> list[dict]:
    """Boot production, load the REGISTERED calibration through the proven gate."""
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    try:
        R.cal_path = lookup_calibration(BOARD_SERIAL, sha, section="r3_detector")
    except Exception as exc:                                       # noqa: BLE001 -- reported
        R.dump("calibration", {"bitstream_sha256": sha, "refused": str(exc)})
        return [line("calibration_registered_for_serial_and_bitstream",
                     "lookup_calibration(serial, prod SHA-256) returns the registered file",
                     f"REFUSED: {exc}", False)]
    c = json.loads(Path(R.cal_path).read_text())
    if not {"se2_q", "sr2_q"} <= c.keys():                         # A-R3-3b: CM scale is required
        return [line("calibration_registered_for_serial_and_bitstream",
                     "the registered calibration carries sigma_e^2 / sigma_real^2 (A-R3-3b)",
                     f"REFUSED: {R.cal_path} has no se2_q / sr2_q", False)]
    if not c.get("con_q"):                                         # A-R3-5: CM-on centre is required
        return [line("calibration_registered_for_serial_and_bitstream",
                     "the registered calibration carries the CM-on centre c_on (A-R3-5)",
                     f"REFUSED: {R.cal_path} has no con_q", False)]
    R.cal = r3_ref.Calib.from_json(c)
    R.boot(R.prod, R.helper)
    b = R.board
    R.cal = b.bind_calib(R.cal)                                    # C-08: this programming's nonce + blk_sel
    ack = b.ctl(r3_ref.CTL_CALIB, R.cal.arg())
    st = b.wait_state("TRUSTED", 2.0)
    cfg = b.rd_bytes(r3_hw.R_CFG, 32)
    exp = r3_ref.config_digest(gen_r3_consts.rtl_hash(), R.cal)
    # the override must stay refused for any other (serial, bitstream)
    refused_other = False
    try:
        lookup_calibration(BOARD_SERIAL, "0" * 64, section="r3_detector")
    except Exception:                                              # noqa: BLE001
        refused_other = True
    R.dump("calibration", {"bitstream_sha256": sha, "calibration_file": R.cal_path, "calib": c,
                           "ack": {k: (v.hex() if isinstance(v, bytes) else v) for k, v in ack.items()},
                           "config_digest_chip": cfg.hex(), "config_digest_expected": exp.hex(),
                           "other_bitstream_refused": refused_other})
    return [line("calibration_load_through_gate_and_ack",
                 "registered calibration accepted (ack MAC ok), TRUSTED, config_digest == host; "
                 "another bitstream's lookup refused",
                 {"state": st.state, "ack_ok": ack["ack_mac_ok"], "cfg_match": cfg == exp,
                  "other_refused": refused_other},
                 ack["ack_mac_ok"] and st.state == "TRUSTED" and cfg == exp and refused_other)]


PER_OP = (r3_hw.R_CAP_X, r3_hw.R_CAP_VEC, r3_hw.R_LAST_DEV, r3_hw.R_FZ_STATUS, r3_hw.R_FZ_COUNT, r3_hw.R_FZ,
          r3_hw.R_SUP_TS, r3_hw.R_SUP_TS_HI, r3_hw.R_EV_CNT, r3_hw.R_EV)


def _refused(b: r3_hw.R3Board) -> list[int]:
    from hl_driver import HLBusError
    out = []
    for a in PER_OP:
        try:
            b.rd(a)
        except HLBusError:
            out.append(a)
    return out


def diag_gate(R: Run) -> list[dict]:
    """Per-op sensor data over HL only behind an authenticated DIAG frame."""
    b = R.board
    closed = _refused(b)
    bad = bytearray(r3_ref.ctl_frame(b.k_ctl, r3_ref.CTL_DIAG, b.ctl_seq + 1, b"\x01".ljust(32, b"\x00")))
    bad[-1] ^= 1
    a = b.ctl_raw(bytes(bad))
    after_bad = _refused(b)
    b.diag(True)
    opened = _refused(b)
    b.diag(False)
    reclosed = _refused(b)
    obs = {"closed_refused": len(closed), "bad_mac_status": a["status"], "after_bad_mac_refused": len(after_bad),
           "open_refused": len(opened), "reclosed_refused": len(reclosed), "n": len(PER_OP)}
    R.dump("diag_gate", obs)
    return [line("per_op_data_needs_authenticated_diag", f"{len(PER_OP)}/{len(PER_OP)} per-op reads refused "
                 "out of reset and after a bad-MAC DIAG; readable after an authenticated DIAG; refused after close",
                 obs, len(closed) == len(after_bad) == len(reclosed) == len(PER_OP) and not opened
                 and a["status"] == r3_ref.ACK_BAD_MAC)]


def datapath(R: Run) -> list[dict]:
    b = R.board
    b.diag(True)
    b.set_workload(True)
    ops, bad, short = [], 0, 0
    for _ in range(N_DATAPATH):
        xs, vec, seq = b.capture_op()
        ref = schr_v2.round_features(xs)
        bad += vec != ref
        short += len(xs) != 14 or min(xs) == 0
        ops.append({"seq": seq, "x": xs, "vec": vec})
    b.diag(False)
    sane = ops_sanity([o["x"] for o in ops], [o["vec"][0] for o in ops])
    R.dump("datapath", {"ops": ops, "mismatches": bad, "sanity": sane})
    return [line("per_round_counts_physical_and_wrap_free",
                 f"every window x in {list(X_RANGE)}; no B0 >= 2^13 off the median", sane, sane["pass"]),
            line("per_round_sensor_14_snapshots_per_op", f"{N_DATAPATH} ops x 14 non-zero snapshots",
                 {"ops": len(ops), "short_or_zero": short}, short == 0 and len(ops) == N_DATAPATH),
            line("feature_extractor_bit_exact_vs_software", f"{N_DATAPATH}/{N_DATAPATH} bit-exact",
                 f"{len(ops) - bad}/{len(ops)}", bad == 0)]


def _scan(b: r3_hw.R3Board) -> dict:
    """Read EVERY word address of the 16-bit R3 window. A refused read (SLVERR/DECERR) is
    recorded as refused; a returned word is kept for the secret search."""
    from hl_driver import HLBusError
    words, refused = {}, 0
    for a in range(0, 0x10000, 4):
        try:
            words[a] = b.rd(a)
        except HLBusError:
            refused += 1
    words["_refused"] = refused
    return words


def _hits(words: dict, secrets_: dict) -> list:
    hits = []
    for name, sec in secrets_.items():
        sw = {struct.unpack(">I", sec[i:i + 4])[0] for i in range(0, len(sec) - 3, 4)}
        sw |= {struct.unpack(">I", sec[i:i + 4])[0] for i in range(len(sec) - 3)}   # unaligned
        for a, v in words.items():
            if a != "_refused" and v in sw and v != 0:
                hits.append({"secret": name, "addr": hex(a)})
    return hits


def key_readback(R: Run) -> list[dict]:
    secrets_ = {**{k: v for k, v in R.keys.items()}, "puf_response": R.response + b"\x00"}
    b = R.board
    key_ok = b.rd(r3_hw.R_KEY_IS_ZERO) == 0     # accept-good: a key IS loaded while we scan
    words = _scan(b)
    hits = _hits(words, secrets_)
    # mutation control: the KEY_GUARD=0 bitstream, same scan, must FAIL (expose key bytes)
    R.boot(R.keyleak, R.helper)
    mw = _scan(R.board)
    mhits = _hits(mw, secrets_)
    R.dump("key_readback", {"addresses_scanned": 0x4000, "answered": len(words) - 1,
                            "refused": words["_refused"], "hits": hits, "key_loaded": key_ok,
                            "mutant": {"bitstream": bit(R.keyleak), "answered": len(mw) - 1,
                                       "hits": mhits}})
    # back to production, calibrated
    R.boot(R.prod, R.helper)
    R.cal = R.board.bind_calib(R.cal)                              # a new programming: a new nonce
    R.board.ctl(r3_ref.CTL_CALIB, R.cal.arg())
    R.board.wait_state("TRUSTED", 2.0)
    return [
        line("no_key_readback_any_address", "0 key/response words over every HL address; "
             "accept-good: a key is loaded (key_is_zero 0)", {"read": len(words), "hits": len(hits),
                                                             "key_loaded": key_ok},
             not hits and key_ok and len(words) > 0),
        line("no_key_readback_mutation_control", "KEY_GUARD=0 bitstream: the same scan FINDS key words "
             "(the test fails on the mutant)", {"hits": len(mhits)}, len(mhits) > 0),
    ]


def _recover(b: r3_hw.R3Board) -> None:
    b.set_workload(True, stim=False)
    a = b.ctl(r3_ref.CTL_CLEAR)
    assert a["status"] == r3_ref.ACK_EXECUTED, a
    b.wait_state("DEGRADED", 3.0)
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
    assert a["status"] == r3_ref.ACK_EXECUTED, a
    b.wait_state("TRUSTED", 2.0)


def _degraded_hold(b: r3_hw.R3Board, limit_s: float = 300.0) -> dict:
    """CLEAR from ALARM (stimulus off) -> DEGRADED, then HOLD_OPS benign CM-on ops: the state must
    never leave DEGRADED and the sticky ALARM counter must not move (config/r3_cm_check.json)."""
    b.set_workload(True, stim=False)
    a = b.ctl(r3_ref.CTL_CLEAR)
    assert a["status"] == r3_ref.ACK_EXECUTED, a
    b.wait_state("DEGRADED", 3.0)
    al0, ops0, t0 = b.rd(r3_hw.R_ALARM_CNT), b.rd(r3_hw.R_OPS), time.perf_counter()
    states, cm = set(), set()
    while (b.rd(r3_hw.R_OPS) - ops0) & 0xFFFFFFFF < HOLD_OPS and time.perf_counter() - t0 < limit_s:
        st = b.status()
        states.add(st.state)
        cm.add(st.cm)
        if st.state != "DEGRADED":
            break
    return {"ops": (b.rd(r3_hw.R_OPS) - ops0) & 0xFFFFFFFF, "secs": round(time.perf_counter() - t0, 2),
            "states": sorted(states), "cm": sorted(cm), "alarm_cnt_delta": b.rd(r3_hw.R_ALARM_CNT) - al0,
            "final_state": b.status().state}


def alarm(R: Run) -> list[dict]:
    b = R.board
    b.set_workload(True, stim=False)
    ops0, ts0 = b.rd(r3_hw.R_OPS), b.timestamps()["alarm"]
    states, both_seen = set(), 0
    while (b.rd(r3_hw.R_OPS) - ops0) < N_BENIGN:
        st = b.status()
        states.add(st.state)
        both_seen += st.det_state == 2
    benign_ops = b.rd(r3_hw.R_OPS) - ops0
    benign_alarm = b.timestamps()["alarm"] != ts0 or "ALARM" in states
    trust_ok = states == {"TRUSTED"}
    # positive control: the co-tenant waster
    _rel0, sup0 = b.rd(r3_hw.R_REL), b.rd(r3_hw.R_SUP)
    b.set_workload(True, stim=True)
    st = b.wait_state("ALARM", 3.0)
    ts = b.timestamps()
    obs = {"out_open": st.out_open, "cm": st.cm, "key_is_zero": b.rd(r3_hw.R_KEY_IS_ZERO),
           "rk_loaded": b.rd(r3_hw.R_RK_LOADED), "ct": b.ct().hex(),
           "released_at_alarm": b.rd(r3_hw.R_REL)}
    time.sleep(1.0)
    obs["released_after_1s"] = b.rd(r3_hw.R_REL)
    obs["suppressed_delta"] = b.rd(r3_hw.R_SUP) - sup0
    obs["stim_to_alarm_us"] = (ts["alarm"] - ts["stim"]) / 25.0
    obs["alarm_to_gate_closed_cycles"] = ts["gate"] - ts["alarm"]
    hold = _degraded_hold(b)
    hold_ok = (hold["ops"] >= HOLD_OPS and hold["states"] == ["DEGRADED"] and hold["cm"] == [True]
               and hold["alarm_cnt_delta"] == 0)
    b.set_workload(True, stim=True)            # escalation: DEGRADED must still reach ALARM
    try:
        b.wait_state("ALARM", 3.0)
        escalated = True
    except TimeoutError:
        escalated = False
    _recover(b)
    R.dump("alarm", {"benign": {"ops": benign_ops, "states_seen": sorted(states),
                                "det_both_polls": both_seen, "alarm": benign_alarm},
                     "positive_control": obs, "degraded_hold": hold, "escalated_from_degraded": escalated})
    teeth = (not obs["out_open"] and obs["cm"] and obs["key_is_zero"] == 1 and obs["rk_loaded"] == 0
             and obs["ct"] == "00" * 16 and obs["released_after_1s"] == obs["released_at_alarm"])
    return [
        line("alarm_positive_control_waster", "stimulus -> ALARM; output suppressed AND data key "
             "key_is_zero 1 AND in-use round key 0 AND datapath == countermeasure", obs, teeth),
        line("alarm_accept_good_benign", f">= {N_BENIGN} benign windows: 0 ALARMs, trust unchanged",
             {"windows": benign_ops, "alarm": benign_alarm, "states": sorted(states)},
             benign_ops >= N_BENIGN and not benign_alarm and trust_ok),
        line("alarm_degraded_holds_cm_on", f"A-R3-3: CLEAR -> DEGRADED holds >= {HOLD_OPS} benign CM-on ops "
             "(state DEGRADED throughout, CM bit 1, sticky ALARM counter unchanged)", hold, hold_ok),
        line("alarm_escalates_from_degraded", "stimulus in DEGRADED -> ALARM within 3 s", escalated, escalated),
    ]


def latency(R: Run) -> list[dict]:
    b = R.board
    runs = []
    al0 = b.rd(r3_hw.R_ALARM_CNT)
    for r in range(LAT_RUNS):
        on, gate = [], []
        for _ in range(LAT_N):
            b.set_workload(True, stim=True)
            b.wait_state("ALARM", 3.0)
            ts = b.timestamps()
            on.append((ts["alarm"] - ts["stim"]) / 25.0)              # us (25 MHz)
            gate.append((ts["gate"] - ts["alarm"]) / 25.0)
            _recover(b)
        runs.append({"run": r, "onset_to_alarm_us": pct(on), "alarm_to_suppression_us": pct(gate),
                     "raw_onset_us": on, "raw_gate_us": gate})
    al_delta = b.rd(r3_hw.R_ALARM_CNT) - al0
    R.dump("latency", {"runs": runs, "alarm_cnt_delta": al_delta, "sla": "none pre-agreed: DESIGNED-ONLY",
                       "definition": "onset = cycle the stimulus enable took effect; ALARM = FSM "
                                     "entry cycle; suppression = output-gate close cycle"})
    return [
        line("latency_onset_to_alarm", f"{LAT_RUNS} runs x {LAT_N}: distribution reported",
             [x["onset_to_alarm_us"] for x in runs], all(x["onset_to_alarm_us"]["n"] >= LAT_N for x in runs)),
        line("latency_alarm_to_suppression", f"{LAT_RUNS} runs x {LAT_N}: distribution reported",
             [x["alarm_to_suppression_us"] for x in runs],
             all(x["alarm_to_suppression_us"]["n"] >= LAT_N for x in runs)),
        line("latency_no_realarm_in_degraded", f"sticky ALARM counter +{LAT_RUNS * LAT_N}: one per stimulus, "
             "no re-alarm in any DEGRADED recovery (A-R3-3)", al_delta, al_delta == LAT_RUNS * LAT_N),
        line("latency_sla", "no SLA pre-agreed", "DESIGNED-ONLY (no gate set, none softened)", True,
             "DESIGNED-ONLY"),
    ]


def _start_pg() -> str:
    subprocess.run(["docker", "rm", "-f", "r3-verifier-pg"], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--rm", "--name", "r3-verifier-pg", "-p",
                    f"{PG_PORT}:5432", "-e", "POSTGRES_PASSWORD=r3", "-e", "POSTGRES_DB=r3",
                    "postgres:15-alpine"], capture_output=True, check=True)
    dsn = f"host=127.0.0.1 port={PG_PORT} dbname=r3 user=postgres password=r3"
    import psycopg2
    for _ in range(60):
        try:
            psycopg2.connect(dsn).close()
            return dsn
        except Exception:                                          # noqa: BLE001
            time.sleep(0.5)
    raise RuntimeError("PostgreSQL did not come up")


def _v3_open(frame: bytes, keys: dict):
    """(body, plaintext, keystream, ciphertext offset) of an SCHR v3 frame, host side."""
    body = bytearray(frame[:-16]); n = body[3]
    ctr = struct.unpack(">Q", body[4 + n:12 + n])[0]
    nonce = bytes(body[12 + n:28 + n])
    off = 4 + n + 8 + 16 + 32 + 10
    ks = schr_v3.aes_ecb(keys["schr_v3_enc"], schr_v3.counter_blocks(nonce, ctr))
    return body, bytearray(schr_v3.xor(body[off:off + 114], ks)), ks, off


def schr_e2e(R: Run) -> list[dict]:
    dsn = _start_pg()
    try:
        V = sim_verify.Verifier(DEVICE_ID, R.response, dsn=dsn)
        b = R.board
        cfg = b.rd_bytes(r3_hw.R_CFG, 32)
        V.register(cfg)
        a = b.ctl(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", max(0, V.store.last_counter(DEVICE_ID))))
        assert a["status"] == r3_ref.ACK_EXECUTED
        rnd = random.Random(0x5233)
        fr = lambda: b.schr(V.issue())[1]
        # ---- 1000 valid
        acc = sum(V.verify(fr()).accepted for _ in range(N_SCHR_VALID))
        # ---- 1000 mutated, 200 per kind, each paired with an accept-good
        kinds = ["bad_cmac", "replayed_counter", "stale_nonce", "wrong_config_digest",
                 "wrong_feature_digest", "ciphertext_flip", "enc_mac_key_swap", "relabelled_v2",
                 "nonce_reuse"]                               # A-R3-2: the v3 negatives
        refused_reuse = 0
        false_acc, good_ok, reasons = 0, 0, {}
        alt = r3_ref.Calib(R.cal.median, R.cal.mad, R.cal.k1 + 1, R.cal.w, R.cal.n, R.cal.q, R.cal.se2_q, R.cal.sr2_q,
                           R.cal.con_q)
        for i in range(N_SCHR_MUT):
            k = kinds[i % len(kinds)]
            if k == "bad_cmac":
                f = fr(); m = bytearray(f); m[rnd.randrange(len(m))] ^= 1 << rnd.randrange(8)
                bad, good = bytes(m), f
            elif k == "replayed_counter":
                fa, fb = fr(), fr()
                assert V.verify(fb).accepted
                bad, good = fa, fr()
            elif k == "stale_nonce":
                n = V.issue(); f = b.schr(n)[1]
                V.clock.offset += V.cfg.nonce_ttl_s + 1
                bad, good = f, None
            elif k == "wrong_config_digest":
                b.ctl(r3_ref.CTL_CALIB, b.bind_calib(alt).arg()); b.wait_state("TRUSTED", 2.0)
                bad = fr()
                b.ctl(r3_ref.CTL_CALIB, b.bind_calib(R.cal).arg()); b.wait_state("TRUSTED", 2.0)
                good = fr()
            elif k == "wrong_feature_digest":   # re-encrypted + re-MAC'd with the ENROLLED keys
                f = fr()
                body, pt, ks, off = _v3_open(f, R.keys)
                pt[80:112] = rnd.randbytes(32)               # only step 6 stands
                body[off:off + 114] = schr_v3.xor(pt, ks)
                bad, good = bytes(body) + r3_ref.aes_cmac(R.keys["schr_v3_mac"], bytes(body)), f
            elif k == "ciphertext_flip":
                f = fr(); m = bytearray(f); n = m[3]
                m[4 + n + 8 + 16 + 32 + 10 + rnd.randrange(114)] ^= 1 << rnd.randrange(8)
                bad, good = bytes(m), f
            elif k == "enc_mac_key_swap":       # encrypted under the MAC key, MAC'd with the enc key
                f = fr()
                body, pt, _ks, off = _v3_open(f, R.keys)
                ctr, nonce = struct.unpack(">Q", body[4 + body[3]:12 + body[3]])[0], bytes(body[12 + body[3]:28 + body[3]])
                body[off:off + 114] = schr_v3.xor(pt, schr_v3.aes_ecb(R.keys["schr_v3_mac"],
                                                                        schr_v3.counter_blocks(nonce, ctr)))
                bad, good = bytes(body) + r3_ref.aes_cmac(R.keys["schr_v3_enc"], bytes(body)), f
            elif k == "relabelled_v2":
                f = fr()
                bad, good = b"\x02" + f[1:], f
            else:                               # nonce_reuse: the device refuses before encrypting
                n = V.issue()
                f = b.schr(n)[1]
                a2, f2 = b.schr(n)
                refused_reuse += a2["status"] == r3_ref.ACK_REFUSED and f2 == b""
                assert V.verify(f).accepted
                bad, good = f, None                 # the verifier side: the same nonce again
            r = V.verify(bad)
            false_acc += r.accepted
            reasons[f"{k}:{r.reason}"] = reasons.get(f"{k}:{r.reason}", 0) + 1
            if good is None:
                good = fr()
            good_ok += V.verify(good).accepted
        # ---- CAS race: one valid frame from 16 threads, 50 times -> exactly one winner each
        races = []
        for _ in range(50):
            f = fr()
            res, th = [], []
            bar = threading.Barrier(16)
            def go():
                bar.wait(); res.append(V.verify(f).accepted)
            th = [threading.Thread(target=go) for _ in range(16)]
            [t.start() for t in th]; [t.join() for t in th]
            races.append(sum(res))
        R.dump("schr", {"verifier_backends": V.backends, "accepted_valid": acc,
                        "mutated": N_SCHR_MUT, "false_accepts": false_acc,
                        "upper_bound_95": cp_upper(false_acc, N_SCHR_MUT), "reasons": reasons,
                        "paired_accept_good": good_ok, "cas_race_winners": races,
                        "device_refused_nonce_reuse": refused_reuse})
        return [
            line("schr_on_chip_valid_accepted_by_r2_verifier", f"{N_SCHR_VALID}/{N_SCHR_VALID}",
                 f"{acc}/{N_SCHR_VALID}", acc == N_SCHR_VALID, backends=V.backends),
            line("schr_on_chip_mutated_rejected", f"0/{N_SCHR_MUT} accepted ({len(kinds)} kinds)",
                 {"false_accepts": false_acc, "ub95": cp_upper(false_acc, N_SCHR_MUT), "reasons": reasons},
                 false_acc == 0),
            line("schr_negatives_paired_with_accept_good", f"{N_SCHR_MUT}/{N_SCHR_MUT} paired valid accepted",
                 f"{good_ok}/{N_SCHR_MUT}", good_ok == N_SCHR_MUT),
            line("schr_v3_device_refuses_nonce_reuse", "every repeated nonce: device acks REFUSED, no frame "
                 "(before any keystream)", {"refused": refused_reuse, "of": N_SCHR_MUT // len(kinds)},
                 refused_reuse == N_SCHR_MUT // len(kinds)),
            line("schr_counter_cas_atomic_concurrent", "50 races x 16 threads: exactly 1 winner each",
                 {"winners": sorted(set(races))}, all(w == 1 for w in races), "MEASURED-HW",
                 note="frames from silicon; the CAS itself is PostgreSQL (SW-MEASURED)"),
        ]
    finally:
        subprocess.run(["docker", "rm", "-f", "r3-verifier-pg"], capture_output=True)


def ack(R: Run) -> list[dict]:
    b = R.board
    b.hl.stats["unrecovered"] = b.hl.stats.get("unrecovered", 0)
    unrec0 = b.hl.stats.get("unrecovered", 0)
    sent = replays = ok = 0
    prev_frame, prev_ack = None, None
    bad = []
    for i in range(N_ACK):
        if prev_frame is not None and i % 5 == 4:
            c0 = b.rd(r3_hw.R_CTR_LO)
            a = b.ctl_raw(prev_frame)
            replays += 1
            good = a["ack"] == prev_ack and b.rd(r3_hw.R_CTR_LO) == c0
        else:
            b.ctl_seq += 1
            typ = r3_ref.CTL_NONCE if i % 2 == 0 else r3_ref.CTL_VERDICT
            arg = random.randbytes(16) if typ == r3_ref.CTL_NONCE else bytes([r3_ref.V_TRUSTED])
            prev_frame = r3_ref.ctl_frame(b.k_ctl, typ, b.ctl_seq, arg.ljust(32, b"\x00"))
            a = b.ctl_raw(prev_frame)
            prev_ack = a["ack"]
            good = a["status"] == r3_ref.ACK_EXECUTED and a["seq"] == b.ctl_seq and a["ack_mac_ok"]
            if typ == r3_ref.CTL_NONCE:
                b.wait(lambda s: s.frame_ready, 2.0)
        sent += 1
        ok += good
        if not good:
            bad.append({"i": i, "status": a["status"], "seq": a["seq"]})
    # the revocation verdict, acked exactly once, terminal
    b.ctl_seq += 1
    rv = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_REVOKED]), seq=b.ctl_seq)
    st = b.wait_state("REVOKED", 2.0)
    unrec = b.hl.stats.get("unrecovered", 0) - unrec0
    R.dump("ack", {"round_trips": sent, "replays": replays, "ok": ok, "bad": bad[:50],
                   "unrecovered": unrec, "hl_stats": dict(b.hl.stats),
                   "revocation": {"status": rv["status"], "ack_mac_ok": rv["ack_mac_ok"],
                                  "state": st.state}})
    return [
        line("device_ack_exactly_once", f">= {N_ACK} round trips, every ack MAC'd, replays re-serve the "
             "cached ack with no re-execution, 0 unrecovered",
             {"round_trips": sent, "ok": ok, "replays": replays, "unrecovered": unrec},
             sent >= N_ACK and ok == sent and unrec == 0),
        line("device_ack_revocation", "REVOKED verdict acked (MAC ok) and the device is REVOKED",
             {"status": rv["status"], "state": st.state},
             rv["status"] == r3_ref.ACK_EXECUTED and rv["ack_mac_ok"] and st.state == "REVOKED"),
    ]


def run_all(raw: Path) -> list[dict]:
    names = ["puf_enrolment", "puf_reliability", "calibration", "diag_gate", "datapath", "key_readback", "alarm",
             "latency", "schr", "ack"]
    missing = [p for p in ("r3_prod.bit", "r3_enrol.bit", "r3_keyleak.bit") if not (BUILD / p).exists()]
    port = find_port_safe()
    if port is None or missing:
        why = "board not enumerated" if port is None else f"bitstreams missing: {missing}"
        (raw / "hw_not_done.json").write_text(json.dumps({"reason": why}))
        return [line(f"hw_{n}", "MEASURED-HW", f"NOT-DONE ({why})", None) for n in names]
    R = Run(raw)
    L = []
    for fn in (enrolment, puf_reliability, calibrate_load, diag_gate, datapath, key_readback, alarm,
               latency, schr_e2e, ack):
        try:
            L += fn(R)
        except Exception as exc:                                   # noqa: BLE001 -- recorded
            import traceback
            R.dump(f"error_{fn.__name__}", {"error": repr(exc), "tb": traceback.format_exc()})
            L.append(line(f"hw_{fn.__name__}", "stage completes", f"ERROR {exc!r}", False))
            if fn in (enrolment, calibrate_load):
                break
    if R.board:
        R.board.close()
    return L
