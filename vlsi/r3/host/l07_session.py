"""L-07 (#8) board harness (C-40, C-41): acquisition only. It writes the records of docs/prereg_r3_l07_reverify.md and judges
nothing; verdicts come from l07_analyze.py on the committed raw. Segments B1 and B2 are built (B3..B6: #111).

    python -m vlsi.r3.host.l07_session start B1|B2   # board: detached run (pid + log)
    python -m vlsi.r3.host.l07_session run B1|B2     # board: foreground (what `start` launches)
    python -m vlsi.r3.host.l07_session resume RAW    # board: after a host crash, one retry per block
    python -m vlsi.r3.host.l07_session smoke [B1|B2] # board: connect/program/record/stop/resume; SMOKE - NOT EVIDENCE

One raw .jsonl per segment, fsynced line by line; after every block a checkpoint and the raw's sha256 in RAW.sha256.jsonl.
`start` and `run` need a clean checkout at the harness-pin commit, and the pin must name the segment. Keys live in process
memory only. Every B2 block programs the board itself, so no block reads another block's boot.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

from vlsi.r3.host import drift_legs as DL
from vlsi.r3.host import r3_ref
from vlsi.r3.host import r3_session as S
from vlsi.r3.host.cm_check_c import Recorder

REPO = Path(__file__).resolve().parents[3]
REPORTS = REPO / "vlsi" / "reports"
BUILD = REPO / "vlsi" / "r3" / "build"
PIN_DOC = "docs/prereg_r3_l07_amendment_harness_pin.md"
CFG = json.loads((REPO / "config" / "r3_reverify_l07.json").read_text(encoding="utf-8"))
SMOKE_LABEL = "SMOKE - NOT EVIDENCE"
N_ENROL, N_BOOTS = 10, CFG["puf_reliability"]["n_boots"]
BUILT = ("B1", "B2")
# B2 sample sizes: the registered counts, so the judges get exactly what they ask for (the judges enforce the minimums)
BLKS, N_OPS = CFG["calibration"]["blk_sel"], CFG["calibration"]["ops_min"]
N_PROG = max(CFG["recal_programming"]["n_programmings"], CFG["nonce_distinct"]["n_programmings"])
N_PAIRS = CFG["xadc_vs_sysmon"]["n_pairs_min"]
FAIL_RULES = tuple(CFG["fail_closed"]["rules"])
# acquisition parameters (not rules): the CM-off capture of the check D v2 calibration (20 ms bursts, last 2 records of a
# ring read dropped, more than 0.1 % bad ops stops) and its fail-closed hold
BURST_S, DROP_LAST, MAX_BAD_FRAC, HOLD_S = 0.02, 2, 0.001, 1.0
MIN_SEEN = 1000      # the bad-op fraction is judged from this many ops on (the registered captures are 32768; a smoke is not)
# record contract: field -> type, checked as written (no value is compared with anything)
FIELDS = {
    "ring_lock": {"lock": dict, "routed": dict},
    "puf_enrol": {"bitstream_sha256": str, "enrolled": bool, "helper_written": bool, "key_nonzero": bool},
    "puf_reliability": {"boot": int, "bitstream_sha256": str, "key_is_zero": int, "ack_mac_ok": bool},
    "calibration": {"ops": list, "centre": float},
    "fail_closed": {"rule": str, "bitstream_sha256": str, "ack": str, "state": str, "ack_mac_ok": bool, "out_open": int,
                    "ct_released_delta": int, "cm_bit": int, "calibrated": int, "pn_lock": int, "ops": int},
    "programming": {"programming": int, "bitstream_sha256": str, "out_open_before_calib": int, "pn_lock": int,
                    "stale_calib_refused": bool, "fresh_calib_trusted": bool, "pnonce": int},   # recal_programming + nonce_distinct
    "xadc_vs_sysmon": {"pairs": list},
}
SEGMENT_RECORDS = {"B1": ("ring_lock", "puf_enrol", "puf_reliability"),
                   "B2": ("calibration", "fail_closed", "programming", "xadc_vs_sysmon")}
probe_calib = r3_ref.probe_calib


def export_sha() -> str:
    """The prod ring-loop export's hash as the L-06 build record committed it (LF endings)."""
    res = json.loads((REPO / CFG["bitstream_source"].split()[0]).read_text(encoding="utf-8"))
    return next(c for c in res["lines"] if c["name"] == "post_route_reports_committed")["actual"]["sha256"]["r3_prod_ring_loops.txt"]


def ring_export(rig) -> bytes:
    return rig.build_file("r3_prod_ring_loops.txt").replace(b"\r\n", b"\n")


