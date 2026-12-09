"""R3 CM check D (config/r3_cm_check_d.json, pre-registered before any of its board ops): both modes
calibrated and evaluated in the continuous regime, from freeze-ring bursts with reads paused.

    python -m vlsi.r3.host.cm_check_d power [CALIBRATION_JSON]   # the power check (no board)
    python -m vlsi.r3.host.cm_check_d calibrate                  # board; needs the lock (run_locked.sh)
    python -m vlsi.r3.host.cm_check_d run                        # board; needs the lock + a committed calibration
    python -m vlsi.r3.host.cm_check_d analyze <jsonl>            # re-derive the result from the raw record

Every boot / block / trial is appended with flush + fsync as it completes. Any FAIL stops the run with
everything saved; nothing is tuned. Tier: power check SW-SYNTHETIC; board runs MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from vlsi.r3.host import cm_check_c as C
from vlsi.r3.host import cm_model, cm_shift, r3_ref, rule_v2

REPO = Path(__file__).resolve().parents[3]
CFG_PATH = REPO / "config" / "r3_cm_check_d.json"
REPORTS = REPO / "vlsi" / "reports"
RESULTS = REPO / "results" / "r3"
SHA16 = "6698a72d47d453be"
CAL_PATH = REPORTS / f"r3_rule_v2_calibration_{SHA16}_check_d.json"
BOOT_SEED, N_BOOT = 4242, 4000
RESID_MAX, HALF_MAX, BOUND_MAX = 0.5, 0.15, 0.6
DIRECT_MIN_OPS = 32768
PERIOD_BASE = 14 * 8 + 6                     # op period = (14 + T) x 8 + 6 + g clks
T_MAX = 42
ANCHOR_MIN, T_OK_MIN = 0.95, 0.999


class RingFrozen(RuntimeError):
    """The freeze ring froze (margin_q or ALARM): the capture cannot continue on this boot."""


# --------------------------------------------------------------------------- bursts (pure part)
def window_of(recs: list[dict], t_last: int) -> dict:
    """One ring read, compact and JSON-able. `ok` is the op's own sanity (regime_char._ok)."""
    return {"seq0": recs[0]["seq"], "cyc": [r["cyc"] for r in recs], "b0": [r["b0"] for r in recs],
            "dev": [r["dev"] for r in recs], "t_last": t_last,
            "ok": [r["nx"] == 14 and r["mask"] == 0x3FFF and 0xFFFF not in r["x"] and r["b0"] == sum(r["x"]) for r in recs],
            "both": sum(r["both"] for r in recs), "margin_q": sum(r["margin_q"] for r in recs)}


def ops_of(windows: list[dict], cm: bool, drop: int) -> dict:
    """The kept ops of one boot's windows with each op's T from its period (CM off: T = 0). g is the
    median over the windows of the last record's period less its R_FUC T. The anchor (the last record's
    T == R_FUC) checks the derivation; period residuals are reported, a T outside 0..42 is dropped."""
    if cm:
        gs = [w["cyc"][-1] - w["cyc"][-2] - PERIOD_BASE - 8 * w["t_last"] for w in windows]
        g = int(np.median(gs)) if gs else 0
    else:
        g = 0
    by_window, bad, t_bad, anchor, resid_max = [], 0, 0, 0, 0
    for w in windows:
        cyc = np.array(w["cyc"], dtype=np.int64)
        per = np.diff(cyc)
        ts = np.rint((per - PERIOD_BASE - g) / 8).astype(int) if cm else np.zeros(len(per), int)
        if cm:
            anchor += int(ts[-1] == w["t_last"])
        kept = []
        for i in range(1, len(cyc) - drop):
            t = int(ts[i - 1])
            if cm:
                resid_max = max(resid_max, abs(int(per[i - 1]) - PERIOD_BASE - g - 8 * t))
                if not 0 <= t <= T_MAX:
                    t_bad += 1
                    continue
            if not w["ok"][i]:
                bad += 1
                continue
            kept.append({"b0": w["b0"][i], "t": t})
        by_window.append(kept)
    ops = [o for k in by_window for o in k]
    n = len(ops)
    return {"ops": ops, "by_window": by_window, "g": g, "bad": bad, "t_bad": t_bad, "windows": len(windows),
            "period_resid_max": resid_max,
            "anchor_match": anchor / len(windows) if cm and windows else None,
            "bad_frac": bad / max(n + bad, 1), "t_ok_frac": n / max(n + t_bad, 1)}


def _rel(path: Path) -> str:
    return os.path.relpath(path, REPO).replace("\\", "/")


def boot_ci(means: list[float], seed: int = BOOT_SEED) -> list[float]:
    """Bootstrap over the per-boot means (reported: it carries the between-boot variance)."""
    m = np.array(means, float)
    r = np.random.default_rng(seed).choice(m, size=(N_BOOT, len(m))).mean(1)
    return [float(x) for x in np.percentile(r, [2.5, 97.5])]


def direct_final(d: dict) -> dict:
    """Check D's direct-estimation decision on top of check C's: the CI's upper |bound| is gated too."""
    d["ci_upper_abs"] = max(abs(d["ci"][0]), abs(d["ci"][1]))
    d["residual_ok"], d["half_width_ok"] = bool(d["residual_ok"]), bool(d["half_width_ok"])
    d["bound_ok"] = d["ci_upper_abs"] <= BOUND_MAX
    d["pass"] = bool(d["residual_ok"] and d["half_width_ok"] and d["bound_ok"])
    return d


