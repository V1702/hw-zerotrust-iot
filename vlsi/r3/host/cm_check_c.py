"""R3 CM check C (config/r3_cm_check_c.json, pre-registered before any board run on the A-R3-4/5
bitstream): predicted rates, the power check, and the board harness.

    python -m vlsi.r3.host.cm_check_c power [CALIBRATION_JSON]   # model rates + power check (no board)
    python -m vlsi.r3.host.cm_check_c run                        # the board run (needs the user's go)

The harness appends every completed block (and every event read from the provenance ring) to a
JSONL file with flush + fsync as it goes; on ANY exception (timeout, unexpected state) it reads and
saves every counter, the status and the ring before exiting. On FAIL nothing is tuned.
Tier: model/power check SW-SYNTHETIC; the board run MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from scipy.stats import binom, norm, poisson

from vlsi.r3.host import cm_model, cm_shift, rule_v2

REPO = Path(__file__).resolve().parents[3]
CFG_PATH = REPO / "config" / "r3_cm_check_c.json"
MODEL = REPO / "config" / "r3_cm_model.json"
LOCK = Path(os.environ.get("TEMP", "/tmp")) / "ztiot_board.lock"
CLK_MHZ = 25.0
DIRECT_SEED = 31337                          # fresh-op seed of the direct estimation (c_on uses rule_v2.CON_SEED)
W, N_RUNG2, Q, N_BLK = 16, 4, 3, 11


# --------------------------------------------------------------------------- model rates (pure)
def _t_dist():
    m = json.loads(MODEL.read_text())["derivation"]
    ts = np.array(sorted(int(k) for k in m["p_t"]))
    p = np.array([m["p_t"][str(t)] for t in ts]); p /= p.sum()
    em = np.array([m["e_m_given_t"][str(t)] for t in ts])
    return ts, p, em


def rates(se2: float, sr2: float, thr: float, shift_on: float = 0.0, infl_top: float = 1.0,
          n_mc: int = 1_000_000, seed: int = 7) -> dict:
    """Gaussian model of the A-R3-3b/5 detector. CM off: per-op rung 1 P(|d| > thr), d ~ N(0, var_off).
    CM on: per-op gate P(d^2 var_off > thr^2 v(T)) and block rung 1 P(S^2 var_off > thr^2 V) over
    N_BLK ops, d ~ N(shift_on, v(T) [x infl_top for T >= 27]). Per judgement p -> per W-window margin
    probability pw = P(0 < hits < n) and ALARM-window probability pa = P(hits >= n)."""
    ts, p, em = _t_dist()
    voff = sr2 + 2 * se2
    rng = np.random.default_rng(seed)
    T = rng.choice(len(ts), size=(n_mc, N_BLK), p=p)
    v = sr2 + em[T] * se2
    vt = v * np.where(ts[T] >= 27, infl_top, 1.0)
    V, sd = v.sum(1), np.sqrt(vt.sum(1))
    c = thr * np.sqrt(V / voff)
    p_blk = float(np.mean(norm.sf((c - N_BLK * shift_on) / sd) + norm.sf((c + N_BLK * shift_on) / sd)))
    c1, sd1 = thr * np.sqrt(v[:, 0] / voff), np.sqrt(vt[:, 0])
    p_gate = float(np.mean(norm.sf((c1 - shift_on) / sd1) + norm.sf((c1 + shift_on) / sd1)))
    p_off = float(2 * norm.sf(thr / np.sqrt(voff)))
    # the pre-A-R3-3b rule: a CM-on op judged per op against the CM-off spread
    p_old = float(np.mean(norm.sf((thr - shift_on) / sd1) + norm.sf((thr + shift_on) / sd1)))

    def win(pj):
        pw = float(binom.cdf(N_RUNG2 - 1, W, pj) - binom.pmf(0, W, pj))
        return {"p_judgement": pj, "p_margin_window": pw, "p_alarm_window": float(binom.sf(N_RUNG2 - 1, W, pj)),
                "margin_rate_per_window": (1 - pw) * pw ** Q}
    return {"inputs": {"sigma_e2": se2, "sigma_real2": sr2, "thr": thr, "var_off": voff, "shift_on": shift_on,
                       "infl_top": infl_top},
            "off": win(p_off) | {"p_per_op": p_off}, "on": win(p_blk) | {"p_per_op_gate": p_gate},
            "old_rule_on": win(p_old)}


def k_max(rate_per_window: float, n_windows: int) -> int:
    mu = rate_per_window * n_windows
    return int(poisson.ppf(0.95, mu)) if mu > 0 else 0


# --------------------------------------------------------------------------- power check (pure)
def _runs_q(pos: np.ndarray, resets: np.ndarray | None) -> int:
    """Margin rises = runs of >= Q consecutive margin windows (a run never crosses a reset)."""
    if len(pos) < Q:
        return 0
    pos = np.sort(pos)
    brk = np.diff(pos) != 1
    if resets is not None and len(resets):
        brk |= np.searchsorted(resets, pos[1:], side="right") != np.searchsorted(resets, pos[:-1], side="right")
    starts = np.r_[0, np.flatnonzero(brk) + 1]
    lens = np.diff(np.r_[starts, len(pos)])
    return int((lens >= Q).sum())


def simulate(mode_rates: dict, n_win: dict, blocks: int, n_runs: int, seed: int, carry: bool = False) -> dict:
    """Window-level Monte Carlo of the benign run: per mode, margin windows ~ Bernoulli(pw) at random
    positions, runs of Q consecutive -> a margin rise (reset at every mode switch unless `carry`),
    ALARM windows ~ Bernoulli(pa). A run PASSES iff each mode's rises <= its k_max and 0 ALARMs.
    ALARM per window is a lower bound of the sliding rung-2 probability (conservative for the
    variants that must fail; negligible for the correct design: pa ~ 1e-17)."""
    rng = np.random.default_rng(seed)
    passed, rises_seen = 0, {m: [] for m in n_win}
    for _ in range(n_runs):
        ok = True
        for m, r in mode_rates.items():
            n = n_win[m]
            k = rng.binomial(n, r["p_margin_window"])
            pos = rng.choice(n, size=min(k, n), replace=False) if k else np.array([], dtype=int)
            resets = None if carry else np.arange(n // blocks, n, max(1, n // blocks))
            rises = _runs_q(pos, resets)
            alarms = rng.binomial(n, r["p_alarm_window"])
            rises_seen[m].append(rises)
            ok &= rises <= r["k_max"] and alarms == 0
        passed += ok
    return {"runs": n_runs, "p_pass": passed / n_runs,
            "mean_rises": {m: float(np.mean(v)) for m, v in rises_seen.items()}}


def power_check(cal: dict, cfg: dict, n_runs: int | None = None) -> dict:
    """>= 1000 simulated runs per variant at the planned counts. Correct design must pass with
    p >= 0.95. A variant is DISCRIMINABLE iff it fails with p >= 0.95; a non-discriminable variant
    needs named substitute evidence (user ruling 2026-10-28), never a changed threshold."""
    P = cfg["power_check"]
    n_runs = n_runs or P["n_runs"]
    se2, sr2, thr = cal["se2_q"] / 256, cal["sr2_q"] / 256, cal["k1"] * cal["mad"]
    ops = P["planned_ops"]
    n_win = {"off": ops["off"] // W, "on": ops["on"] // (N_BLK * W)}
    base = rates(se2, sr2, thr)
    kmax = {m: k_max(base[m]["margin_rate_per_window"], n_win[m]) for m in ("off", "on")}

    def run(r_on: dict, seed: int, carry=False, old=False):
        on = dict(r_on)
        nw = dict(n_win)
        if old:                                   # per-op judgements: W ops per window
            nw["on"] = ops["on"] // W
        return simulate({"off": base["off"] | {"k_max": kmax["off"]}, "on": on | {"k_max": kmax["on"]}},
                        nw, cfg["procedure"]["blocks_per_mode"], n_runs, seed, carry)
    # spec (no_c_on_basis): recomputed from the committed calibration, c_on - median; the stand-in
    # value only when the calibration has no c_on yet
    shift = cal["con_q"] / 256 - cal["median"] if cal.get("con_q") else P["no_c_on_shift_counts"]
    noc = rates(se2, sr2, thr, shift_on=shift)
    out = {"planned_ops": ops, "n_windows": n_win, "k_max": kmax, "rates_correct": base,
           "correct": run(base["on"], 1),
           "no_c_on": run(noc["on"], 2) | {"shift_counts": shift, "shift_source": "calibration" if cal.get("con_q") else "stand-in",
                                           "margin_rate_per_window": noc["on"]["margin_rate_per_window"]},
           "carry_over": run(base["on"], 3, carry=True),
           "old_rule": run(base["old_rule_on"], 4, old=True)}
    sens = {}
    for name, kw in (("worst_bin_residual", {"shift_on": P["sensitivity"]["worst_bin_residual_counts"]}),
                     ("top_t_bin_plus_15pct", {"infl_top": 1.15}),
                     ("c_on_at_ci_edge", {"shift_on": P["sensitivity"]["c_on_ci_half_width_counts"]})):
        r = rates(se2, sr2, thr, **kw)
        sens[name] = run(r["on"], 10 + len(sens)) | {"margin_rate_per_window": r["on"]["margin_rate_per_window"], **kw}
    out["sensitivity_reported_only"] = sens
    subst = P.get("substitute_evidence", {})
    out["discriminable"] = {v: 1 - out[v]["p_pass"] >= 0.95 for v in ("no_c_on", "carry_over", "old_rule")}
    need = {"correct_passes": out["correct"]["p_pass"] >= 0.95,
            **{f"{v}_fails_or_substituted": d or bool(subst.get(v)) for v, d in out["discriminable"].items()}}
    # the windows a variant would need for its expected margin rises to reach 3 (fail p ~ 0.95)
    out["windows_needed_for_power"] = {v: (3 / out[v]["margin_rate_per_window"] if out[v].get("margin_rate_per_window") else None)
                                       for v in ("no_c_on",)}
    out["requirements"] = need
    out["met"] = all(need.values())
    return out


def direct_decide(b0: np.ndarray, ts: list[int], c_on: float, seed: int = DIRECT_SEED) -> dict:
    """Direct estimation (user ruling 2026-10-28): residual CM-on mean shift of FRESH ops after c_on.
    PASS iff |mean - c_on| <= 0.5 counts AND the widest block-bootstrap 95% CI half-width <= 0.15;
    the same residual per T bin is reported, not gated."""
    ci = cm_shift.mean_ci(np.asarray(b0, dtype=float), np.random.default_rng(seed))
    resid = ci["mean"] - c_on
    bins = [{"t_range": [min(ts[i] for i in idx), max(ts[i] for i in idx)], "n": len(idx),
             "residual": float(np.mean([b0[i] for i in idx]) - c_on)}
            for idx in cm_model.bins_by_t(ts, rule_v2.CON_BINS) if idx]
    return {"n_ops": len(b0), "c_on": c_on, "mean": ci["mean"], "residual": resid,
            "ci": [ci["ci95"][0] - c_on, ci["ci95"][1] - c_on], "half_width": ci["half_width"],
            "residual_by_t_bin_reported": bins,
            "residual_ok": abs(resid) <= rule_v2.CON_RESID_MAX, "half_width_ok": ci["half_width"] <= rule_v2.CON_HALF_MAX,
            "pass": abs(resid) <= rule_v2.CON_RESID_MAX and ci["half_width"] <= rule_v2.CON_HALF_MAX}


def direct_estimate(R, cal) -> dict:
    """Fresh boot, the c_on capture path (QUARANTINED, uncalibrated, output closed) with a different
    op seed; >= 32,768 ops, 16,384 more while the half-width bound is missed (cap 262,144)."""
    f = rule_v2.con_capture(R, seed=DIRECT_SEED)
    ops = [o for o in f["ops"][rule_v2.CON_WARMUP:]]
    d = direct_decide(np.array([o["b0"] for o in ops]), [o["t"] for o in ops], cal.con_q / 256)
    d["guard"] = f["guard"]
    d["pass"] = bool(d["pass"] and f["guard"]["never_both_or_margin"] and f["guard"]["state_after"] == "QUARANTINED"
                     and not f["guard"]["calibrated"] and not f["guard"]["out_open"])
    d["ops"] = f["ops"]
    return d


# --------------------------------------------------------------------------- harness
class Recorder:
    """Append-only JSONL with flush + fsync per record: a crash loses nothing already collected."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, rec: dict) -> None:
        for k in range(5):                        # RC-R3-17: a scanner or reader briefly holding the file; only the open
            try:                                  # is retried, so a record is never written twice
                f = open(self.path, "a", encoding="utf-8", newline="\n")
                break
            except PermissionError:
                if k == 4:
                    raise
                time.sleep(0.2)
        with f:
            f.write(json.dumps(rec, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def records(self) -> list[dict]:
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]


def snapshot(b) -> dict:
    """Every counter + the status + the provenance ring; each read guarded, so a broken read is
    recorded as an error, never raised (used on the failure path)."""
    from vlsi.r3.host import r3_hw
    out = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    for k, a in (("status", r3_hw.R_STATUS), ("ops", r3_hw.R_OPS), ("released", r3_hw.R_REL),
                 ("suppressed", r3_hw.R_SUP), ("alarm_cnt", r3_hw.R_ALARM_CNT),
                 ("margin_cnt", r3_hw.R_MARGIN_CNT), ("diag", r3_hw.R_DIAG), ("ev_cnt", r3_hw.R_EV_CNT)):
        try:
            out[k] = b.rd(a)
        except Exception as exc:                  # noqa: BLE001 -- recorded, never raised
            out[k] = f"ERROR {type(exc).__name__}: {exc}"
    try:
        out["events"] = b.events(0)[1]
    except Exception as exc:                      # noqa: BLE001
        out["events"] = f"ERROR {type(exc).__name__}: {exc}"
    return out


def benign_block(b, rec: Recorder, i: int, cm: bool, block_s: float, ev_seen: int) -> tuple[dict, int]:
    """One VERDICT-driven block. Records the verdict's landing (every executed VERDICT TRUSTED must
    land in TRUSTED and stay), counters, and every new provenance event; appended at once."""
    from vlsi.r3.host import r3_hw, r3_ref
    want = "DEGRADED" if cm else "TRUSTED"
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED if cm else r3_ref.V_TRUSTED]))
    landed = b.wait_state(want, 2.0).state
    c0 = {k: b.rd(r) for k, r in (("alarm", r3_hw.R_ALARM_CNT), ("margin", r3_hw.R_MARGIN_CNT),
                                  ("ops", r3_hw.R_OPS), ("rel", r3_hw.R_REL), ("sup", r3_hw.R_SUP))}
    b.set_workload(True)
    states, cms, polls, t0 = set(), set(), 0, time.perf_counter()
    while time.perf_counter() - t0 < block_s:
        st = b.status()
        states.add(st.state); cms.add(st.cm); polls += 1
        if st.state != want:
            break
    b.set_workload(False)
    time.sleep(0.01)
    ev_n, evs = b.events(ev_seen)
    x = {"block": i, "cm": cm, "verdict_ack": a["status"], "verdict_mac_ok": a["ack_mac_ok"], "landed": landed,
         "states": sorted(states), "cm_bits": sorted(cms), "polls": polls,
         "ops": (b.rd(r3_hw.R_OPS) - c0["ops"]) & 0xFFFFFFFF, "alarm_delta": b.rd(r3_hw.R_ALARM_CNT) - c0["alarm"],
         "margin_delta": b.rd(r3_hw.R_MARGIN_CNT) - c0["margin"], "released": b.rd(r3_hw.R_REL) - c0["rel"],
         "suppressed": b.rd(r3_hw.R_SUP) - c0["sup"], "events": evs, "ev_cnt": ev_n,
         "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    rec.append({"kind": "block"} | x)
    return x, ev_n


def run_blocks(b, rec: Recorder, P: dict) -> list[dict]:
    """Alternating TRUSTED / DEGRADED blocks. Any exception: snapshot appended, then re-raised."""
    blocks, ev_seen = [], 0
    try:
        ev_seen = b.events(0)[0]
        for i in range(2 * P["blocks_per_mode"]):
            x, ev_seen = benign_block(b, rec, i, bool(i % 2), P["block_s"], ev_seen)
            blocks.append(x)
            if x["states"] != ["DEGRADED" if x["cm"] else "TRUSTED"] or x["alarm_delta"] or x["landed"] != x["states"][0]:
                rec.append({"kind": "stop", "reason": "a block left its state or ALARMed", "block": i})
                break
    except BaseException as exc:
        rec.append({"kind": "abort", "error": f"{type(exc).__name__}: {exc}", "after_blocks": len(blocks),
                    "snapshot": snapshot(b)})
        raise
    return blocks


def evaluate_benign(blocks: list[dict], kmax: dict, P: dict) -> dict:
    ops = {m: sum(x["ops"] for x in blocks if x["cm"] == (m == "on")) for m in ("off", "on")}
    k = {"off": sum(x["margin_delta"] for x in blocks if not x["cm"]),
         "on": sum(x["margin_delta"] > 0 for x in blocks if x["cm"])}
    n_win = {"off": ops["off"] // W, "on": ops["on"] // (N_BLK * W)}
    ok = (len(blocks) == 2 * P["blocks_per_mode"] and all(x["alarm_delta"] == 0 for x in blocks)
          and all(x["states"] == ["DEGRADED" if x["cm"] else "TRUSTED"] for x in blocks)
          and all(x["landed"] == ("DEGRADED" if x["cm"] else "TRUSTED") for x in blocks)
          and min(ops.values()) >= P["ops_per_mode_min"]
          and all(k[m] <= kmax[m] for m in k)
          and all(x["cm_bits"] == [x["cm"]] for x in blocks)
          and sum(x["released"] for x in blocks if x["cm"]) > 0
          and not any(e.get("lost") for x in blocks for e in x["events"]))
    return {"ops": ops, "n_windows": n_win, "margin": k, "k_max": kmax, "pass": bool(ok)}


def main(argv: list[str]) -> int:
    cfg = json.loads(CFG_PATH.read_text())
    if argv[:1] == ["power"]:
        cal = json.loads(Path(argv[1]).read_text()) if len(argv) > 1 else cfg["power_check"]["stand_in_calibration"]
        pc = power_check(cal.get("calib", cal), cfg)
        print(json.dumps(pc, indent=1))
        return 0 if pc["met"] else 1
    if argv[:1] != ["run"]:
        print(__doc__)
        return 2
    if LOCK.exists() and json.loads(LOCK.read_text()).get("owner") != os.environ.get("ZT_BOARD_LOCK_OWNER"):
        print(f"REFUSED: {LOCK} is held by another owner: no board access")
        return 2
    return run(cfg)


def fail_closed_uncal(R, P: dict) -> dict:
    """Fresh prod boot, never calibrated: UNCAL -> VERDICT QUARANTINED -> VERDICT TRUSTED (REFUSED)."""
    from vlsi.r3.host import r3_hw, r3_ref
    R.boot(R.prod, R.helper)
    b = R.board
    st0 = b.status()
    a1 = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
    b.wait_state("QUARANTINED", 2.0)
    b.set_workload(True)
    rel0 = b.rd(r3_hw.R_REL)
    a2 = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
    time.sleep(P["fail_closed_hold_s"])
    st = b.status()
    out = {"start_state": st0.state, "quar_ack": a1["status"], "trusted_ack": a2["status"],
           "trusted_ack_mac_ok": a2["ack_mac_ok"], "state": st.state, "out_open": st.out_open,
           "calibrated": st.calibrated, "released_delta": b.rd(r3_hw.R_REL) - rel0, "ops": b.rd(r3_hw.R_OPS)}
    b.set_workload(False)
    out["pass"] = (st0.state == "UNCAL" and a1["status"] == r3_ref.ACK_EXECUTED
                   and a2["status"] == r3_ref.ACK_REFUSED and a2["ack_mac_ok"] and st.state == "QUARANTINED"
                   and not st.out_open and not st.calibrated and out["released_delta"] == 0 and out["ops"] > 0)
    return out


def fail_closed_no_con(R, cal, P: dict) -> dict:
    """Fresh prod boot, the registered calibration WITHOUT c_on: TRUSTED opens, CM-on DEGRADED stays closed."""
    import dataclasses
    from vlsi.r3.host import r3_hw, r3_ref
    R.boot(R.prod, R.helper)
    b = R.board
    a0 = b.ctl(r3_ref.CTL_CALIB, dataclasses.replace(cal, con_q=0).arg())
    b.wait_state("TRUSTED", 2.0)
    a1 = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
    b.wait_state("DEGRADED", 2.0)
    b.set_workload(True)
    rel0, ops0 = b.rd(r3_hw.R_REL), b.rd(r3_hw.R_OPS)
    time.sleep(P["fail_closed_hold_s"])
    st = b.status()
    out = {"calib_ack": a0["status"], "degraded_ack": a1["status"], "state": st.state, "cm": st.cm,
           "calibrated": st.calibrated, "out_open": st.out_open, "released_delta": b.rd(r3_hw.R_REL) - rel0,
           "ops": (b.rd(r3_hw.R_OPS) - ops0) & 0xFFFFFFFF}
    b.set_workload(False)
    out["pass"] = (a0["status"] == r3_ref.ACK_EXECUTED and a1["status"] == r3_ref.ACK_EXECUTED
                   and st.state == "DEGRADED" and st.cm and st.calibrated and not st.out_open
                   and out["released_delta"] == 0 and out["ops"] > 0)
    return out


def positive_control(b, rec: Recorder, P: dict) -> dict:
    """In DEGRADED (CM on, c_on loaded): stimulus -> ALARM; onset -> ALARM and onset -> first per-op-gate
    suppression; every trial appended as it completes."""
    from vlsi.r3.host import r3_hw, r3_ref
    from vlsi.r3.host.hw_stages import pct
    runs, al0 = [], b.rd(r3_hw.R_ALARM_CNT)
    for r in range(P["pc_runs"]):
        onset, sup, miss = [], [], 0
        for i in range(P["pc_n"]):
            assert b.status().state == "DEGRADED"
            b.set_workload(True, stim=True)
            b.wait_state("ALARM", P["pc_alarm_timeout_s"])
            b.set_workload(True, stim=False)
            b.diag(True)                                   # ALARM entry closed DIAG
            ts = b.timestamps(sup=True)
            o = (ts["alarm"] - ts["stim"]) / CLK_MHZ
            s_ = (ts["sup"] - ts["stim"]) / CLK_MHZ if ts["sup"] and ts["sup"] >= ts["stim"] else None
            onset.append(o)
            if s_ is None:
                miss += 1
            else:
                sup.append(s_)
            rec.append({"kind": "pc_trial", "run": r, "trial": i, "onset_to_alarm_us": o, "onset_to_gate_us": s_,
                        "gate_us": (ts["gate"] - ts["alarm"]) / CLK_MHZ})
            a = b.ctl(r3_ref.CTL_CLEAR)
            assert a["status"] == r3_ref.ACK_EXECUTED, a
            b.wait_state("DEGRADED", 3.0)
            time.sleep(P["pc_settle_s"])
        runs.append({"run": r, "onset_to_alarm_us": pct(onset),
                     "onset_to_first_per_op_suppression_us": pct(sup) if sup else None,
                     "per_op_gate_silent_before_alarm": miss})
    return {"runs": runs, "alarm_cnt_delta": b.rd(r3_hw.R_ALARM_CNT) - al0,
            "sla": "DESIGNED-ONLY (no latency target agreed: distribution reported)"}


def run(cfg: dict) -> int:
    """The pre-registered board run. Every phase appends to the JSONL as it completes."""
    from vlsi.r3.host import hw_stages, r3_ref
    P = cfg["procedure"]
    R = hw_stages.Run(REPO / "vlsi" / "reports" / "r3_cm_check_c_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    assert sha == cfg["bitstream_sha256"], "not the registered bitstream"
    cal_path = hw_stages.lookup_calibration(hw_stages.BOARD_SERIAL, sha, section="r3_detector")
    calj = json.loads(Path(cal_path).read_text())
    if not calj.get("con_q"):
        print(f"REFUSED: {cal_path} has no c_on (A-R3-5)")
        return 2
    pc_pre = power_check(calj, cfg)
    if not pc_pre["met"]:
        print("REFUSED: the power check is not met:", pc_pre["requirements"])
        return 2
    import secrets
    from vlsi.r3.host import cm_check_d as D   # lazy: cm_check_d imports this module
    stamp = {"git_sha": D.head_sha(), "batch_nonce": secrets.token_hex(8)}
    if D._git("status", "--porcelain", "--untracked-files=no"):
        print("REFUSED: tracked files modified; check C runs from a committed tree")
        return 2
    rec = Recorder(REPO / "vlsi" / "reports" / f"r3_cm_check_c_{sha[:16]}.jsonl")
    rec.append({"kind": "start", **stamp, "bitstream_sha256": sha, "calibration": str(cal_path),
                "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(),
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "power_check": {k: pc_pre[k] for k in ("k_max", "n_windows", "requirements", "met")}})
    hw_stages.enrolment(R)
    cal = r3_ref.Calib.from_json(calj)

    def stop(phase: str) -> int:                       # any FAIL stops the run: saved, nothing tuned
        rec.append({"kind": "verdict", **stamp, "verdict": "FAIL", "stopped_at": phase,
                    "final_snapshot": snapshot(R.board) if R.board else None})
        print(json.dumps({"verdict": "FAIL", "stopped_at": phase, **stamp}))
        if R.board:
            R.board.close()
        return 1
    fc1 = fail_closed_uncal(R, P)
    rec.append({"kind": "fail_closed_uncal", **stamp} | fc1)
    if not fc1["pass"]:
        return stop("fail_closed_uncal")
    fc2 = fail_closed_no_con(R, cal, P)
    rec.append({"kind": "fail_closed_no_con", **stamp} | fc2)
    if not fc2["pass"]:
        return stop("fail_closed_no_con")
    de = direct_estimate(R, cal)
    rec.append({"kind": "direct_estimation", **stamp} | de)
    if not de["pass"]:
        return stop("direct_estimation")
    L = hw_stages.calibrate_load(R)                     # fresh boot + registered calibration -> TRUSTED
    rec.append({"kind": "calibration_load", **stamp, "lines": L})
    if not all(l["verdict"] == "PASS" for l in L):
        return stop("calibration_load")
    b = R.board
    b.diag(True)
    blocks = run_blocks(b, rec, P)
    ben = evaluate_benign(blocks, pc_pre["k_max"], P)
    rec.append({"kind": "benign", **stamp} | ben)
    if not ben["pass"]:
        return stop("benign")
    pc = None
    if ben["pass"]:
        b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
        b.wait_state("DEGRADED", 2.0)
        try:
            pc = positive_control(b, rec, P)
        except BaseException as exc:
            rec.append({"kind": "abort", "error": f"{type(exc).__name__}: {exc}", "snapshot": snapshot(b)})
            raise
        pc["pass"] = (pc["alarm_cnt_delta"] == P["pc_runs"] * P["pc_n"]
                      and all(r["onset_to_alarm_us"]["n"] >= P["pc_n"] for r in pc["runs"]))
    ok = bool(fc1["pass"] and fc2["pass"] and de["pass"] and ben["pass"] and pc and pc["pass"])
    rec.append({"kind": "verdict", **stamp, "verdict": "PASS" if ok else "FAIL", "positive_control": pc,
                "final_snapshot": snapshot(b)})
    b.close()
    print(json.dumps({"verdict": "PASS" if ok else "FAIL", **stamp, "fail_closed_uncal": fc1["pass"],
                      "fail_closed_no_con": fc2["pass"], "direct_estimation": de["pass"], "benign": ben, "positive_control": pc and pc["pass"]}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