def identity_problem(rig) -> str | None:
    """Checked before start and resume write or program anything."""
    try:
        if rig.serial() != CFG["board_serial"]:
            return "board serial mismatch"
        if rig.sha("prod") != CFG["bitstream_sha256"] or rig.sha("enrol") != CFG["enrol_bitstream_sha256"]:
            return "bitstream hash mismatch"
        if hashlib.sha256(ring_export(rig)).hexdigest() != export_sha():
            return "r3_prod_ring_loops.txt is not the export of the L-06 build"
    except Exception as exc:                                # noqa: BLE001 -- any doubt refuses
        return f"{type(exc).__name__}: {exc}"
    return None


class Stop(Exception):
    """A device-side failure: recorded, final, no resume."""


class Ctx:
    def __init__(self, rec: Recorder, rig, smoke: bool):
        self.rec, self.rig, self.smoke = rec, rig, smoke
        self.helper: list[list[int]] | None = None
        self.keys: dict | None = None
        self.commit: str | None = None
        self.last_nonce: int | None = None      # the nonce of the latest programming (rebuilt from the raw on resume)
        self.stale: int | None = None           # the one before it: what a stale CALIB carries
        self.block, self.attempt = None, 0

    def put(self, kind: str, **kw) -> None:
        extra = {"label": SMOKE_LABEL} if self.smoke else {}
        self.rec.append({"kind": kind, "block": self.block, "attempt": self.attempt, **kw, **extra})

    def record(self, check: str, rec: dict, **meta) -> None:
        """meta (blk_sel, the bitstream of a record that has no field for it) sits beside the record, never inside it."""
        want = FIELDS[check]
        bad = sorted(k for k in set(want) | set(rec) if k not in rec or type(rec[k]) is not want.get(k))
        if bad:
            raise Stop(f"{check}: record does not match the contract: {bad}")
        self.put("record", check=check, rec=rec, **meta)


# --------------------------------------------------------------------------- B1
def read_counts(ctx: Ctx) -> list[list[int]]:
    return [ctx.rig.boot("enrol", None, None).puf_counts() for _ in range(N_ENROL)]


def keys_from(counts: list[list[int]], helper: list[list[int]]) -> tuple[dict, str]:
    """(keys, commitment): the commitment is public and tells a re-derivation that gave another response."""
    from core.zerotrust.key_hierarchy import commitment
    from vlsi.r3.host.hw_stages import DEVICE_ID
    mean = [statistics.fmean(c[i] for c in counts) for i in range(16)]
    resp = r3_ref.puf_response([round(m) for m in mean], helper)
    return r3_ref.derive(resp, DEVICE_ID), commitment(r3_ref.fingerprint(resp, DEVICE_ID), DEVICE_ID).hex()


def b_ring_lock(ctx: Ctx) -> None:
    from vlsi.r3.host.reverify_l07 import (
        fixed_nets,
        rings_from_export,
        rings_from_lock_tcl,
    )
    tcl = (REPO / "vlsi" / "r3" / "constraints" / "r3_ro_loop.tcl").read_text(encoding="utf-8")
    export = ring_export(ctx.rig)
    ctx.put("ring_export", sha256=hashlib.sha256(export).hexdigest(), bitstream_sha256=ctx.rig.sha("prod"))
    ctx.record("ring_lock", {"lock": rings_from_lock_tcl(tcl),
                             "routed": rings_from_export(export.decode("utf-8"), fixed_nets(tcl))})


def b_enrol(ctx: Ctx, judged: bool = True) -> None:
    """The day's re-enrolment. Only B1 judges it (ruling 10): later segments keep the public values and write no record."""
    from vlsi.r3.host import r3_hw
    counts = read_counts(ctx)
    mean = [statistics.fmean(c[i] for c in counts) for i in range(16)]
    ctx.helper = r3_ref.choose_helper(mean)
    ctx.keys, ctx.commit = keys_from(counts, ctx.helper)
    hb = r3_ref.helper_bytes(ctx.helper)
    b = ctx.rig.boot("enrol", ctx.helper, ctx.keys)
    written = b.rd(r3_hw.R_HELPER_HI).to_bytes(4, "big") + b.rd(r3_hw.R_HELPER_LO).to_bytes(4, "big") == hb
    kz = b.rd(r3_hw.R_KEY_IS_ZERO)
    ctx.put("enrolment", counts=counts, helper_public=hb.hex(), commitment=ctx.commit,    # public values only
            **({} if judged else {"helper_written": written, "key_nonzero": kz == 0}))
    if judged:
        ctx.record("puf_enrol", {"bitstream_sha256": ctx.rig.sha("enrol"), "enrolled": len(counts) == N_ENROL,
                                 "helper_written": written, "key_nonzero": kz == 0})