# --------------------------------------------------------------------------- power check (pure)
def direct_power(P: dict, k_cal: int, k_eval: int, n: int, drift: float, runs: int, seed: int) -> dict:
    """r ~ N(drift, s^2 (1/K_cal + 1/K_eval)), half-width h_ref sqrt(n_ref / n); the three gates."""
    h = P["h_ref"] * (P["n_ref"] / n) ** 0.5
    sd = P["boot_sd_counts"] * (1 / k_cal + 1 / k_eval) ** 0.5
    r = np.abs(np.random.default_rng(seed).normal(drift, sd, runs))
    ok = (r <= RESID_MAX) & (h <= HALF_MAX) & (r + h <= BOUND_MAX)
    return {"k_cal": k_cal, "k_eval": k_eval, "sd_residual": float(sd), "half_width": float(h), "drift": drift,
            "p_pass": float(ok.mean()), "runs": runs}


def power_check(cal: dict, cfg: dict) -> dict:
    """check C's benign power check at check D's counts, the direct estimation's, and the single-op c_on
    variant. Correct = benign AND direct."""
    P, D = cfg["power_check"], cfg["procedure"]
    out = C.power_check(cal, cfg)
    n = D["direct_boots"] * D["ops_per_boot"]
    dp = P["direct_estimation"]
    kc = cfg["calibration"]["cm_on"]["boots"]
    runs = P["n_runs"]
    out["direct"] = {"correct": direct_power(dp, kc, D["direct_boots"], n, dp["drift_counts"], runs, 21),
                     "drift_sensitivity": direct_power(dp, kc, D["direct_boots"], n, dp["drift_sensitivity_counts"], runs, 22),
                     "single_boot_each_side": direct_power(dp, 1, 1, n, dp["drift_counts"], runs, 23)}
    se2, sr2, thr = cal["se2_q"] / 256, cal["sr2_q"] / 256, cal["k1"] * cal["mad"]
    base = out["rates_correct"]
    n_win = out["n_windows"]
    single = {}
    for i, s in enumerate(P["variants"]["single_op_c_on"]["shifts_counts"]):
        r = C.rates(se2, sr2, thr, shift_on=s)
        ben = C.simulate({"off": base["off"] | {"k_max": out["k_max"]["off"]}, "on": r["on"] | {"k_max": out["k_max"]["on"]}},
                         n_win, D["blocks_per_mode"], runs, 30 + i)
        dr = direct_power(dp, kc, D["direct_boots"], n, s, runs, 40 + i)
        single[str(s)] = {"benign_p_pass": ben["p_pass"], "direct_p_pass": dr["p_pass"],
                          "p_pass": ben["p_pass"] * dr["p_pass"], "p_block": r["on"]["p_judgement"]}
    out["single_op_c_on"] = single
    # the direct boots run many more windows than they read, and a margin rise or ALARM there is a FAIL
    ex = P["direct_estimation"]["exposure"]
    cm_on = cfg["calibration"]["cm_on"]
    bursts_boot = D["ops_per_boot"] / 61
    w_on = D["direct_boots"] * bursts_boot * cm_on["burst_s"] * ex["ops_per_s_on"] / (C.N_BLK * C.W)
    w_off = D["direct_boots"] * (D["ref_ops_direct"] / 61) * D["ref_burst_s"] * ex["ops_per_s_off"] / C.W
    r_on = C.rates(se2, sr2, thr, shift_on=ex["pessimistic_shift_counts"], n_mc=200_000)
    lam = (r_on["on"]["margin_rate_per_window"] + r_on["on"]["p_alarm_window"]) * w_on + base["off"]["margin_rate_per_window"] * w_off
    p_quiet = float(np.exp(-lam))
    out["direct_exposure"] = {"windows_on": w_on, "windows_off": w_off, "shift_counts": ex["pessimistic_shift_counts"],
                              "expected_events": lam, "p_no_margin_or_alarm": p_quiet}
    p_correct = out["correct"]["p_pass"] * out["direct"]["correct"]["p_pass"] * p_quiet
    out["p_correct_passes"] = p_correct
    subst = P["substitute_evidence"]
    out["discriminable"]["single_op_c_on"] = all(1 - v["p_pass"] >= 0.95 for v in single.values())
    out["not_discriminable_substitutes"] = {v: subst.get(v) for v, d in out["discriminable"].items() if not d}
    out["requirements"] = {"correct_passes": p_correct >= 0.95, "old_rule_fails": 1 - out["old_rule"]["p_pass"] >= 0.95,
                           **{f"{v}_fails_or_substituted": d or bool(subst.get(v))
                              for v, d in out["discriminable"].items()}}
    out["met"] = all(out["requirements"].values())
    return out


# --------------------------------------------------------------------------- reported only (pure)
def hits_predicted(windows_ops: list[list[dict]], cal: r3_ref.Calib) -> dict:
    """The kept ring ops through the bit-exact detector: every block alignment of each contiguous window.
    Each window is a clean history, so this is the block and per-op hit RATE, nothing about margin."""
    blocks, hits, ops, op_hits = 0, 0, 0, 0
    for w in windows_ops:
        for a in range(r3_ref.N_BLK):
            d = r3_ref.DetectorRef(cal)
            for o in w[a:]:
                x = d.op(o["b0"], True, o["t"])
                if a == 0:
                    ops += 1
                    op_hits += bool(x["op_hit"])
                if x.get("block"):
                    blocks += 1
                    hits += bool(x["block_hit"])
    return {"blocks": blocks, "block_hits": hits, "block_hit_rate": hits / max(blocks, 1), "ops": ops,
            "op_hits": op_hits, "op_hit_rate": op_hits / max(ops, 1)}


