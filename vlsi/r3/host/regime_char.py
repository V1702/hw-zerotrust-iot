"""R3 Phase A regime characterisation (config/r3_regime_char.json, pre-registered before any board op).

Does B0 shift between single-op and continuous workload, in CM off and CM on? 2x2 cells A (off,
single), B (off, continuous), C (on, single), D (on, continuous) + Dp (on, continuous, host reads
PAUSED: the on-chip freeze ring read after the ops). Never calibrated: CM off = UNCAL, CM on =
VERDICT QUARANTINED; one fresh boot per round (the uncalibrated QUARANTINED -> UNCAL path does not
exist). Covariates: die temperature + VCCINT over JTAG (Vivado hw_sysmon), op rate, ring stop.

    ZT_BOARD_LOCK_OWNER=<owner> python -m vlsi.r3.host.regime_char run
    python -m vlsi.r3.host.regime_char analyze <jsonl>      # re-derive the result from the raw record
    python -m vlsi.r3.host.regime_char sysmon_selftest      # Vivado pipe only, no board op

Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import queue
import random
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from vlsi.r3.host import cm_shift, hw_stages

REPO = hw_stages.REPO
CFG_PATH = REPO / "config" / "r3_regime_char.json"
CAL_PATH = REPO / "vlsi" / "reports" / "r3_rule_v2_calibration_6698a72d47d453be.json"
LOCK = Path(os.environ.get("TEMP", "/tmp")) / "ztiot_board.lock"
CELLS = {"A": (False, False), "B": (False, True), "C": (True, False), "D": (True, True), "Dp": (True, True)}
BOOT_SEED, N_BOOT = 4242, 4000
E_T_ON = 21.000289916992188          # exact dummy-round schedule mean (config/r3_cm_model.json p_t)


def op_len(t, gap: float):
    """Clks one op occupies in the continuous stream (ring-on (14+T)*8+6, plus the inter-op gap)."""
    return (14 + np.asarray(t, float)) * 8 + 6 + gap


# --------------------------------------------------------------------------- analysis (pure)
def _stats(blocks: list[dict]) -> dict:
    """(cell, round) -> [sum, n] of kept B0, and for C the length-weighted pieces."""
    st = {}
    for b in blocks:
        s = st.setdefault((b["cell"], b["round"]), {"sum": 0.0, "n": 0, "t": [], "b0": [], "cpo": []})
        s["sum"] += float(np.sum(b["b0"])); s["n"] += len(b["b0"])
        if b["cell"] == "C" and b.get("t") is not None:
            s["t"] += list(b["t"]); s["b0"] += list(b["b0"])
        if b["cell"] == "D" and b.get("cycles_per_op"):
            s["cpo"].append(b["cycles_per_op"])
    return st


def _means(st: dict, rounds) -> dict:
    m = {}
    for c in CELLS:
        S = sum(st[(c, r)]["sum"] for r in rounds if (c, r) in st)
        N = sum(st[(c, r)]["n"] for r in rounds if (c, r) in st)
        m[c] = S / N if N else float("nan")
    # size-bias of the continuous capture (cap_arm samples the op in progress, P ~ its length):
    # delta = length-weighted C mean - C mean, with the gap from D's measured cycles per op
    t = [x for r in rounds if ("C", r) in st for x in st[("C", r)]["t"]]
    b0 = [x for r in rounds if ("C", r) in st for x in st[("C", r)]["b0"]]
    cpo = [x for r in rounds if ("D", r) in st for x in st[("D", r)]["cpo"]]
    if t and len(t) == len(b0) and cpo:
        gap = float(np.mean(cpo)) - float(op_len(E_T_ON, 0.0))
        w = op_len(t, max(gap, 0.0))
        m["delta_size"] = float(np.sum(w * np.asarray(b0, float)) / np.sum(w) - np.mean(b0))
    else:
        m["delta_size"] = 0.0
    m["D_corr"] = m["D"] - m["delta_size"]
    return m


def _contrasts(m: dict, on_cell: str = "D_corr") -> dict:
    d_off, d_on = m["B"] - m["A"], m[on_cell] - m["C"]
    return {"D_off": d_off, "D_on": d_on, "DD": d_on - d_off, "Rd": m["Dp"] - m["D" if on_cell == "D" else "D_corr"],
            "delta_size": m["delta_size"]}


def _rule(c: dict, mat: float, dd_ci) -> str:
    if not abs(c["D_on"]) >= mat:
        return "NOT_REPRODUCED"
    return "COMMON" if dd_ci[0] <= 0 <= dd_ci[1] else "CM_SPECIFIC"


def _ci(vals) -> list:
    v = np.array([x for x in vals if np.isfinite(x)])
    return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] if len(v) else [float("nan")] * 2


def _ols_boot(rows, cols, rounds, rng) -> tuple[np.ndarray, np.ndarray, int]:
    X = np.array([[f(r) for f in cols] for r in rows], float)
    y = np.array([r["mean"] for r in rows], float)
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    by_r = {k: [i for i, r in enumerate(rows) if r["round"] == k] for k in rounds}
    boots, skipped = [], 0
    for _ in range(N_BOOT):
        idx = [i for k in rng.choice(rounds, size=len(rounds)) for i in by_r[k]]
        if np.linalg.matrix_rank(X[idx]) < X.shape[1]:
            skipped += 1                              # a rank-deficient resample has no unique fit
            continue
        boots.append(np.linalg.lstsq(X[idx], y[idx], rcond=None)[0])
    return beta, np.array(boots), skipped


def analyze(blocks: list[dict], cfg: dict, pc: dict | None, guards_ok: bool, cal: dict | None = None) -> dict:
    """blocks: main-run blocks {cell, round, b0, bad, t (C), cycles_per_op, temp, vcc, op_rate};
    pc: {stim_b0, d_b0} or None."""
    D = cfg["decision"]
    mat = D["materiality_counts_per_op"]
    rounds = sorted({b["round"] for b in blocks})
    rng = np.random.default_rng(BOOT_SEED)
    st = _stats(blocks)
    m = _means(st, rounds)
    con, con_raw = _contrasts(m), _contrasts(m, "D")
    con_dp = _contrasts(m, "Dp")
    bm, bc, bcdp = [], [], []
    for _ in range(N_BOOT):                            # round bootstrap: a round's cells move together
        mm = _means(st, list(rng.choice(rounds, size=len(rounds))))
        bm.append(mm); bc.append(_contrasts(mm)); bcdp.append(_contrasts(mm, "Dp"))
    cells = {}
    for c in CELLS:
        ops = np.array([x for b in blocks if b["cell"] == c for x in b["b0"]], float)
        if not len(ops):
            continue
        mbb = cm_shift.mean_ci(ops, np.random.default_rng(BOOT_SEED))
        rb = _ci([x[c] for x in bm])
        bad = sum(b.get("bad", 0) for b in blocks if b["cell"] == c)
        cells[c] = {"n_ops": int(len(ops)), "n_blocks": sum(b["cell"] == c for b in blocks), "mean": m[c],
                    "ci95_mbb": mbb["ci95"], "ci95_round": rb,
                    "ci95": mbb["ci95"] if mbb["ci95"][1] - mbb["ci95"][0] >= rb[1] - rb[0] else rb,
                    "bad": bad, "bad_frac": bad / (bad + len(ops))}
    con_ci = {k: _ci([x[k] for x in bc]) for k in con}
    rd_perturbed = bool(abs(con["Rd"]) >= D["readout_min_counts_per_op"] and not (con_ci["Rd"][0] <= 0 <= con_ci["Rd"][1]))
    outcome = _rule(con, mat, con_ci["DD"])
    outcome_dp = _rule(con_dp, mat, _ci([x["DD"] for x in bcdp]))
    pc_ok = bool(pc is not None and abs(float(np.mean(pc["stim_b0"])) - float(np.mean(pc["d_b0"])))
                 >= cfg["positive_control"]["min_counts_per_op"])
    n_rounds = cfg["order"]["rounds"]
    complete = (len(rounds) == n_rounds and all(cells.get(c, {}).get("n_blocks") == n_rounds for c in CELLS)
                and all(np.isfinite(v) for v in con.values()))
    bad_hi = [c for c, v in cells.items() if v["bad_frac"] > D["max_bad_frac"]]
    if not guards_ok or not pc_ok or not complete:
        verdict = "VOID"
    elif rd_perturbed and outcome_dp != outcome:
        verdict = "INCONCLUSIVE (readout)"
    elif bad_hi:
        verdict = f"INCONCLUSIVE (bad samples > {D['max_bad_frac']} in {bad_hi})"
    else:
        verdict = outcome

    # covariate regressions, block level, cells A-D, on the blocks that have the covariates
    rows = [{"cell": b["cell"], "round": b["round"], "mean": float(np.mean(b["b0"])), "temp": b.get("temp"),
             "vcc": b.get("vcc"), "op_rate": b.get("op_rate")} for b in blocks if b["cell"] != "Dp" and len(b["b0"])]
    if cells.get("D") and m["delta_size"]:             # D's block means carry the same sampling bias
        for r in rows:
            if r["cell"] == "D":
                r["mean"] -= m["delta_size"]
    reg = {}
    env = [r for r in rows if r["temp"] is not None and r["vcc"] is not None]
    if len(env) >= 12:
        t0 = np.mean([r["temp"] for r in env]); v0 = np.mean([r["vcc"] for r in env])
        cols = [lambda r: 1.0, lambda r: float(CELLS[r["cell"]][1]), lambda r: float(CELLS[r["cell"]][0]),
                lambda r: float(CELLS[r["cell"]][0] and CELLS[r["cell"]][1]),
                lambda r: r["temp"] - t0, lambda r: r["vcc"] - v0]
        names = ["intercept", "cont", "cm", "cont_x_cm", "temp_c", "vccint_v"]
        beta, boots, skipped = _ols_boot(env, cols, sorted({r["round"] for r in env}), rng)
        coef = {n: {"value": float(beta[i]), "ci95": _ci(boots[:, i]) if len(boots) else [float("nan")] * 2}
                for i, n in enumerate(names)}
        span_t, span_v = float(np.ptp([r["temp"] for r in env])), float(np.ptp([r["vcc"] for r in env]))
        tr = lambda k, span: bool(not (coef[k]["ci95"][0] <= 0 <= coef[k]["ci95"][1]) and abs(coef[k]["value"]) * span >= 1.0)
        reg["model_1"] = {"coef": coef, "n_blocks": len(env), "of_blocks": len(rows), "boot_skipped_rank": skipped,
                          "temp_range_c": span_t, "vccint_range_v": span_v,
                          "tracks_temperature": tr("temp_c", span_t), "tracks_vccint": tr("vccint_v", span_v),
                          "D_off_adjusted": coef["cont"]["value"],
                          "D_on_adjusted": coef["cont"]["value"] + coef["cont_x_cm"]["value"]}
    else:
        reg["model_1"] = f"NOT AVAILABLE ({len(env)} of {len(rows)} blocks have sysmon readings)"
    rate = [r for r in rows if r["op_rate"]]
    if len(rate) >= 12:
        cm_ = {c: np.mean([np.log(r["op_rate"]) for r in rate if r["cell"] == c] or [0.0]) for c in "ABCD"}
        cols2 = [(lambda c: (lambda r: float(r["cell"] == c)))(c) for c in "ABCD"] + [lambda r: np.log(r["op_rate"]) - cm_[r["cell"]]]
        beta2, boots2, skipped2 = _ols_boot(rate, cols2, sorted({r["round"] for r in rate}), rng)
        span = float(np.ptp([np.log(r["op_rate"]) - cm_[r["cell"]] for r in rate]))
        c2 = _ci(boots2[:, 4]) if len(boots2) else [float("nan")] * 2
        reg["model_2"] = {"log_op_rate_coef": float(beta2[4]), "ci95": c2, "within_cell_log_range": span,
                          "boot_skipped_rank": skipped2,
                          "tracks_op_rate": bool(not (c2[0] <= 0 <= c2[1]) and abs(beta2[4]) * span >= 1.0)}
    out = {"cells": cells, "complete": bool(complete),
           "contrasts": {k: {"value": con[k], "ci95": con_ci[k]} for k in con},
           "contrasts_uncorrected_D": {k: con_raw[k] for k in ("D_on", "DD", "Rd")},
           "readout_control": {"Rd": con["Rd"], "ci95": con_ci["Rd"], "perturbed": rd_perturbed,
                               "outcome_with_Dp_as_D": outcome_dp},
           "positive_control": None if pc is None else {
               "stim_mean": float(np.mean(pc["stim_b0"])), "d_mean": float(np.mean(pc["d_b0"])),
               "shift": float(np.mean(pc["stim_b0"]) - np.mean(pc["d_b0"])), "pass": pc_ok},
           "guards_ok": guards_ok, "rule_outcome": outcome, "verdict": verdict, "regressions": reg}
    if cal:
        out["reported_only"] = {"mean_C_minus_c_on": m["C"] - cal["con_q"] / 256, "mean_B_minus_median": m["B"] - cal["median"],
                                "c_on": cal["con_q"] / 256, "median": cal["median"]}
    return out


def ab_disturbs(on: list[dict], off: list[dict], rng_seed: int = BOOT_SEED) -> dict:
    """Sysmon A/B: sub-blocks {b0, rate_hz, errors} with polling on / off."""
    b_on = np.array([x for s in on for x in s["b0"]], float); b_off = np.array([x for s in off for x in s["b0"]], float)
    diff = float(b_on.mean() - b_off.mean())
    ci_on = cm_shift.mean_ci(b_on, np.random.default_rng(rng_seed))
    ci_off = cm_shift.mean_ci(b_off, np.random.default_rng(rng_seed + 1))
    hw = (ci_on["half_width"] ** 2 + ci_off["half_width"] ** 2) ** 0.5
    rate = float(np.mean([s["rate_hz"] for s in on]) / np.mean([s["rate_hz"] for s in off]))
    errs = sum(s["errors"] for s in on)
    disturbs = errs > 0 or rate < 0.8 or (abs(diff) >= 0.5 and abs(diff) > hw)
    return {"diff_on_minus_off": diff, "ci95": [diff - hw, diff + hw], "rate_ratio": rate, "errors_on": errs,
            "disturbs": bool(disturbs)}


# --------------------------------------------------------------------------- sysmon (JTAG)
class Sysmon:
    """Vivado hw_sysmon over JTAG: die temperature (C) and VCCINT (V). No RTL change. With
    board=False only the pipe is exercised (selftest, no JTAG op)."""

    def __init__(self, board: bool = True):
        from vlsi.r3.host import r3_hw
        self.p = subprocess.Popen([r3_hw.VIVADO, "-mode", "tcl", "-nojournal", "-nolog"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                  cwd=os.environ.get("TEMP", "."))
        self.q: queue.Queue = queue.Queue()
        self.mx = threading.Lock()
        self.ids = itertools.count()
        self.readings: list[tuple[float, float, float]] = []
        self._stop = threading.Event()
        self.poll_thread: threading.Thread | None = None
        threading.Thread(target=self._reader, daemon=True).start()
        try:
            if board:
                self._cmd("open_hw_manager; connect_hw_server; open_hw_target; set s [lindex [get_hw_sysmons] 0]", 180)
                self.read()                             # property names checked now: a bad session is 'unavailable'
            else:
                self.version = self._cmd("version -short", 180)
        except BaseException:
            self.kill()
            raise

    def _reader(self):
        for ln in self.p.stdout:
            if "SYSMON_" in ln or "ERROR" in ln:
                self.q.put(ln.strip())

    def _cmd(self, tcl: str, timeout: float) -> str:
        """Run tcl; returns the value of its last command. Replies carry a per-command id, so a
        late reply or error of an earlier (timed-out) command is discarded, never taken."""
        with self.mx:
            while not self.q.empty():
                self.q.get_nowait()
            i = next(self.ids)
            self.p.stdin.write(f"if {{[catch {{{tcl}}} r]}} {{puts \"SYSMON_{i}_ERR $r\"}} "
                               f"else {{puts \"SYSMON_{i}_OK $r\"}}; flush stdout\n")
            self.p.stdin.flush()
            t0 = time.time()
            while time.time() - t0 < timeout:
                try:
                    ln = self.q.get(timeout=1.0)
                except queue.Empty:
                    continue
                k = ln.find(f"SYSMON_{i}_")
                if k < 0:
                    continue
                body = ln[k + len(f"SYSMON_{i}_"):]
                if body.startswith("ERR"):
                    raise RuntimeError(f"sysmon: {body[4:]}")
                return body[3:].strip()
            raise TimeoutError("sysmon: no reply")

    def read(self) -> tuple[float, float, float]:
        v = self._cmd("refresh_hw_sysmon $s; list [get_property TEMPERATURE $s] [get_property VCCINT $s]", 20)
        t, u = v.split()[:2]
        r = (time.time(), float(t), float(u))
        self.readings.append(r)
        return r

    def start_polling(self, period_s: float = 1.0):
        self._stop.clear()

        def loop():
            while not self._stop.wait(period_s):
                try:
                    self.read()
                except Exception:                       # noqa: BLE001 -- a lost read is a gap (pre-registered)
                    pass
        self.poll_thread = threading.Thread(target=loop, daemon=True)
        self.poll_thread.start()

    def stop_polling(self):
        self._stop.set()
        if self.poll_thread:
            self.poll_thread.join(30)                   # > one read's timeout: no read outlives its block
            self.poll_thread = None

    def kill(self):
        """The whole tree: vivado.bat -> cmd -> vivado/java (and nothing may keep the JTAG target)."""
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.p.pid)], capture_output=True)

    def close(self):
        self.stop_polling()
        try:
            with self.mx:
                self.p.stdin.write("catch {close_hw_target}; catch {disconnect_hw_server}; catch {close_hw_manager}; exit\n")
                self.p.stdin.flush()
            self.p.wait(60)
        except Exception:                               # noqa: BLE001
            pass
        self.kill()


def env_between(sm: Sysmon | None, t0: float, t1: float) -> tuple[float | None, float | None, int]:
    if sm is None:
        return None, None, 0
    rs = [r for r in sm.readings if t0 - 1.5 <= r[0] <= t1 + 1.5]
    if not rs:
        return None, None, 0
    return float(np.mean([r[1] for r in rs])), float(np.mean([r[2] for r in rs])), len(rs)


# --------------------------------------------------------------------------- board blocks
MAX_CONSECUTIVE_BAD = 100


def _ok(xs, b0, nx=14, mask=0x3FFF) -> bool:
    return nx == 14 and mask == 0x3FFF and 0xFFFF not in xs and b0 == sum(xs)


def _try_read(sm) -> None:
    if sm:
        try:
            sm.read()
        except Exception:                               # noqa: BLE001 -- a failed read is a gap (pre-registered)
            pass


def block_cont(b, n: int, warm: int, stim: bool = False) -> dict:
    b.set_workload(True, stim=stim)
    kept, bad, errors, run_bad, seqs = [], 0, 0, 0, []
    try:
        while len(kept) < warm + n:
            try:
                xs, vec, seq = b.capture_op()
            except TimeoutError:
                errors += 1
                if errors > 20:
                    raise
                continue
            if not _ok(xs, vec[0]):
                bad += 1; run_bad += 1
                assert run_bad <= MAX_CONSECUTIVE_BAD, "every capture is bad"
                continue
            run_bad = 0
            kept.append(vec[0]); seqs.append(seq)
    finally:
        b.set_workload(False)
    return {"b0": kept[warm:], "warm_b0": kept[:warm], "bad": bad, "errors": errors,
            "seq_first_last": [seqs[0], seqs[-1]], "seq_repeats": len(seqs) - len(set(seqs))}


def block_single(b, n: int, warm: int, rng: random.Random) -> dict:
    from vlsi.r3.host import cm_model
    b.set_workload(False)
    ops = cm_model.capture(b, warm + n, rng, [None])     # asserts gap-free seq and an unfrozen ring
    good = [o for o in ops[warm:] if _ok(o["x"], o["b0"], o["nx"], o["mask"])]
    return {"b0": [o["b0"] for o in good], "t": [o["t"] for o in good], "bad": n - len(good), "errors": 0,
            "seq_first_last": [ops[0]["seq"], ops[-1]["seq"]]}


def block_paused(b, n: int, pause_s: float, drop: int) -> dict:
    from vlsi.r3.host import r3_hw
    from vlsi.r3.host.freeze_runs import frozen_window
    kept, bad, cyc_d, cycles = [], 0, [], 0
    while len(kept) < n:
        b.set_workload(True)
        time.sleep(pause_s)                          # no host-link traffic while these ops run
        b.set_workload(False)
        o1 = b.rd(r3_hw.R_OPS)
        while (o2 := b.rd(r3_hw.R_OPS)) != o1:
            o1 = o2
        fz = frozen_window(b)
        recs = fz["window"]
        assert not fz["frozen"], "freeze ring froze"
        assert len(recs) == 64 and all(recs[i + 1]["seq"] == recs[i]["seq"] + 1 for i in range(63)), "ring not contiguous"
        use = recs[:64 - drop]
        cyc_d += [use[i + 1]["cyc"] - use[i]["cyc"] for i in range(len(use) - 1)]
        for r in use:
            if _ok(r["x"], r["b0"], r["nx"], r["mask"]):
                kept.append(r["b0"])
            else:
                bad += 1
        assert bad <= MAX_CONSECUTIVE_BAD, "ring records bad"
        cycles += 1
    return {"b0": kept[:n], "bad": bad, "errors": 0, "pause_cycles": cycles,
            "ring_cycles_per_op_median": float(np.median(cyc_d))}


def guard(b, want: str, pre: dict | None = None) -> dict:
    from vlsi.r3.host import r3_hw
    st = b.status()
    g = {"state": st.state, "calibrated": st.calibrated, "out_open": st.out_open,
         "alarm_cnt": b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": b.rd(r3_hw.R_MARGIN_CNT)}
    g["ok"] = (st.state == want and not st.calibrated and not st.out_open
               and (pre is None or (g["alarm_cnt"] == pre["alarm_cnt"] and g["margin_cnt"] == pre["margin_cnt"])))
    return g


def run_block(b, cell: str, rnd, P: dict, sm, rng, boot_t: float, stim: bool = False) -> dict:
    from vlsi.r3.host import r3_hw
    want = "QUARANTINED" if CELLS[cell][0] else "UNCAL"
    g0 = guard(b, want)
    _try_read(sm)
    t0, c0, o0 = time.time(), b.cycles(), b.rd(r3_hw.R_OPS)
    if cell in ("B", "D"):
        x = block_cont(b, P["per_block_kept"], P["warmup_per_block_discarded"], stim)
    elif cell in ("A", "C"):
        x = block_single(b, P["per_block_kept"], P["warmup_per_block_discarded"], rng)
    else:
        x = block_paused(b, P["per_block_kept"], P["pause_s"], P["drop_last"])
    t1, c1, o1 = time.time(), b.cycles(), b.rd(r3_hw.R_OPS)
    _try_read(sm)
    g1 = guard(b, want, g0)
    temp, vcc, nr = env_between(sm, t0, t1)
    cpo = (c1 - c0) / max(o1 - o0, 1)
    e_t = E_T_ON if CELLS[cell][0] else 0.0
    return {"cell": cell, "round": rnd, "stim": stim, **x, "temp": temp, "vcc": vcc, "n_sysmon": nr,
            "utc0": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "wall_s": t1 - t0,
            "s_since_boot": t0 - boot_t, "ops_delta": o1 - o0, "op_rate": (o1 - o0) / (t1 - t0),
            "rate_hz": len(x["b0"]) / (t1 - t0), "cycles_per_op": cpo,
            "ring_stop_clks_per_op_derived": cpo - float(op_len(e_t, 0.0)),
            "guard_before": g0, "guard_after": g1, "guard_ok": bool(g0["ok"] and g1["ok"])}


# --------------------------------------------------------------------------- run
def run(cfg: dict) -> int:
    from vlsi.r3.host import r3_ref
    from vlsi.r3.host.cm_check_c import Recorder, snapshot
    P = cfg["ops"]
    git = lambda *a: subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()
    if git("status", "--porcelain", "--untracked-files=no"):
        print("REFUSED: tracked files modified; the run needs a committed tree")
        return 2
    R = hw_stages.Run(REPO / "vlsi" / "reports" / "r3_regime_char_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    if sha != cfg["bitstream_sha256"]:
        print("REFUSED: not the registered bitstream")
        return 2
    stamp = {"git_sha": git("rev-parse", "HEAD"), "batch_nonce": secrets.token_hex(8)}
    raw = REPO / "vlsi" / "reports" / f"r3_regime_char_{sha[:16]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    if raw.exists():
        print(f"REFUSED: {raw} exists")
        return 2
    rec = Recorder(raw)
    rec.append({"kind": "start", **stamp, "bitstream_sha256": sha,
                "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(),
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    hw_stages.enrolment(R)
    rng = random.Random(BOOT_SEED)
    sm = None

    def boot() -> float:
        nonlocal sm
        if sm:
            sm.close()
            sm = None
        R.boot(R.prod, R.helper)
        R.board.diag(True)
        try:
            sm = Sysmon()
        except Exception as exc:                         # noqa: BLE001 -- pre-registered: covariates NOT AVAILABLE
            rec.append({"kind": "sysmon_unavailable", **stamp, "error": f"{type(exc).__name__}: {exc}"})
            sm = None
        return time.time()

    def quarantine(b):
        a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
        assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
        b.wait_state("QUARANTINED", 2.0)

    def put(x: dict) -> dict:
        rec.append({"kind": "block", **stamp} | x)
        if not x["guard_ok"]:
            rec.append({"kind": "abort", **stamp, "reason": "guard", "block": {k: x[k] for k in ("cell", "round")},
                        "snapshot": snapshot(R.board)})
            raise SystemExit("ABORT: a block guard failed (VOID); record kept")
        return x

    try:
        # sysmon A/B disturbance test: its own boot, cell B, polling on/off/off/on (ABBA: cancels a linear drift)
        boot_t = boot()
        ab = {"on": [], "off": []}
        if sm:
            for i, on in enumerate((True, False, False, True)):
                if on:
                    sm.start_polling(1.0)
                x = put(run_block(R.board, "B", f"ab{i}", P, None, rng, boot_t))
                sm.stop_polling()
                ab["on" if on else "off"].append(x)
            abd = ab_disturbs(ab["on"], ab["off"])
        else:
            abd = {"disturbs": None, "note": "sysmon unavailable"}
        poll = bool(sm) and abd["disturbs"] is False
        rec.append({"kind": "sysmon_ab", **stamp, **abd, "polling_in_main_run": poll})

        for r in range(cfg["order"]["rounds"]):
            boot_t = boot()
            b = R.board
            if sm and poll:
                sm.start_polling(1.0)
            for c in (("A", "B") if r % 2 == 0 else ("B", "A")):
                put(run_block(b, c, r, P, sm, rng, boot_t))
            quarantine(b)
            for c in (("C", "D", "Dp") if r % 2 == 0 else ("Dp", "D", "C")):
                put(run_block(b, c, r, P, sm, rng, boot_t))
            if r == cfg["order"]["rounds"] - 1:
                put(run_block(b, "D", r, P, sm, rng, boot_t, stim=True))
            if sm:
                sm.stop_polling()
        rec.append({"kind": "end", **stamp, "final_snapshot": snapshot(R.board)})
    finally:
        if sm:
            sm.close()
        if R.board:
            try:
                R.board.set_workload(False)
            finally:
                R.board.close()
    return finish(raw)


def finish(jsonl: Path) -> int:
    cfg = json.loads(CFG_PATH.read_text())
    recs = [json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    nonce = recs[0]["batch_nonce"]
    assert recs[0]["kind"] == "start" and all(r.get("batch_nonce") == nonce for r in recs), "records of another run"
    main_blocks = [r for r in recs if r["kind"] == "block" and isinstance(r["round"], int) and not r.get("stim")]
    stim = [r for r in recs if r["kind"] == "block" and r.get("stim")]
    pc = None
    if stim:
        d = [r["b0"] for r in main_blocks if r["round"] == stim[-1]["round"] and r["cell"] == "D"]
        pc = {"stim_b0": stim[-1]["b0"], "d_b0": d[0]} if d else None
    guards_ok = not any(r["kind"] == "abort" for r in recs) and any(r["kind"] == "end" for r in recs)
    res = analyze(main_blocks, cfg, pc, guards_ok, json.loads(CAL_PATH.read_text()))
    ab = next((r for r in recs if r["kind"] == "sysmon_ab"), None)
    covs = [{k: r.get(k) for k in ("cell", "round", "stim", "temp", "vcc", "n_sysmon", "op_rate", "rate_hz", "cycles_per_op",
                                   "ring_stop_clks_per_op_derived", "ring_cycles_per_op_median", "s_since_boot",
                                   "wall_s", "utc0", "bad", "errors", "seq_repeats")} | {"mean_b0": float(np.mean(r["b0"]))}
            for r in recs if r["kind"] == "block"]
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    out = {"check": "r3_regime_char", "config": "config/r3_regime_char.json", "tier": cfg["tier"],
           "raw": str(jsonl.relative_to(REPO).as_posix()), "run_git_sha": recs[0]["git_sha"], "batch_nonce": nonce,
           "sysmon_unavailable_boots": sum(r["kind"] == "sysmon_unavailable" for r in recs),
           "sysmon_ab": ab, "result": res, "blocks": covs}
    p = REPO / "results" / "r3" / f"{sha}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_regime_char.json"
    p.write_text(json.dumps(out, indent=1, default=str) + "\n", newline="\n")
    print(json.dumps({"verdict": res["verdict"], "contrasts": res["contrasts"], "readout": res["readout_control"],
                      "positive_control": res["positive_control"]}, indent=1, default=str))
    print(p.relative_to(REPO))
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("run", "analyze", "sysmon_selftest"):
        print(__doc__)
        return 2
    if argv[0] == "analyze":
        return finish(Path(argv[1]).resolve())
    if argv[0] == "sysmon_selftest":                  # the Vivado pipe only: no hw_server, no JTAG op
        sm = Sysmon(board=False)
        print("vivado", sm.version)
        sm.close()
        return 0
    if not LOCK.exists() or json.loads(LOCK.read_text()).get("owner") != os.environ.get("ZT_BOARD_LOCK_OWNER"):
        print(f"REFUSED: {LOCK} must exist and be held by ZT_BOARD_LOCK_OWNER")
        return 2
    return run(json.loads(CFG_PATH.read_text()))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