def ensure_keys(ctx: Ctx) -> None:
    if ctx.keys is None:                  # resumed process: re-read the enrol boots under the STORED helper
        ctx.keys, got = keys_from(read_counts(ctx), ctx.helper)
        if got != ctx.commit:             # a key that cannot match would read as failed boots
            raise Stop("the re-read enrol response differs from the enrolment's commitment")


def b_boot(ctx: Ctx, i: int) -> None:
    from vlsi.r3.host import r3_hw
    ensure_keys(ctx)
    b = ctx.rig.boot("prod", ctx.helper, ctx.keys)
    kz = b.rd(r3_hw.R_KEY_IS_ZERO)
    ack = b.ctl(r3_ref.CTL_COUNTER_FLOOR, bytes(8))
    ctx.record("puf_reliability", {"boot": i, "bitstream_sha256": ctx.rig.sha("prod"), "key_is_zero": kz,
                                   "ack_mac_ok": bool(ack["ack_mac_ok"])})


# --------------------------------------------------------------------------- B2
# A device result is data or a Stop, never a host error: a host error allows a resume, which reprograms the board.
ACK = {r3_ref.ACK_EXECUTED: "EXECUTED", r3_ref.ACK_REPLAYED: "REPLAYED", r3_ref.ACK_BAD_MAC: "BAD_MAC",
       r3_ref.ACK_OUT_OF_ORDER: "OUT_OF_ORDER", r3_ref.ACK_REFUSED: "REFUSED"}


def ack_name(a: dict) -> str:
    return ACK.get(a["status"], f"UNKNOWN_{a['status']}")


def prod_boot(ctx: Ctx):
    """A fresh programming of the prod bitstream. Its nonce is written to the raw, so a resume can rebuild what the next
    programming's stale CALIB carries (ctx.stale: the previous programming's nonce)."""
    ensure_keys(ctx)
    b = ctx.rig.boot("prod", ctx.helper, ctx.keys)
    nonce = read_nonce(b)
    ctx.put("boot_nonce", pnonce=nonce)
    ctx.stale, ctx.last_nonce = ctx.last_nonce, nonce
    return b


def pn_lock(b) -> int:
    from vlsi.r3.host import r3_hw
    return b.rd(r3_hw.R_BLK) >> 3 & 1


def read_nonce(b) -> int:
    from vlsi.r3.host import r3_hw
    return b.rd(r3_hw.R_PNONCE_HI) << 32 | b.rd(r3_hw.R_PNONCE_LO)


def load_probe(ctx: Ctx, b, blk: int) -> None:
    """The probe CALIB of correction 12 for this programming: its nonce, its blk_sel. A board that will not take it cannot be
    read, which is a Stop (the device refused), not a host error."""
    try:
        cal = b.bind_calib(probe_calib(0, blk))
    except RuntimeError as exc:
        raise Stop(f"probe CALIB cannot be bound: {exc}") from exc
    a = b.ctl(r3_ref.CTL_CALIB, cal.arg())
    if a["status"] != r3_ref.ACK_EXECUTED or not a["ack_mac_ok"]:
        raise Stop(f"probe CALIB {ack_name(a)} (ack MAC ok {a['ack_mac_ok']})")
    b.wait_state("TRUSTED", 2.0)          # TimeoutError: the board did not reach its state


def window(ctx: Ctx, b) -> dict:
    try:
        return ctx.rig.window(b)
    except (RuntimeError, AssertionError) as exc:      # a frozen or non-contiguous ring is the device, not the link
        raise Stop(f"freeze ring: {exc}") from exc


def capture(ctx: Ctx, blk: int, n_ops: int, role: str) -> list[int]:
    """A fresh programming with the probe loaded, then ring bursts until n_ops ops are kept: b0_diff (the deviation word)."""
    b = prod_boot(ctx)
    load_probe(ctx, b, blk)
    try:
        b.diag(True)
    except AssertionError as exc:          # the board refused DIAG or reads it back wrong: its answer, not the link
        raise Stop(f"DIAG: {exc}") from exc
    ops, bad, n_win, first = [], 0, 0, None
    while len(ops) < n_ops:
        w = window(ctx, b)
        if w["both"] or w["margin_q"]:
            raise Stop("the detector acted under the probe (both or margin_q set)")
        n_win += 1
        first = first or {k: w[k] for k in ("b0", "dev")}
        for i in range(1, len(w["dev"]) - DROP_LAST):
            if w["ok"][i]:
                ops.append(int(w["dev"][i]))
            else:
                bad += 1
        if len(ops) + bad >= max(n_ops, MIN_SEEN) and bad / (len(ops) + bad) > MAX_BAD_FRAC:     # also ends a capture that keeps nothing
            raise Stop(f"{bad} bad ops of {len(ops) + bad}")
    if len(ops) + bad >= MIN_SEEN and bad / (len(ops) + bad) > MAX_BAD_FRAC:
        raise Stop(f"{bad} bad ops of {len(ops) + bad}")
    ops = ops[:n_ops]
    ctx.put("capture", blk_sel=blk, role=role, n=len(ops), bad=bad, windows=n_win, sample_window=first)
    return ops