def drift_fit(refs: list[dict], seed: int = BOOT_SEED) -> dict:
    """refs: {t_s, mean, boot, name}. OLS slope (counts per hour) with a boot-resampled 95% CI."""
    t = np.array([r["t_s"] for r in refs], float) / 3600
    y = np.array([r["mean"] for r in refs], float)
    boots = sorted({r["boot"] for r in refs})
    idx = {b: [i for i, r in enumerate(refs) if r["boot"] == b] for b in boots}
    rng = np.random.default_rng(seed)
    s, skipped = [], 0
    for _ in range(N_BOOT):
        i = [k for b in rng.choice(boots, size=len(boots)) for k in idx[b]]
        if np.ptp(t[i]) == 0:
            skipped += 1
            continue
        s.append(np.polyfit(t[i], y[i], 1)[0])
    named = {r["name"]: r["mean"] for r in refs if r.get("name")}
    return {"n_refs": len(refs), "span_h": float(np.ptp(t)), "per_hour": float(np.polyfit(t, y, 1)[0]),
            "ci95_per_hour": [float(x) for x in np.percentile(s, [2.5, 97.5])], "skipped": skipped,
            "named_means": named, "same_boot_start_to_end": named["ref_end"] - named["ref_start"]
            if {"ref_start", "ref_end"} <= named.keys() else None}


# --------------------------------------------------------------------------- board
def burst(b, burst_s: float) -> dict:
    """Workload on, no host traffic, workload off, the ring. Raises RingFrozen if the ring froze."""
    from vlsi.r3.host import r3_hw
    from vlsi.r3.host.freeze_runs import frozen_window
    b.set_workload(True)
    time.sleep(burst_s)
    b.set_workload(False)
    o = b.rd(r3_hw.R_OPS)
    for _ in range(1000):                        # bounded (RC-R3-17): a workload that never stops raises, never hangs
        if (o2 := b.rd(r3_hw.R_OPS)) == o:
            break
        o = o2
    else:
        raise RuntimeError("ops still counting 1000 reads after the workload was switched off")
    if b.status().state == "ALARM":              # ALARM entry closed DIAG: re-open to save the frozen window
        b.diag(True)
    fz = frozen_window(b)
    if fz["frozen"]:
        raise RingFrozen(f"by_margin_q {fz['by_margin_q']}")
    recs = fz["window"]
    assert len(recs) == 64 and all(recs[i + 1]["seq"] == recs[i]["seq"] + 1 for i in range(63)), "ring not contiguous"
    return window_of(recs, b.rd(r3_hw.R_FUC) & 0x3F)


def bursts(b, n_ops: int, burst_s: float, drop: int, cm: bool) -> tuple[list[dict], dict]:
    """Bursts until n_ops ops are kept; ops recomputed on the whole set (g is per boot)."""
    win, res = [], {"ops": []}
    while len(res["ops"]) < n_ops:
        win.append(burst(b, burst_s))
        res = ops_of(win, cm, drop)
        assert res["bad"] + res["t_bad"] <= 200, f"too many bad ops: {res['bad']} bad, {res['t_bad']} bad T"
    res["ops"] = res["ops"][:n_ops]             # the same cut direct_eval re-derives
    return win, res


def counters(b) -> dict:
    from vlsi.r3.host import r3_hw
    return {k: b.rd(r) for k, r in (("ops", r3_hw.R_OPS), ("rel", r3_hw.R_REL), ("sup", r3_hw.R_SUP),
                                    ("alarm", r3_hw.R_ALARM_CNT), ("margin", r3_hw.R_MARGIN_CNT))}


def registers(b, cal: r3_ref.Calib) -> dict:
    """Reported (A2): what of the loaded CALIB reads back: public thr, and the digest over its bytes."""
    from vlsi.r3.host import gen_r3_consts, r3_hw
    chip = b.rd_bytes(r3_hw.R_CFG, 32)
    return {"thr": b.rd(r3_hw.R_THR), "thr_expected": cal.k1 * cal.mad, "cfg_digest": chip.hex(),
            "cfg_digest_match": chip == r3_ref.config_digest(gen_r3_consts.rtl_hash(), cal)}