def b_cal(ctx: Ctx, blk: int, n_ops: int) -> None:
    """Calibration of one block size (D-3): the centre from one capture, the judged ops from a second, fresh programming."""
    centre = float(statistics.fmean(capture(ctx, blk, n_ops, "centre")))
    ctx.put("committed_calibration", blk_sel=blk, centre=centre,       # what a later day reloads on its own nonce
            probe={k: v for k, v in dataclasses.asdict(probe_calib(0, blk)).items() if k != "pnonce"})
    ctx.record("calibration", {"ops": capture(ctx, blk, n_ops, "fresh"), "centre": centre},
               blk_sel=blk, bitstream_sha256=ctx.rig.sha("prod"))


def fc_row(ctx: Ctx, b, rule: str, ack: str, mac, rel0: int, ops0: int) -> None:
    from vlsi.r3.host import r3_hw
    st = b.status()
    ctx.record("fail_closed", {
        "rule": rule, "bitstream_sha256": ctx.rig.sha("prod"), "ack": ack, "state": st.state, "ack_mac_ok": bool(mac),
        "out_open": int(st.out_open), "ct_released_delta": (b.rd(r3_hw.R_REL) - rel0) & 0xFFFFFFFF,
        "cm_bit": int(st.cm), "calibrated": int(st.calibrated), "pn_lock": pn_lock(b),
        "ops": (b.rd(r3_hw.R_OPS) - ops0) & 0xFFFFFFFF})


def b_fc_uncal(ctx: Ctx) -> None:
    """A fresh programming, never calibrated: QUARANTINED, then TRUSTED must be refused with the output closed."""
    from vlsi.r3.host import r3_hw
    b = prod_boot(ctx)
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
    if a["status"] != r3_ref.ACK_EXECUTED:
        raise Stop(f"QUARANTINED verdict {ack_name(a)} on an uncalibrated board")
    b.wait_state("QUARANTINED", 2.0)
    ops0 = b.rd(r3_hw.R_OPS)
    b.set_workload(True)
    rel0 = b.rd(r3_hw.R_REL)
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
    time.sleep(HOLD_S)
    fc_row(ctx, b, "uncal_refused", ack_name(a), a["ack_mac_ok"], rel0, ops0)
    b.set_workload(False)


def b_fc_no_con(ctx: Ctx) -> None:
    """A calibration without c_on (the probe has none), TRUSTED, then DEGRADED with the workload on: the output stays closed."""
    from vlsi.r3.host import r3_hw
    b = prod_boot(ctx)
    load_probe(ctx, b, BLKS[0])
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
    try:
        b.wait_state("DEGRADED", 2.0)
    except TimeoutError:                              # a state that was not reached is what the row records
        pass
    ops0 = b.rd(r3_hw.R_OPS)
    b.set_workload(True)
    rel0 = b.rd(r3_hw.R_REL)
    time.sleep(HOLD_S)
    fc_row(ctx, b, "no_con", ack_name(a), a["ack_mac_ok"], rel0, ops0)
    b.set_workload(False)


def b_fc_unlocked(ctx: Ctx) -> None:
    """A CALIB with the nonce an unlocked board reads (0). Recorded as the board answers, with the pn_lock it reads: the
    nonce locks at the same KDF that makes the control channel usable, so a healthy board reads 1 here (the judge wants 0)."""
    from vlsi.r3.host import r3_hw
    b = prod_boot(ctx)
    a = b.ctl(r3_ref.CTL_CALIB, probe_calib(0, b.rd(r3_hw.R_BLK) & 3).arg())
    fc_row(ctx, b, "unlocked_calib_refused", ack_name(a), a["ack_mac_ok"], b.rd(r3_hw.R_REL), b.rd(r3_hw.R_OPS))