def con_boot(R, cal0: r3_ref.Calib, n: int, P: dict, i: int) -> dict:
    """c_on boot: CALIB without c_on -> TRUSTED -> VERDICT DEGRADED (CM on, output closed, no rungs)."""
    from vlsi.r3.host import r3_hw
    R.boot(R.prod, R.helper)
    b = R.board
    a = b.ctl(r3_ref.CTL_CALIB, cal0.arg())
    assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
    b.wait_state("TRUSTED", 2.0)
    b.diag(True)
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
    assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
    b.wait_state("DEGRADED", 2.0)
    st = b.status()
    assert st.cm and st.calibrated and not st.out_open, st.raw
    c0, t0 = counters(b), time.time()
    win, res = bursts(b, n, P["burst_s"], P["drop_last"], True)
    c1, st = counters(b), b.status()
    b0 = [o["b0"] for o in res["ops"]]
    return {"boot": i, "res": res, "mean": float(np.mean(b0)), "n": len(b0), "wall_s": time.time() - t0,
            "state_after": st.state, "out_open": st.out_open, "cm": st.cm,
            "released_delta": c1["rel"] - c0["rel"], "alarm_delta": c1["alarm"] - c0["alarm"],
            "margin_delta": c1["margin"] - c0["margin"], "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "windows": win}


def con_capture(R, cal0: r3_ref.Calib, P: dict, rec: C.Recorder) -> dict:
    """c_on from K fresh DEGRADED boots, more boots while the half-width bound is missed (cap)."""
    boots = []
    f = None
    while True:
        i = len(boots)
        x = con_boot(R, cal0, P["ops_per_boot"], P, i)
        rec.append({"kind": "con_boot"} | {k: v for k, v in x.items() if k != "res"}
                   | {"guards": {k: x["res"][k] for k in ("g", "bad", "t_bad", "anchor_match", "bad_frac", "t_ok_frac", "period_resid_max")}})
        boots.append(x)
        print(f"c_on boot {i}: mean {x['mean']:.3f} n {x['n']}", flush=True)
        if len(boots) >= P["boots"]:
            ops = [o for z in boots for o in z["res"]["ops"]]
            f = rule_v2.con_fit(ops)
            if (f["half_width_ok"] and len(ops) >= P["min_ops"]) or len(ops) >= P["max_ops"]:
                break
    means = [z["mean"] for z in boots]
    gd = {"boots": len(boots), "means": means, "boot_sd": float(np.std(means, ddof=1)), "boot_ci95": boot_ci(means),
          "all_degraded_cm_closed": all(z["state_after"] == "DEGRADED" and z["cm"] and not z["out_open"] for z in boots),
          "released_delta": sum(z["released_delta"] for z in boots), "alarm_delta": sum(z["alarm_delta"] for z in boots),
          "margin_delta": sum(z["margin_delta"] for z in boots),
          "anchor_match_min": min(z["res"]["anchor_match"] for z in boots),
          "t_ok_frac_min": min(z["res"]["t_ok_frac"] for z in boots), "bad_frac_max": max(z["res"]["bad_frac"] for z in boots),
          "period_resid_max": max(z["res"]["period_resid_max"] for z in boots),
          "mean_t": float(np.mean([o["t"] for z in boots for o in z["res"]["ops"]]))}
    f["guard"] = gd
    f["t_ok"] = gd["anchor_match_min"] >= ANCHOR_MIN and gd["t_ok_frac_min"] >= T_OK_MIN
    f["pass"] = bool(f["half_width_ok"] and f["residual_ok"] and f["t_ok"] and gd["all_degraded_cm_closed"]
                     and gd["bad_frac_max"] <= P["max_bad_frac"] and not gd["released_delta"] and not gd["alarm_delta"]
                     and not gd["margin_delta"] and len(ops) >= P["min_ops"])
    return f


def saved_state(b) -> dict | None:
    """check C's snapshot, with DIAG re-opened first: an ALARM closes it and the provenance must be saved."""
    if b is None:
        return None
    try:
        b.diag(True)
    except Exception:                            # noqa: BLE001 -- the snapshot records each failed read
        pass
    return C.snapshot(b)


def _git(*a: str) -> str:
    """Fail closed (RC-R3-8): a failed git call raises. It returned "" before, and an empty git_sha stamped a result."""
    r = subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(a)} failed, rc {r.returncode}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def head_sha() -> str:
    """HEAD as 40 hex digits, or raise: the one source of a git_sha stamp."""
    s = _git("rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", s):
        raise RuntimeError(f"git HEAD {s!r} is not a 40-hex SHA")
    return s


def preflight(cfg: dict) -> str | None:
    """Reason to refuse a board run, or None."""
    if _git("status", "--porcelain", "--untracked-files=no"):
        return "tracked files modified; the run needs a committed tree"
    if not C.LOCK.exists() or json.loads(C.LOCK.read_text()).get("owner") != os.environ.get("ZT_BOARD_LOCK_OWNER"):
        return f"{C.LOCK} must exist and be held by ZT_BOARD_LOCK_OWNER"
    if hashlib.sha256((REPO / cfg["bitstream"]).read_bytes()).hexdigest() != cfg["bitstream_sha256"]:
        return "not the registered bitstream"
    return None