def b_prog(ctx: Ctx, i: int) -> None:
    """One programming (D-4/D-5): output closed and nonce locked before CALIB; a CALIB with the previous programming's nonce
    (same blk_sel, so only the nonce differs) refused; the fresh one trusted. The nonce is read for the nonce check."""
    blk = BLKS[i % len(BLKS)]
    b = prod_boot(ctx)
    if ctx.stale is None:                             # no earlier programming known: nothing to be stale against
        raise Stop("no previous programming's nonce in the raw")
    out_open, lock, nonce = int(b.status().out_open), pn_lock(b), ctx.last_nonce
    stale = fresh = False
    try:
        cal = b.bind_calib(probe_calib(0, blk))
    except RuntimeError:                              # nonce not locked: recorded, the judges fail it
        cal = None
    if cal is not None:
        a = b.ctl(r3_ref.CTL_CALIB, dataclasses.replace(cal, pnonce=ctx.stale or 0).arg())
        st = b.status()
        stale = a["status"] == r3_ref.ACK_REFUSED and bool(a["ack_mac_ok"]) and not st.calibrated and not st.out_open
        a = b.ctl(r3_ref.CTL_CALIB, cal.arg())
        try:
            b.wait_state("TRUSTED", 2.0)
            fresh = a["status"] == r3_ref.ACK_EXECUTED and bool(a["ack_mac_ok"])
        except TimeoutError:
            pass
    ctx.record("programming", {"programming": i, "bitstream_sha256": ctx.rig.sha("prod"), "out_open_before_calib": out_open,
                               "pn_lock": lock, "stale_calib_refused": stale, "fresh_calib_trusted": fresh, "pnonce": nonce})


def b_xadc(ctx: Ctx, n_pairs: int) -> None:
    """Paired die-temperature reads in their own window: no workload, no measurement. The sample counter is the 16-bit register
    as read (it wraps about every 0.27 s; the judge compares modulo 2^16)."""
    from vlsi.r3.host import r3_hw
    b = prod_boot(ctx)
    pairs = []
    try:
        for _ in range(n_pairs):
            t = ctx.rig.sysmon_c()                     # None = a failed read: a failed sample for the judge
            w = b.rd(r3_hw.R_XADC)
            pairs.append([(w & 0xFFF) * 503.975 / 4096 - 273.15, t, w >> 16 & 0xFFFF])    # T = code x 503.975 / 4096 - 273.15 (xadc_r3.sv)
    finally:
        ctx.rig.sysmon_close()                         # a Vivado hw_target session never stays open into a programming
    ctx.record("xadc_vs_sysmon", {"pairs": pairs}, bitstream_sha256=ctx.rig.sha("prod"))


def plan(segment: str, n_boots: int = N_BOOTS, n_prog: int = N_PROG, n_ops: int = N_OPS, n_pairs: int = N_PAIRS) -> list[tuple]:
    """(block id, function, keeps_programming): a block that keeps_programming reads the board the previous block
    programmed, so a resume needs that same boot (cycle counter not behind the checkpoint) and never reprograms."""
    if segment == "B2":
        return ([("enrol", lambda c: b_enrol(c, judged=False), False)]
                + [(f"cal_{k}", lambda c, k=k: b_cal(c, k, n_ops), False) for k in BLKS]
                + [("fc_uncal", b_fc_uncal, False), ("fc_no_con", b_fc_no_con, False), ("fc_unlocked", b_fc_unlocked, False)]
                + [(f"prog_{i:02d}", lambda c, i=i: b_prog(c, i), False) for i in range(n_prog)]
                + [("xadc", lambda c: b_xadc(c, n_pairs), False)])
    if segment != "B1":
        raise ValueError(f"segment {segment!r} is not built (only {', '.join(BUILT)})")
    return [("ring_lock", b_ring_lock, False), ("enrol", b_enrol, False)] + [
        (f"boot_{i:02d}", lambda c, i=i: b_boot(c, i), False) for i in range(n_boots)]


# --------------------------------------------------------------------------- power (docs/prereg_r3_l07_amendment_battery.md)
START_BATTERY_MIN, PAUSE_BELOW, POLL_S = 50, 25, 30
pause_sleep = time.sleep                                  # tests replace it


def _power_start_rule() -> str | None:
    ac, pct = S.power_status()
    if ac or (pct is not None and pct >= START_BATTERY_MIN):
        return None
    return f"on battery {pct if pct is not None else '?'} %: AC in, or a battery of at least {START_BATTERY_MIN} %, to start"


# the shared r3_session "ac" rule (AC for the whole session) is swapped for this one; reboot and disk stay. Not checked on resume:
# the watcher pauses instead, and a resume must never be refused for power.
L07_HOST_RULES = tuple(("power", _power_start_rule, False) if r[0] == "ac" else r for r in S.SESSION_HOST_RULES)


def session_host_problems(resume: bool = False) -> list[str]:
    return S.session_host_problems(resume=resume, rules=L07_HOST_RULES)


def power_gate(raw: Path, block: str, pause: bool = True) -> None:
    """Host-side, never a judge and never in the raw: log the power status beside the raw (RAW.power.ndjson: not *.jsonl, which the raw globs take) and, unplugged
    under PAUSE_BELOW %, wait here (same block, nothing programmed) until AC is back or the battery is. Never a STOP. A read
    that fails is logged and the run goes on (the board does not depend on it)."""
    log, paused = raw.with_name(raw.name + ".power.ndjson"), False
    while True:
        row = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "block": block}
        try:
            ac, pct = S.power_status()
            wait = pause and not ac and pct is not None and pct < PAUSE_BELOW
            row.update(ac=ac, pct=pct, paused=wait)
        except Exception as exc:                          # noqa: BLE001
            ac, pct, wait = None, None, False
            row.update(error=f"{type(exc).__name__}: {exc}", paused=False)
        with open(log, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row) + "\n")
        if not wait:
            return
        if not paused:
            print(f"PAUSED before {block}: on battery {pct} % < {PAUSE_BELOW} %. Plug in the AC adapter; resumes by itself", flush=True)
        paused = True
        pause_sleep(POLL_S)


# --------------------------------------------------------------------------- core
def hashlog(raw: Path) -> Path:
    return raw.with_name(raw.name + ".sha256.jsonl")


def seal(raw: Path, what: str, block) -> None:
    n = raw.stat().st_size
    Recorder(hashlog(raw)).append({"block": block, "what": what, "bytes": n, "sha256": S.sha_prefix(raw, n)})


def status(path: Path | None, raw: Path, line: str) -> None:
    if path is None:
        return
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M:%S')} {raw.name}: {line}; raw sha256 "
                f"{hashlib.sha256(raw.read_bytes()).hexdigest()}\n")


def run_blocks(ctx: Ctx, raw: Path, blocks: list[tuple], start: int, stat: Path | None, stop_after: str | None = None) -> int:
    for bid, fn, _ in blocks[start:]:
        power_gate(raw, bid)                       # before each block: after the previous checkpoint
        ctx.block = bid
        ctx.put("block_start")
        try:
            fn(ctx)
            cyc = ctx.rig.cycles()
        except (Stop, TimeoutError) as exc:        # the board did not answer or did not reach its state: a real sample
            ctx.put("stop", reason=f"{type(exc).__name__}: {exc}")
            seal(raw, "stop", bid)
            status(stat, raw, f"STOP in {bid}: {exc}. No resume; ask the owner")
            return 3
        except Exception as exc:                   # noqa: BLE001 -- host side: one resume per block
            ctx.put("error", reason=f"{type(exc).__name__}: {exc}")
            status(stat, raw, f"host error in {bid}: {exc}. Next: resume {raw}")
            return 4
        ctx.put("checkpoint", cycles=cyc)
        seal(raw, "checkpoint", bid)
        print(f"checkpoint {bid}", flush=True)
        if bid == stop_after:
            return 0
    ctx.block = None
    power_gate(raw, "end", pause=False)
    ctx.put("end")
    seal(raw, "end", None)
    status(stat, raw, "segment complete. Next: commit raw + .sha256.jsonl (LFS) alone, then l07_analyze")
    return 0


def start_segment(rig, raw: Path, segment: str, stamp: dict, *, smoke: bool = False, blocks=None,
                  stat: Path | None = None, stop_after: str | None = None) -> int:
    blocks = blocks or plan(segment)
    if why := identity_problem(rig):
        print("REFUSED:", why)
        return 2
    ctx = Ctx(Recorder(raw), rig, smoke)
    ctx.put("start", segment=segment, blocks=[b[0] for b in blocks], serial=rig.serial(),
            bitstream_sha256=rig.sha("prod"), script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), pid=os.getpid(), **stamp)
    seal(raw, "start", None)
    return run_blocks(ctx, raw, blocks, 0, stat, stop_after)