def calibrate(cfg: dict) -> int:
    from vlsi.r3.host import hw_stages
    why = preflight(cfg)
    if why:
        print("REFUSED:", why)
        return 2
    if CAL_PATH.exists():
        print(f"REFUSED: {CAL_PATH} exists: one calibration session for check D")
        return 2
    Pc = cfg["calibration"]
    R = hw_stages.Run(REPORTS / "r3_cm_check_d_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    rec = C.Recorder(REPORTS / f"r3_cm_check_d_calib_{SHA16}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl")
    stamp = {"git_sha": head_sha(), "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest()}
    rec.append({"kind": "start", **stamp, "bitstream_sha256": cfg["bitstream_sha256"]})
    hw_stages.enrolment(R)
    out = {"rule": "v2", "check": "r3_cm_check_d", **stamp, "tier": cfg["tier"], "board_serial": hw_stages.BOARD_SERIAL,
           "bitstream": cfg["bitstream"], "bitstream_sha256": cfg["bitstream_sha256"], "attack_data_used": False,
           "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "boots": []}
    rule_v2.capture_off(R, Pc["cm_off"]["off_boots"], Pc["cm_off"]["off_secs"], out)
    out["fit"] = rule_v2.fit(out)
    calib = out["fit"]["calib"]
    rec.append({"kind": "cm_off_fit", **{k: calib[k] for k in ("median", "k1", "se2_q", "sr2_q")},
                "boot_medians": out["fit"]["boot_medians"]})
    print("CM-off fit", calib, flush=True)
    f = con_capture(R, r3_ref.Calib.from_json(calib), Pc["cm_on"], rec)
    R.board.close()
    out["con"] = f
    if f["pass"]:
        calib["con_q"] = f["con_q"]
    else:                                        # pre-registered STOP: no c_on, nothing registrable
        out["con_stop"] = "c_on bound not met: STOP and report, nothing tuned"
    out |= calib
    tmp = CAL_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(out), newline="\n")
    os.replace(tmp, CAL_PATH)
    rec.append({"kind": "end", "pass": f["pass"], "c_on": f["c_on"], "half_width": f["ci"]["half_width"],
                "worst_bin_residual": f["worst_bin_residual"], "guard": f["guard"], "t_ok": f["t_ok"]})
    print(json.dumps({"pass": f["pass"], "median": out["median"], "thr": out["k1"] * out["mad"], "c_on": f["c_on"],
                      "con_q": out.get("con_q"), "n": f["n_ops"], "half_width": f["ci"]["half_width"],
                      "residual_by_t_bin": f["residual_by_t_bin"], "guard": f["guard"]}))
    return 0 if f["pass"] else 1


def ref_block(b, n: int, P: dict, name: str, sm=None) -> dict:
    """A CM-off reference block (state TRUSTED, CALIB loaded): sysmon only at its boundaries."""
    from vlsi.r3.host.regime_char import _try_read, env_between
    _try_read(sm)
    t0 = time.time()
    try:
        win, res = bursts(b, n, P["ref_burst_s"], P["drop_last"], False)
    except RingFrozen as exc:                    # a reference is reported only: a frozen ring has no data
        return {"name": name, "n": 0, "mean": None, "t0": t0, "frozen": str(exc), "state": b.status().state}
    t1 = time.time()
    _try_read(sm)
    temp, vcc, nr = env_between(sm, t0, t1)
    b0 = [o["b0"] for o in res["ops"]]
    dev_ok = sum(d == abs(v - P["_median"]) for w in win for v, d in zip(w["b0"], w["dev"]))
    n_rec = sum(len(w["b0"]) for w in win)
    return {"name": name, "n": len(b0), "mean": float(np.mean(b0)), "t0": t0, "wall_s": t1 - t0, "bad": res["bad"], "frozen": False,
            "temp": temp, "vcc": vcc, "n_sysmon": nr, "dev_median_match_frac": dev_ok / n_rec,
            "state": b.status().state}


def direct_boot(R, cal: r3_ref.Calib, i: int, P: dict) -> dict:
    """Fresh boot, CALIB with c_on: CM-off reference in TRUSTED, then CM-on ops in DEGRADED (output open)."""
    from vlsi.r3.host import r3_hw
    R.boot(R.prod, R.helper)
    b = R.board
    a = b.ctl(r3_ref.CTL_CALIB, cal.arg())
    assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
    b.wait_state("TRUSTED", 2.0)
    b.diag(True)
    x = {"boot": i, "registers": registers(b, cal), "t_boot": time.time()}
    c0 = counters(b)
    ev0 = b.rd(r3_hw.R_EV_CNT)
    try:
        x["ref"] = ref_block(b, P["ref_ops_direct"], P, f"direct{i}")
        c1 = counters(b)
        a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
        assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
        b.wait_state("DEGRADED", 2.0)
        win, res = bursts(b, P["ops_per_boot"], P["burst_s"], P["drop_last"], True)
        x |= {"windows": win, "res": res, "frozen": False}
    except RingFrozen as exc:
        x |= {"windows": [], "res": {"ops": []}, "frozen": str(exc)}
        c1 = c0
    c2, st = counters(b), b.status()
    if st.state == "ALARM":                      # ALARM entry closed DIAG: re-open to save the provenance
        b.diag(True)
    ev_n, evs = b.events(ev0)
    x |= {"state_after": st.state, "cm": st.cm, "out_open": st.out_open, "ops_on": (c2["ops"] - c1["ops"]) & 0xFFFFFFFF,
          "released_on": c2["rel"] - c1["rel"], "suppressed_on": c2["sup"] - c1["sup"], "alarm_delta": c2["alarm"] - c0["alarm"],
          "margin_delta": c2["margin"] - c0["margin"], "ev_cnt": ev_n, "ev_delta": ev_n - ev0, "events": evs,
          "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return x


def direct_eval(boots: list[dict], c_on: float, cfg: dict) -> dict:
    """The decision over the pooled ops of the direct boots. Pure: `run` and `analyze` both call it."""
    P = cfg["procedure"]
    cm_on = cfg["calibration"]["cm_on"]
    ops = [o for z in boots for o in ops_of(z["windows"], True, cm_on["drop_last"])["ops"][:P["ops_per_boot"]]]
    if not ops:
        return {"pass": False, "n_ops": 0, "reason": "no ops", "boot_guards_ok": False}
    d = direct_final(C.direct_decide(np.array([o["b0"] for o in ops], float), [o["t"] for o in ops], c_on))
    per = [ops_of(z["windows"], True, cm_on["drop_last"]) for z in boots if z["windows"]]
    means = [float(np.mean([o["b0"] for o in p["ops"][:P["ops_per_boot"]]])) for p in per]
    d["boots"] = len(boots)
    d["boot_means"] = means
    d["boot_sd"] = float(np.std(means, ddof=1)) if len(means) > 1 else None
    d["residual_boot_ci95_reported"] = [x - c_on for x in boot_ci(means)] if len(means) > 1 else None
    d["min_ops_ok"] = len(ops) >= DIRECT_MIN_OPS
    d["boot_guards_ok"] = all(z["state_after"] == "DEGRADED" and z["cm"] and z["out_open"] and not z["frozen"]
                              and not z["alarm_delta"] and not z["margin_delta"] for z in boots)
    d["t_ok"] = (min(p["anchor_match"] for p in per) >= ANCHOR_MIN and min(p["t_ok_frac"] for p in per) >= T_OK_MIN)
    d["bad_frac_max"] = max(p["bad_frac"] for p in per)
    d["mean_t"] = float(np.mean([o["t"] for o in ops]))
    d["pass"] = bool(d["pass"] and d["min_ops_ok"] and d["boot_guards_ok"] and d["t_ok"]
                     and d["bad_frac_max"] <= cm_on["max_bad_frac"])
    return d


def schr_frame(b, V) -> dict:
    """One SCHR v3 frame through the R2 verifier path; never raises (recorded)."""
    try:
        ack, frame = b.schr(V.issue())
        if not frame:
            return {"accepted": False, "error": f"no frame, ack {ack['status']}"}
        r = V.verify(frame)
        out = {"accepted": r.accepted, "reason": r.reason, "frame": frame.hex()}
        if r.record:
            out |= {"counter": r.record.counter, "window_seq": r.record.window_seq, "det": r.record.detection_state,
                    "severity": r.record.severity, "controller": r.record.controller_state}
        return out
    except Exception as exc:                      # noqa: BLE001 -- recorded, judged by the criterion
        return {"accepted": False, "error": f"{type(exc).__name__}: {exc}"}


def benign_block(b, rec: C.Recorder, i: int, cm: bool, block_s: float, ev_seen: int, V, stamp: dict) -> tuple[dict, int]:
    """One VERDICT-driven block with NO host traffic while ops run; everything read at its end."""
    from vlsi.r3.host import r3_hw
    from vlsi.r3.host.freeze_runs import frozen_window
    want = "DEGRADED" if cm else "TRUSTED"
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED if cm else r3_ref.V_TRUSTED]))
    landed = b.wait_state(want, 2.0).state
    c0 = counters(b)
    b.set_workload(True)
    time.sleep(block_s)
    b.set_workload(False)
    o = b.rd(r3_hw.R_OPS)
    while (o2 := b.rd(r3_hw.R_OPS)) != o:
        o = o2
    st, c1 = b.status(), counters(b)
    if st.state == "ALARM":                       # ALARM entry closed DIAG: re-open to save the provenance
        b.diag(True)
    ev_n, evs = b.events(ev_seen)
    fz = frozen_window(b)
    x = {"block": i, "cm": cm, "verdict_ack": a["status"], "verdict_mac_ok": a["ack_mac_ok"], "landed": landed,
         "states": [st.state], "cm_bits": [st.cm], "polls": 0, "ops": (c1["ops"] - c0["ops"]) & 0xFFFFFFFF,
         "alarm_delta": c1["alarm"] - c0["alarm"], "margin_delta": c1["margin"] - c0["margin"],
         "released": c1["rel"] - c0["rel"], "suppressed": c1["sup"] - c0["sup"], "events": evs, "ev_cnt": ev_n,
         "ev_delta": ev_n - ev_seen, "frozen": fz["frozen"], "window": window_of(fz["window"], b.rd(r3_hw.R_FUC) & 0x3F),
         "schr": schr_frame(b, V), "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    rec.append({"kind": "block", **stamp} | x)
    return x, ev_n


def schr_ok(blocks: list[dict]) -> bool:
    return all(x["schr"].get("accepted") and all(e.get("op", 0) <= x["schr"]["window_seq"] for e in x["events"]) for x in blocks)


def run(cfg: dict) -> int:
    from vlsi.r3.host import hw_stages, r3_hw, sim_verify
    from vlsi.r3.host.regime_char import Sysmon
    why = preflight(cfg)
    if why:
        print("REFUSED:", why)
        return 2
    P = dict(cfg["procedure"]) | {k: cfg["calibration"]["cm_on"][k] for k in ("burst_s", "drop_last", "max_bad_frac")}
    cal_path = Path(hw_stages.lookup_calibration(hw_stages.BOARD_SERIAL, cfg["bitstream_sha256"], section="r3_detector"))
    calj = json.loads(cal_path.read_text())
    if cal_path.resolve() != CAL_PATH.resolve() or calj.get("check") != "r3_cm_check_d" or not calj.get("con_q"):
        print(f"REFUSED: {cal_path} is not check D's calibration")
        return 2
    if not _git("ls-files", _rel(CAL_PATH)):
        print(f"REFUSED: {CAL_PATH} is not committed")
        return 2
    pc_pre = power_check(calj, cfg)
    if not pc_pre["met"]:
        print("REFUSED: the power check is not met:", pc_pre["requirements"])
        return 2
    cal = r3_ref.Calib.from_json(calj)
    P["_median"] = cal.median
    c_on = cal.con_q / 256
    stamp = {"git_sha": head_sha(), "batch_nonce": secrets.token_hex(8)}
    R = hw_stages.Run(REPORTS / "r3_cm_check_d_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    raw = REPORTS / f"r3_cm_check_d_{SHA16}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    rec = C.Recorder(raw)
    put = lambda kind, x: rec.append({"kind": kind, **stamp} | x)
    put("start", {"bitstream_sha256": cfg["bitstream_sha256"], "calibration": _rel(cal_path),
                  "calibration_sha256": hashlib.sha256(cal_path.read_bytes()).hexdigest(),
                  "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(),
                  "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "c_on": c_on,
                  "power_check": pc_pre})
    hw_stages.enrolment(R)
    sm = None

    def stop(phase: str) -> int:                 # any FAIL stops the run: saved, nothing tuned
        put("verdict", {"verdict": "FAIL", "stopped_at": phase, "final_snapshot": saved_state(R.board)})
        print(json.dumps({"verdict": "FAIL", "stopped_at": phase, **stamp}))
        return 1
    try:
        fc1 = C.fail_closed_uncal(R, P)
        put("fail_closed_uncal", fc1)
        if not fc1["pass"]:
            return stop("fail_closed_uncal")
        fc2 = C.fail_closed_no_con(R, cal, P)
        put("fail_closed_no_con", fc2)
        if not fc2["pass"]:
            return stop("fail_closed_no_con")
        boots: list[dict] = []
        while True:
            x = direct_boot(R, cal, len(boots), P)
            put("direct_boot", {k: v for k, v in x.items() if k != "res"})
            boots.append(x)
            print(f"direct boot {x['boot']}: ref {x.get('ref', {}).get('mean')} n_on {len(x['res']['ops'])} "
                  f"ev {x['ev_delta']} state {x['state_after']} frozen {x['frozen']}", flush=True)
            if x["frozen"] or x["state_after"] != "DEGRADED":
                break
            if len(boots) >= P["direct_boots"]:
                d = direct_eval(boots, c_on, cfg)
                if d["half_width_ok"] or d["n_ops"] >= P["max_ops"]:
                    break
        de = direct_eval(boots, c_on, cfg)
        put("direct_estimation", de)
        if not de["pass"]:
            return stop("direct_estimation")
        L = hw_stages.calibrate_load(R)
        put("calibration_load", {"lines": L})
        if not all(l["verdict"] == "PASS" for l in L):
            return stop("calibration_load")
        b = R.board
        b.diag(True)
        try:
            sm = Sysmon()
        except Exception as exc:                  # noqa: BLE001 -- pre-registered: changes nothing
            put("sysmon_unavailable", {"error": f"{type(exc).__name__}: {exc}"})
            sm = None
        V = sim_verify.Verifier(hw_stages.DEVICE_ID, R.response)
        V.register(b.rd_bytes(r3_hw.R_CFG, 32))
        a = b.ctl(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", max(0, V.store.last_counter(hw_stages.DEVICE_ID))))
        assert a["status"] == r3_ref.ACK_EXECUTED, a
        put("ref", ref_block(b, P["ref_ops_benign"], P, "ref_start", sm) | {"registers": registers(b, cal)})
        blocks, ev_seen, stopped = [], b.events(0)[0], False
        for i in range(2 * P["blocks_per_mode"]):
            if i == P["blocks_per_mode"]:         # middle: CM off, after a CM-on block
                a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
                b.wait_state("TRUSTED", 2.0)
                put("ref", ref_block(b, P["ref_ops_benign"], P, "ref_mid", sm))
            x, ev_seen = benign_block(b, rec, i, bool(i % 2), P["block_s"], ev_seen, V, stamp)
            blocks.append(x)
            if x["states"] != ["DEGRADED" if x["cm"] else "TRUSTED"] or x["alarm_delta"] or x["landed"] != x["states"][0]:
                put("stop", {"reason": "a block left its state or ALARMed", "block": i})
                stopped = True
                break
        ben = C.evaluate_benign(blocks, pc_pre["k_max"], P)
        ben["schr_ok"] = schr_ok(blocks)
        ben["pass"] = bool(ben["pass"] and ben["schr_ok"] and not stopped)
        put("benign", ben)
        if not ben["pass"]:
            return stop("benign")
        a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
        b.wait_state("TRUSTED", 2.0)
        put("ref", ref_block(b, P["ref_ops_benign"], P, "ref_end", sm))
        a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
        b.wait_state("DEGRADED", 2.0)
        pc = C.positive_control(b, rec, P)
        pc["pass"] = (pc["alarm_cnt_delta"] == P["pc_runs"] * P["pc_n"]
                      and all(r["onset_to_alarm_us"]["n"] >= P["pc_n"] for r in pc["runs"]))
        put("positive_control", pc)
        if not pc["pass"]:
            return stop("positive_control")
        b.set_workload(False)
        put("pc_snapshot", {"final_snapshot": C.snapshot(b)})
        if sm:
            sm.close()
            sm = None
        # the PC's ALARMs froze the ring until reset: the session's last reference takes a fresh boot
        R.boot(R.prod, R.helper)
        b = R.board
        a = b.ctl(r3_ref.CTL_CALIB, cal.arg())
        assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
        b.wait_state("TRUSTED", 2.0)
        b.diag(True)
        put("ref", ref_block(b, P["ref_ops_benign"], P, "ref_after_pc") | {"boot": "after_pc"})
        put("verdict", {"verdict": "PASS"})
        print(json.dumps({"verdict": "PASS", **stamp}))
    except BaseException as exc:
        put("abort", {"error": f"{type(exc).__name__}: {exc}", "snapshot": saved_state(R.board)})
        put("verdict", {"verdict": "FAIL", "stopped_at": "exception"})
        raise
    finally:
        if sm:
            sm.close()
        if R.board:
            try:
                R.board.set_workload(False)
                R.board.close()
            except Exception as exc:              # noqa: BLE001 -- a dead link must not lose the result file
                print(f"board close failed: {type(exc).__name__}: {exc}")
        try:
            print(finish(raw))
        except Exception as exc:                  # noqa: BLE001 -- the raw record is safe: analyze re-derives
            print(f"finish failed: {type(exc).__name__}: {exc}; re-derive with: analyze {raw}")
    return 0


def finish(jsonl: Path) -> str:
    """The result file, re-derived from the raw record alone."""
    cfg = json.loads(CFG_PATH.read_text())
    recs = [json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    start = recs[0]
    assert start["kind"] == "start" and all(r.get("batch_nonce") in (None, start["batch_nonce"]) for r in recs), "records of another run"
    calj = json.loads((REPO / start["calibration"]).read_text())
    cal = r3_ref.Calib.from_json(calj)
    c_on = cal.con_q / 256
    drop = cfg["calibration"]["cm_on"]["drop_last"]
    boots = [r for r in recs if r["kind"] == "direct_boot"]
    out = {"check": "r3_cm_check_d", "config": "config/r3_cm_check_d.json", "tier": cfg["tier"],
           "raw": _rel(jsonl), "run_git_sha": start["git_sha"], "batch_nonce": start["batch_nonce"],
           "calibration": start["calibration"], "c_on": c_on, "median": cal.median, "thr": cal.k1 * cal.mad,
           "power_check": start["power_check"]}
    for r in recs:
        if r["kind"] in ("fail_closed_uncal", "fail_closed_no_con", "direct_estimation", "benign", "positive_control",
                         "calibration_load", "verdict", "abort", "stop"):
            out[r["kind"]] = {k: v for k, v in r.items() if k not in ("kind", "git_sha", "batch_nonce")}
    blocks = [r for r in recs if r["kind"] == "block"]
    # contiguous ops per ring window, T from the boot's g
    wins = [k for z in boots for k in ops_of(z["windows"], True, drop)["by_window"]]
    pred = hits_predicted(wins, cal) if wins else None
    b0 = np.array([o["b0"] for w in wins for o in w], float)
    residual = float(b0.mean() - c_on) if len(b0) else None
    gauss = C.rates(cal.se2_q / 256, cal.sr2_q / 256, cal.k1 * cal.mad, shift_on=residual) if residual is not None else None
    on_blocks = [x for x in blocks if x["cm"]]
    obs = {"direct": {"ops": sum(z["ops_on"] for z in boots), "ev_delta": sum(z["ev_delta"] or 0 for z in boots),
                      "suppressed": sum(z["suppressed_on"] for z in boots)},
           "benign_on": {"ops": sum(x["ops"] for x in on_blocks), "ev_delta": sum(x["ev_delta"] for x in on_blocks),
                         "suppressed": sum(x["suppressed"] for x in on_blocks)}}
    if pred:
        pop = max(obs["direct"]["ops"], 1) + obs["benign_on"]["ops"]
        out["a2_hits_reported"] = {"observed": obs, "predicted_from_ring_rate": pred,
                                   "predicted_block_hits_at_observed_ops": pred["block_hit_rate"] * pop / r3_ref.N_BLK,
                                   "gaussian_at_measured_residual": {"residual": residual, "p_block": gauss["on"]["p_judgement"],
                                                                     "p_per_op": gauss["on"]["p_per_op_gate"],
                                                                     "expected_block_hits": gauss["on"]["p_judgement"] * pop / r3_ref.N_BLK}}
    out["a2_calib_registers_reported"] = {
        "boots": len(boots), "thr_match": all(z["registers"]["thr"] == z["registers"]["thr_expected"] for z in boots),
        "cfg_digest_match": all(z["registers"]["cfg_digest_match"] for z in boots),
        "dev_median_match_frac_min": min((z["ref"]["dev_median_match_frac"] for z in boots if z.get("ref", {}).get("mean") is not None), default=None),
        "note": "c_on has no read path of its own: the digest covers its bytes"}
    refs = [{"t_s": z["ref"]["t0"], "mean": z["ref"]["mean"], "boot": str(z["boot"])} for z in boots if z.get("ref", {}).get("mean") is not None]
    t0 = refs[0]["t_s"] if refs else None
    named = [r for r in recs if r["kind"] == "ref" and r["mean"] is not None]
    refs += [{"t_s": r["t0"], "mean": r["mean"], "boot": r.get("boot", "benign"), "name": r["name"]} for r in named]
    if len(refs) >= 3:
        for r in refs:
            r["t_s"] -= t0
        dr = drift_fit(refs)
        dr["ref_minus_median"] = float(np.mean([r["mean"] for r in refs]) - cal.median)
        dr["sysmon_at_refs"] = [{k: r.get(k) for k in ("name", "temp", "vcc")} for r in named]
        out["drift_reported"] = dr
    if on_blocks:
        live = [x for x in blocks if not x["frozen"]]   # a frozen ring holds the event's window, not this block's
        last = [o for x in live if x["cm"] for o in x["window"]["b0"][1:-drop]] or [float("nan")]
        off = [o for x in live if not x["cm"] for o in x["window"]["b0"][1:-drop]]
        out["age_reported"] = {"block_end_on_mean": float(np.mean(last)), "minus_c_on": float(np.mean(last)) - c_on, "n": len(last),
                               "minus_direct_mean": float(np.mean(last) - b0.mean()) if len(b0) else None,
                               "block_end_off_mean": float(np.mean(off)) if off else None}
    pc = out.get("positive_control")
    if pc:
        tr = [r for r in recs if r["kind"] == "pc_trial"]
        out["pc_over_0_52ms_estimate_info"] = [t for t in tr if t["onset_to_alarm_us"] > 520]
        out["pc_gate_silent_before_alarm"] = sum(t["onset_to_gate_us"] is None for t in tr)
    out["provenance_events"] = [{"block": x["block"], "cm": x["cm"], "events": x["events"],
                                 "schr": {k: x["schr"].get(k) for k in ("accepted", "reason", "counter", "window_seq", "det", "severity", "error")}}
                                for x in blocks if x["events"]]
    out["schr_frames"] = {"blocks": len(blocks), "accepted": sum(bool(x["schr"].get("accepted")) for x in blocks)}
    p = RESULTS / f"{head_sha()[:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_check_d.json"
    p.write_text(json.dumps(out, indent=1, default=str) + "\n", newline="\n")
    return _rel(p)


def main(argv: list[str]) -> int:
    cfg = json.loads(CFG_PATH.read_text())
    cmd = argv[0] if argv else ""
    if cmd == "power":
        cal = json.loads(Path(argv[1]).read_text()) if len(argv) > 1 else cfg["power_check"]["stand_in_calibration"]
        pc = power_check(cal.get("calib", cal), cfg)
        print(json.dumps(pc, indent=1))
        return 0 if pc["met"] else 1
    if cmd == "calibrate":
        return calibrate(cfg)
    if cmd == "run":
        return run(cfg)
    if cmd == "analyze":
        print(finish(Path(argv[1]).resolve()))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