def resume_segment(rig, raw: Path, *, head: str, blocks=None, stat: Path | None = None) -> int:
    log = hashlog(raw)
    hl = S.read_records(log) if log.exists() else []
    if why := identity_problem(rig):
        print("REFUSED:", why)
        return 2
    if not hl or S.sha_prefix(raw, hl[-1].get("bytes", 0)) != hl[-1].get("sha256"):
        print("STOP: raw differs from its last checkpoint (or no manifest). Nothing programmed, nothing written")
        return 3
    if raw.read_bytes()[-1:] not in (b"\n", b""):      # a write torn by the crash: end its line, keep the bytes
        with open(raw, "ab") as f:
            f.write(b"\n")
    recs = S.read_records(raw)
    start = next(r for r in recs if r["kind"] == "start")
    blocks = blocks or plan(start["segment"])
    # a wrong checkout is an operator mistake, not a board event: refuse, write nothing, run from the right one
    if head != start["git_sha"] or [b[0] for b in blocks] != start["blocks"]:
        print(f"REFUSED: resume from the checkout this segment started from ({start['git_sha'][:7]})")
        return 2
    done = [r for r in recs if r["kind"] == "checkpoint"]
    nxt = len(done)
    if any(r["kind"] in ("stop", "end") for r in recs):
        print("STOP: the segment already stopped or ended")
        return 3
    ctx = Ctx(Recorder(raw), rig, bool(start.get("label")))
    ctx.attempt = 1 + max(r["attempt"] for r in recs if "attempt" in r)

    def stop(reason: str) -> int:
        ctx.put("stop", reason=reason)
        seal(raw, "stop", ctx.block)
        status(stat, raw, f"STOP on resume: {reason}")
        return 3

    if nxt >= len(blocks):
        return run_blocks(ctx, raw, blocks, nxt, stat)
    ctx.block, _, keeps = blocks[nxt]
    if any(r["kind"] == "resumed" and r["block"] == ctx.block for r in recs):
        return stop(f"{ctx.block} was resumed once already: one retry per block")
    if keeps:
        try:
            now = rig.cycles()
        except Exception as exc:                        # noqa: BLE001
            return stop(f"cannot read the live boot: {type(exc).__name__}: {exc}")
        if not done or now is None or now < done[-1]["cycles"]:
            return stop("cycle counter behind the checkpoint: reprogrammed or power lost (never reprogram to recover)")
    enrol = [r for r in recs if r["kind"] == "enrolment" and any(c["block"] == "enrol" and c["attempt"] == r["attempt"] for c in done)]
    if enrol:
        ctx.helper = r3_ref.helper_from_bytes(bytes.fromhex(enrol[-1]["helper_public"]))
        ctx.commit = enrol[-1]["commitment"]
    seen = [r for r in recs if r["kind"] == "boot_nonce" and any(c["block"] == r["block"] and c["attempt"] == r["attempt"] for c in done)]
    ctx.last_nonce = seen[-1]["pnonce"] if seen else None      # the next programming's stale CALIB carries this one
    ctx.put("abandoned_partial")
    ctx.put("resumed")
    return run_blocks(ctx, raw, blocks, nxt, stat)


# --------------------------------------------------------------------------- hardware (board only)
class Rig:
    def __init__(self, workdir: Path):
        from vlsi.r3.host import hw_stages
        workdir.mkdir(parents=True, exist_ok=True)
        self.R = hw_stages.Run(workdir)
        self.R.keep_dir = workdir / "vivado_fail"      # programming runs with -nolog: a failure's output is kept here
        self.sm, self.sm_fails = None, 0

    def serial(self) -> str:
        return S.HwIO.__new__(S.HwIO).serial()

    def sha(self, variant: str) -> str:
        return hashlib.sha256((BUILD / f"r3_{variant}.bit").read_bytes()).hexdigest()

    def build_file(self, name: str) -> bytes:
        return (BUILD / name).read_bytes()

    def boot(self, variant: str, helper, keys):
        """Program, open the link, write the helper, wait for UNCAL (hw_stages.Run.boot)."""
        self.sysmon_close()
        self.sm_fails = 0
        self.R.keys = keys
        self.R.boot(BUILD / f"r3_{variant}.bit", helper)
        return self.R.board

    def window(self, b) -> dict:
        """One workload burst and the freeze ring it leaves (cm_check_d.burst): no host traffic while ops run."""
        from vlsi.r3.host import cm_check_d
        return cm_check_d.burst(b, BURST_S)

    def sysmon_c(self) -> float | None:
        """hw_sysmon die temperature (degC) over JTAG, or None for a failed read (a failed sample: the judge fails it).
        A failed read drops the session; the next read opens a new one."""
        if self.sm_fails >= 3:                          # a broken JTAG session: no more Vivado launches, the rest are failed samples
            return None
        try:
            if self.sm is None:
                from vlsi.r3.host.regime_char import Sysmon
                self.sm = Sysmon()
            t = float(self.sm.read()[1])
            self.sm_fails = 0
            return t
        except Exception:                               # noqa: BLE001
            self.sm_fails += 1
            self.sysmon_close()
            return None

    def sysmon_close(self) -> None:
        sm, self.sm = self.sm, None
        if sm is not None:
            try:
                sm.close()
            except Exception:                           # noqa: BLE001 -- a dead session must not mask the block's own outcome
                pass

    def cycles(self) -> int | None:
        """None before the first boot (ring_lock). shortcut: no attach to a live boot, add it with the first segment
        that has a keeps_programming block."""
        return None if self.R.board is None else self.R.board.cycles()

    def close(self) -> None:
        self.sysmon_close()
        if self.R.board is not None:
            self.R.board.close()


def pin_covers(text: str, segment: str) -> bool:
    """The pin's `Segment` row names the segment: a pin for B1 alone does not pin B2 (correction 14)."""
    return any(re.match(r"\|\s*Segment\s*\|", ln) and re.search(rf"\b{segment}\b", ln) for ln in text.splitlines())


def pin_problems(segment: str) -> list[str]:
    try:
        if not (REPO / PIN_DOC).exists():
            return [f"no harness pin ({PIN_DOC}): no judged data before it"]
        pin = S.V._git("log", "-1", "--format=%H", "--", PIN_DOC)
        head = S.V._git("rev-parse", "HEAD")
        why = [] if head == pin else [f"HEAD {head[:7]} is not the harness-pin commit {pin[:7]}"]
        if not pin_covers((REPO / PIN_DOC).read_text(encoding="utf-8"), segment):
            why.append(f"{PIN_DOC} does not pin segment {segment}")
        if S.V._git("status", "--porcelain", "--untracked-files=no"):
            why.append("tracked files changed in the run checkout")
        return why
    except Exception as exc:                            # noqa: BLE001 -- any doubt refuses
        return [f"checkout: {type(exc).__name__}: {exc}"]


def smoke(rig_cls, out: Path, stamp: dict, segment: str = "B1") -> int:
    """B1: enrol, two boots, a deliberate stop after the first, resume. B2: the same shape at a few ops, two programmings and
    four pairs, stopped after the fail-closed blocks. Fields and types only; nothing is judged."""
    if REPO / "results" in out.resolve().parents or REPORTS in out.resolve().parents:
        print("REFUSED: smoke output must be outside results/ and vlsi/reports/")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    raw = out / f"SMOKE_NOT_EVIDENCE_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    blocks, stop = (plan("B1", n_boots=2), "boot_00") if segment == "B1" else (plan(segment, n_prog=2, n_ops=128, n_pairs=4), "fc_unlocked")
    rig = rig_cls(out / "work")
    try:
        rc = start_segment(rig, raw, segment, stamp, smoke=True, blocks=blocks, stop_after=stop)
    finally:
        rig.close()
    if rc:
        return rc
    rig = rig_cls(out / "work")                          # a fresh process state: keys gone, helper from the raw
    try:
        rc = resume_segment(rig, raw, head=stamp["git_sha"], blocks=blocks)
    finally:
        rig.close()
    print(f"{SMOKE_LABEL}: rc {rc}, records in {raw}")
    return rc


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd not in ("start", "run", "resume", "smoke") or len(argv) != 2 and not (cmd == "smoke" and len(argv) == 1):
        print(__doc__)
        return 2
    seg = argv[1] if len(argv) > 1 else "B1"
    if cmd in ("start", "run", "smoke") and seg not in BUILT:
        print(f"REFUSED: segment {seg!r} is not built (only {', '.join(BUILT)})")
        return 2
    if cmd in ("start", "run"):
        if why := pin_problems(seg):
            print("REFUSED:", "; ".join(why))
            return 2
    why = DL.host_problems(DL.host_facts()) + session_host_problems(resume=cmd == "resume")
    if why or not S.keep_awake():
        print("REFUSED: host pre-flight:", "; ".join(why) or "cannot keep the host awake")
        return 2
    if cmd in ("start", "run") and not os.environ.get("ZT_BATCH_NONCE"):
        print("REFUSED: ZT_BATCH_NONCE is not set")
        return 2
    if cmd == "start":                                   # detached: survives the terminal and the agent session
        log = REPORTS / f"r3_l07_{argv[1]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
        p = subprocess.Popen([sys.executable, "-m", "vlsi.r3.host.l07_session", "run", argv[1]], cwd=REPO,
                             stdout=open(log, "a"),   # noqa: SIM115 -- the child keeps it
                             stderr=subprocess.STDOUT, creationflags=flags,
                             start_new_session=sys.platform != "win32")
        print(json.dumps({"pid": p.pid, "log": str(log)}))
        return 0
    head = S.V._git("rev-parse", "HEAD")
    stat = REPO.parent / "L07_STATUS.md"
    with S.single_instance():
        if cmd == "smoke":
            return smoke(Rig, REPO.parent / "L07_smoke", {"git_sha": head, "batch_nonce": "smoke"}, seg)
        if cmd == "resume":
            raw, rig = Path(argv[1]).resolve(), Rig(REPORTS / "r3_l07_raw")
            try:
                return resume_segment(rig, raw, head=head, stat=stat)
            finally:
                rig.close()
        sha16 = CFG["bitstream_sha256"][:16]
        if old := sorted(REPORTS.glob(f"r3_l07_{argv[1]}_{sha16}_*.jsonl")):
            print(f"REFUSED: a {argv[1]} raw exists for this bitstream: {old[0].name} (resume it; no retry)")
            return 2
        stamp = DL.leg_stamp()
        raw = REPORTS / f"r3_l07_{argv[1]}_{sha16}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
        rig = Rig(REPORTS / "r3_l07_raw")
        try:
            return start_segment(rig, raw, argv[1], stamp, stat=stat)
        finally:
            rig.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
