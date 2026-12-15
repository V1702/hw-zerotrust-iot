"""EXPLORATORY - not a gate. Operating characteristics of the DRAFT pre-regs for L-07 (#8), L-08 (#9) and L-09 (#10) (C-09, #30).

    python -m vlsi.r3.host.prereg_oc_reverify [--dry DIR] [--n-sim N] [--cm-runs N]

One entry per re-verification check. A statistical gate is RUNNABLE iff P(PASS | registered minimum effect) >= 0.90 and
P(PASS | null) <= 0.05 (RC-R3-1 form, >= 10,000 simulations). A deterministic gate has no probability: its OC is a planted-bad
fixture that must FAIL plus a good fixture that must PASS. Tier: SW-SYNTHETIC planted effects on MEASURED-HW noise taken
from 6698a72d (leg 1, check D); the new bitstream's own noise is not known before L-07.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from vlsi.r3.host import benign_24h as BN
from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import check_e_oc as EO
from vlsi.r3.host import drift_char as DC
from vlsi.r3.host import drift_joint as DJ
from vlsi.r3.host import drift_legs as DL
from vlsi.r3.host import drift_oc
from vlsi.r3.host import drift_v4 as DV
from vlsi.r3.host import oc_common as O
from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host import reverify_l07 as R
from vlsi.r3.host import validate_stamps as V

SEED = 20261207
TIER = "SW-SYNTHETIC planted effects on MEASURED-HW noise from 6698a72d (leg 1, check D); the new bitstream's noise is unmeasured"
LABEL = "OC of DRAFT pre-regs; not a gate"
CONFIGS = ("r3_reverify_l07.json", "r3_cm_check_c_v2.json", "r3_cm_check_d_v2.json", "r3_drift_legs_v4.json", "r3_benign_24h.json")
DIFF_SCALE = math.sqrt(2.0)          # b0_diff = ring - reference ring: two independent rings -> sqrt(2) x one ring's noise (conservative)
CLUSTER_LENS = (1, 2, 3, 5, 10)


# ----------------------------------------------------------------------------- noise (real data: committed 6698a72d records)
def _temp_model(g: dict) -> dict:
    raw = [json.loads(r) for r in (V.REPO / S.X.RAW).read_text(encoding="utf-8").splitlines()]
    env = {r["t_s"] / 3600: r["env"]["temp_c"] for r in raw if r.get("kind") == "readout"}
    t, T = g["t"], np.array([env[x] for x in g["t"]], float)
    mm, keep = np.floor(t * 60).astype(int), t >= S.WARM_H + 0.5
    u = np.unique(mm[keep])
    m = np.array([T[keep & (mm == i)].mean() for i in u])
    x = u / 60
    r = m - np.polyval(np.polyfit(x, m, 2), x)
    phi = float(np.clip(r[:-1] @ r[1:] / (r @ r), 0.05, 0.999))
    return {"sd_c": float(r.std()), "tau_min": float(np.clip(-1.0 / math.log(phi), 5.0, 240.0)), "lsb_c": 0.1230, "k": 0.42}


def load_noise() -> dict:
    """Leg 1 minute residuals and temperature, and check D readout residuals (CM-on and CM-off), scaled to b0_diff."""
    g = S.leg1()
    d = DC.load_check_d()
    on = [x * DIFF_SCALE for x in drift_oc.residuals_at(d["on_segs"], d["on_period_s"], drift_oc.PERIOD_S)[0]]
    off = [x * DIFF_SCALE for x in drift_oc.residuals_at(d["off_segs"], d["off_period_s"], drift_oc.PERIOD_S)[0]]
    k = S.det_consts()
    return {"leg1_resid": P.leg1_minute_resid(g["t"], g["y"]) * DIFF_SCALE,
            "check_e": {"t": g["t"], "y": g["y"], "st": EO.stream_of(g["by_window"], k), "k": k, "by_window": g["by_window"]},
            "delta_stats": DV.scale_delta_stats(DJ.window_stats(d["on_windows"], DL.em_model()[0]), DIFF_SCALE),
            "drift": {"cm_on": (on, DC.BLOCKS["on"]), "cm_off": (off, DC.BLOCKS["off"])},
            "temp_model": _temp_model(g),
            "sources": {"leg1_raw_sha256": g["sha256"], "leg1": "MEASURED-HW 6698a72d leg 1 minute residuals, one quadratic removed",
                        "check_d": "MEASURED-HW 6698a72d check D readout residuals (CM-on 27 s, CM-off 600 s segments)",
                        "temperature": "leg 1 env.temp_c, quadratic removed; AR(1) sd and correlation time",
                        "scale": f"x sqrt(2) = {DIFF_SCALE:.6f}: b0_diff has two independent rings' noise (conservative; no reference-ring noise is measured yet)"}}


# ----------------------------------------------------------------------------- fixtures for the deterministic gates
def _lock() -> dict:
    """17 rings, 51 loop LUTs (3 each), 68 pins (4 each), 13 fixed routes (one on 13 of the rings)."""
    rings = [str(i) for i in range(16)] + ["u_ref"]
    return {r: {"luts": [f"SLICE_X{i}Y{j}/A6LUT" for j in range(3)], "pins": [f"I{j}" for j in range(4)],
                "routes": [f"route{i}"] if i < 13 else []} for i, r in enumerate(rings)}


def _sha(variant: str = "bitstream_sha256") -> str:
    return R.load_config()[variant]


def _fc() -> list[dict]:
    return [r | {"bitstream_sha256": _sha()} for r in [{"rule": "uncal_refused", "ack": "REFUSED", "ack_mac_ok": True, "state": "QUARANTINED", "out_open": 0, "ct_released_delta": 0},
            {"rule": "no_con", "ack": "EXECUTED", "state": "DEGRADED", "cm_bit": 1, "calibrated": 1, "out_open": 0, "ct_released_delta": 0, "ops": 100},
            {"rule": "unlocked_calib_refused", "ack": "REFUSED", "ack_mac_ok": True, "calibrated": 0, "out_open": 0, "pn_lock": 1}]]


def _progs(n: int = 24) -> list[dict]:
    return [{"programming": i, "bitstream_sha256": _sha(), "out_open_before_calib": 0, "pn_lock": 1, "stale_calib_refused": True, "fresh_calib_trusted": True, "pnonce": 0x1000 + i} for i in range(n)]


def _phase_a(**o) -> dict:
    return {"complete": True, "positive_control_ok": True, "guards_ok": True, "contrasts_finite": True, "perturbed_flips_outcome": False,
            "bad_frac_max": 0.0, "D_on": 0.4, "DD_ci": [-0.5, 0.6]} | o


def _det(good: list[dict], bad: list[dict], source: str, **extra) -> dict:
    return {"kind": "deterministic", "good_fixture_passes": all(v["verdict"] == "PASS" for v in good),
            "bad_fixture_fails": all(v["verdict"] != "PASS" for v in bad), "n_bad_fixtures": len(bad), "noise_source": source,
            "tier": "SW-SYNTHETIC (planted fixtures; no probability)", **extra}


def _stat(p_min: float, p_null: float, source: str, runnable: bool | None = None, **detail) -> dict:
    """runnable: the underlying check's own verdict, when it has one (it can only veto, never rescue, the two-probability test)."""
    return {"kind": "statistical", "p_pass_min": float(p_min), "p_pass_null": float(p_null),
            "runnable": bool(O.runnable(p_min, p_null)) and runnable is not False,
            "noise_source": source, "tier": "SW-SYNTHETIC", "detail": detail}


# ----------------------------------------------------------------------------- one builder per check
def _ring_lock(c, cfg):
    lock = _lock()
    moved = copy.deepcopy(lock)
    moved["u_ref"]["luts"] = ["SLICE_X9Y9/A6LUT"] * 3
    gone = copy.deepcopy(lock)
    del gone["u_ref"]
    extra = copy.deepcopy(lock)
    extra["r_new"] = extra["0"]
    empty = {r: {} for r in lock}
    counts = {k: cfg["ring_lock"][k] for k in ("loop_luts", "loop_pins", "fixed_routes")}
    keys = cfg["ring_lock"]["ring_keys"]
    rogue = {("rogue" if k == "5" else k): v for k, v in lock.items()}
    nones = {k: {"luts": [None] * 3, "pins": [None] * 4, "routes": []} for k in lock}
    short = copy.deepcopy(lock)
    short["0"]["luts"].pop()
    return _det([R.judge_ring_lock(lock, copy.deepcopy(lock), counts=counts, keys=keys)],
                [R.judge_ring_lock(lock, x, counts=counts, keys=keys) for x in (moved, gone, extra)]
                + [R.judge_ring_lock(x, copy.deepcopy(x), counts=counts, keys=keys) for x in (empty, short, rogue, nones)],
                "planted ring-lock fixtures")


def _puf_enrol(c, cfg):
    ok = {"enrolled": True, "helper_written": True, "key_nonzero": True, "bitstream_sha256": cfg["enrol_bitstream_sha256"]}
    return _det([R.judge_puf_enrol(ok)], [R.judge_puf_enrol({**ok, k: False}) for k in ("enrolled", "helper_written", "key_nonzero")], "planted enrolment records")


def _puf_reliability(c, cfg):
    o = R.puf_oc(cfg["puf_reliability"]["n_boots"])
    return _stat(o["p_pass_at_0.001"], o["p_pass_at_0.14"], "binomial, independent boots; per-boot fail 0.001 vs 0.14",
                 detects_fail_rate_ge=o["detects_fail_rate_ge"], limit="detects a per-boot fail rate >= detects_fail_rate_ge; not a reliability figure")


def _calibration(c, cfg):
    o = R.calibration_oc(cfg["calibration"], c["rng"], c["n_sim"])
    return _stat(o["p_pass_offset0"], o["p_pass_offset1"], "AR(1) phi 0.5 sd 1.64 (check D CM-on scale); centre carries its own error", p_pass_offset0_6=o["p_pass_offset0.6"], noise=o["noise"])


def _phase_a_entry(c, cfg):
    bad = [R.judge_phase_a(_phase_a(D_on=3.0)), R.judge_phase_a(_phase_a(D_on=-9.0, DD_ci=[2.0, 3.0])), R.judge_phase_a(_phase_a(positive_control_ok=False)),
           R.judge_phase_a(_phase_a(bad_frac_max=0.002))]
    return _det([R.judge_phase_a(_phase_a())], bad, "planted regime-characterisation records; verdict mapping is PROPOSED D-12",
                limit="the classification is on point estimates (|D_on| >= 3 counts/op); with CI half-widths of 0.1-0.3 it is deterministic in practice")


def _fail_closed(c, cfg):
    bad = []
    for rule, field, val in (("uncal_refused", "out_open", 1), ("no_con", "ct_released_delta", 5), ("unlocked_calib_refused", "ack", "EXECUTED")):
        recs = _fc()
        next(r for r in recs if r["rule"] == rule)[field] = val
        bad.append(R.judge_fail_closed(recs))
    return _det([R.judge_fail_closed(_fc())], bad, "planted fail-closed records, one rule broken at a time")


def _recal(c, cfg):
    short, stale, openb = _progs(23), _progs(), _progs()
    stale[4]["stale_calib_refused"] = False
    openb[2]["out_open_before_calib"] = 1
    n = cfg["recal_programming"]["n_programmings"]
    return _det([R.judge_recal(_progs(), n)], [R.judge_recal(x, n) for x in (short, stale, openb)], "planted programming records")


def _nonce(c, cfg):
    dup, zero, none = _progs(), _progs(), _progs()
    dup[5]["pnonce"] = dup[2]["pnonce"]
    zero[1]["pnonce"] = 0
    none[1]["pnonce"] = None
    n = cfg["nonce_distinct"]["n_programmings"]
    return _det([R.judge_nonce(_progs(), n)], [R.judge_nonce(x, n) for x in (dup, zero, none, _progs(23))], "planted nonce records",
                limit="24 reads cannot show more than about 7 bits of entropy; no entropy figure is claimed; P(all distinct | 8-bit) = 0.329, 12-bit 0.935")


def _xadc(c, cfg):
    o = R.xadc_oc(cfg["xadc_vs_sysmon"], c["rng"], c["n_sim"])
    return _stat(o["p_pass_bias0"], o["p_pass_bias1.5"], "synthetic paired reads, LSB 0.1230 degC, per-read sd 0.15 degC; bias 0 vs 1.5 degC", noise=o["noise"])


def _ref(c, cfg):
    """D-7: the registered cycles, at the conservative x sqrt(2) noise (the decision) and at x 1 (reported)."""
    rc = cfg["ref_cancellation"]
    kp = f"p_pass_k{rc['k_phase_a']:g}"
    hi = R.ref_oc(c["noise"]["leg1_resid"], rc, c["rng"], c["n_sim"])
    lo = R.ref_oc(c["noise"]["leg1_resid"] / DIFF_SCALE, rc, c["rng"], c["n_sim"])
    plateau_h = P.PLATEAU_MIN * len(P.SCHEDULE) * rc["cycles"] / 60
    return _stat(hi["p_pass_k0"], hi[kp], f"leg 1 minute residuals x sqrt(2) on the registered 8-plateau schedule, {rc['cycles']} cycles", runnable=lo["runnable"],
                 grid=hi, grid_unscaled_noise=lo, cycles=rc["cycles"], schedule_hours=plateau_h, added_board_hours_vs_one_cycle=plateau_h - plateau_h / rc["cycles"])


def _cm(which):
    def f(c, cfg):
        o = R.cm_oc(which, c["cm_runs"])
        return _stat(o["p_pass_correct"], o["p_pass_old_rule"], o["calibration_source"], runnable=o["runnable"], requirements=o["requirements"], discriminable=o["discriminable"],
                     n_runs=o["n_runs"], null="the pre-A-R3-3b rule (the registered power check's own null)")
    return f


def _ladder_oc() -> dict | None:
    retired = {p.stem for p in (V.REPO / "results" / "retired").glob("*.json")}
    live = sorted((p for p in (V.REPO / "results" / "r3").glob("*_prereg_oc.json") if p.stem not in retired), key=lambda p: p.stem.split("_", 1)[1])
    if not live:
        return None
    d = json.loads(live[-1].read_text(encoding="utf-8"))["effect_ladder_oc"]["oc"]
    return {"file": V.rel(live[-1]), "oc": d,
            "p_pass_at_-12": d["d_-12"]["verdict_p_PASS"], "p_pass_at_0": d["d_0"]["verdict_p_PASS"]}


def _check_e(c, cfg):
    t = [True] * 72
    miss = [True] * 71 + [False]
    good = [R.judge_check_e(t, t, -12.0, 0, cfg)]
    bad = [R.judge_check_e(miss, miss, -12.0, 0, cfg), R.judge_check_e(t, miss, -12.0, 0, cfg), R.judge_check_e(t[:71], t[:71], -12.0, 0, cfg),
           R.judge_check_e(["False"] * 72, t, -12.0, 0, cfg)]
    lad = _ladder_oc()
    ce = c["noise"]["check_e"]
    oc = EO.check_e_oc(ce["t"], ce["y"], ce["st"], ce["k"], cfg, min(c["n_sim"], EO.N_SIM))
    e = _det(good, bad, "planted minute records",
             limit="the on-die verdict path is untested until L-07; proposed_rule_oc replays the rebuilt rule offline at both block sizes (software only); the OLD-detector ladder is kept below for comparison",
             proposed_rule_oc=oc)
    e["runnable"] = oc["runnable"]
    if "by_window" in ce:          # load_noise always has it; only a synthetic test fixture lacks the per-readout windows
        sweep = {str(b): EO.floor_sweep(ce["t"], ce["y"], ce["by_window"], ce["k"], int(b)) for b in cfg["check_e"]["eligible_floor"]}
        e["floor_derivation"] = sweep
        e["runnable"] = oc["runnable"] and all(v["derived_floor"] == cfg["check_e"]["eligible_floor"][b] for b, v in sweep.items())
    if lad:
        e["inherited_oc"] = {"file": lad["file"], "p_pass_at_-12": lad["p_pass_at_-12"], "p_pass_at_0": lad["p_pass_at_0"],
                             "runnable": O.runnable(lad["p_pass_at_-12"], lad["p_pass_at_0"])}
        e["inherited_tier"] = "SW-SYNTHETIC planted effects on MEASURED-HW 6698a72d leg 1 (old detector); not evidence about the new bitstream"
    return e


def _smoke_fixture_cfg(dcfg: dict) -> dict:
    return {**dcfg, "smoke": {**dcfg["smoke"], "b0_range": [0.0, 3.0]}}


def _drift(c, cfg):
    """D-14: the FULL leg verdict. Leg 1 = smoke (deterministic, fixtures) AND coverage (deterministic, judge_leg) AND delta spread AND the
    conditioned slope; leg 2 = the slope. The two probabilistic parts are drawn independently, as in the v3 joint OC."""
    dcfg, gens = DV.load_config(), {}
    for mode, (segs, blocks) in c["noise"]["drift"].items():
        gens |= {f"{mode}_{k}": g for k, g in drift_oc.noise_models(segs, blocks, c["rng"]).items()}
    off = {k: g for k, g in gens.items() if k.startswith("cm_off")} or gens
    legs = {"1": DV.joint_leg_oc(gens, c["noise"]["temp_model"], dcfg, c["rng"], c["n_sim"], c["noise"]["delta_stats"], "1"),
            "2": DV.joint_leg_oc(off, c["noise"]["temp_model"], dcfg, c["rng"], c["n_sim"], None, "2")}
    pf = min(v["worst_p_leg_pass_flat"] for v in legs.values())
    pb = max(v["worst_p_leg_pass_slope_0.2"] for v in legs.values())
    sc = _smoke_fixture_cfg(dcfg)
    good = {"live_guard": True, "n_readouts": 800, "duration_s": 300.0, "cadence_s": 0.40, "b0": [1.0, 2.0], "bad_ops": 0}
    smoke = {"good_passes": DV.judge_smoke(good, sc)["verdict"] == "PASS",
             "bad_fail": all(DV.judge_smoke({**good, **b}, sc)["verdict"] == "FAIL" for b in ({"live_guard": False}, {"n_readouts": 600}, {"duration_s": 250.0}, {"cadence_s": 0.5},
                                                                                              {"b0": [1.0, 9.0]}, {"bad_ops": 2})),
             "registered_range": dcfg["smoke"]["b0_range"] if isinstance(dcfg["smoke"]["b0_range"], str) else "set",
             "pending_refused": DV.judge_smoke(good, dcfg)["verdict"] == "FAIL"}
    ok = bool(smoke["good_passes"] and smoke["bad_fail"] and smoke["pending_refused"])
    return _stat(pf, pb, "check D readout residuals and CM-on windows x sqrt(2), AR(1) and moving-block bootstrap; AR(1) die temperature from leg 1", runnable=False,
                 conditional_runnable=bool(all(v["runnable"] for v in legs.values()) and ok),
                 by_leg=legs, smoke_fixtures=smoke,
                 conditional_on={"smoke": "the rates are P(slope and delta | smoke PASS): the smoke is a deterministic gate (fixtures, not noise); the full leg verdict cannot "
                                          "PASS until its b0_range is registered (PENDING until the L-07 calibration centre exists)",
                                 "full_verdict_runnable_now": False, "owner_ruling_needed": "accept the deterministic smoke as a separate gate, rates labelled conditional"}, window_min=dcfg["legs"]["1"]["window_min"], duration_h=dcfg["legs"]["1"]["duration_h"], temperature_model=c["noise"]["temp_model"],
                 limit="noise above 27 s (CM-on) / 600 s (CM-off) is not observed; hour-to-hour delta change is modelled as sampling only; the smoke range is PENDING until L-07 and "
                       "is OC'd on fixtures, not on noise; no in-leg re-check (v4 has none)")


def _benign(c, cfg):
    """D-11 (owner ruling): independence is not accepted. The cluster length is measured from the benign minutes of L-07/L-08, registered with a
    stated margin, and L-09 is sized against it. This entry is the OC of that PROCEDURE (sizing table per cluster length, event-counting candidate);
    it stays not runnable until the cluster length exists."""
    bcfg = BN.load_config()
    sens, sizing, events = {}, {}, {}
    for L in CLUSTER_LENS:
        o = BN.benign_oc(bcfg, L, np.random.default_rng([SEED, L]), c["n_sim"])
        sens[str(L)] = {"runnable": o["runnable"], **o["decided_on"], "binomial": o["binomial"], "bootstrap": o["bootstrap"]}
        sizing[str(L)] = {"minutes": BN.size_segments(bcfg, L, np.random.default_rng([SEED, 7, L]), c["n_sim"], rule="minutes"),
                          "events": BN.size_segments(bcfg, L, np.random.default_rng([SEED, 8, L]), min(c["n_sim"], 2000), rule="events")}
        events[str(L)] = BN.event_oc(bcfg, L, np.random.default_rng([SEED, 9, L]), min(c["n_sim"], 2000), 5)
    base = sens["1"]
    e = _stat(base["p_pass_min"], base["p_pass_null"], "binomial and circular block bootstrap of minute-clustered alarms; independence is NOT the registered basis (D-11)",
              runnable=False, limit="the real clustering of benign false-ALARM minutes is unmeasured until L-07/L-08")
    e |= {"registered_cluster_len": None, "reason_not_runnable": "D-11: the cluster length is measured from L-07/L-08 benign minutes and registered with a margin before L-09 is sized; "
                                                                "the figures here at cluster length 1 are the independent-minute reference only",
          "clustering_sensitivity": sens, "sizing_by_cluster_len": sizing, "event_rule_candidate": {"merge_min": 5, "minute_cap_factor": BN.EVENT_MINUTE_CAP_FACTOR, "status": "CANDIDATE, owner approval needed: changes the quantity limited (events, not minutes)",
                                                                                                 "oc_by_cluster_len": events},
          "staged_registration": ["1 L-07/L-08 collect benign minutes (no gate)", "2 estimate_cluster_len, register_cluster_len(margin) -> docs-only amendment pin",
                                  "3 size_segments at the registered length -> L-09 hours", "4 L-09 gate runs on the pinned size"],
          "fragile_to_clustering": any(not v["runnable"] for v in sens.values())}
    return e


BUILDERS = {"ring_lock": _ring_lock, "puf_enrol": _puf_enrol, "puf_reliability": _puf_reliability, "calibration": _calibration,
            "phase_a": _phase_a_entry, "fail_closed": _fail_closed, "recal_programming": _recal, "nonce_distinct": _nonce,
            "xadc_vs_sysmon": _xadc, "ref_cancellation": _ref, "check_c": _cm("c"), "check_d": _cm("d"), "check_e": _check_e,
            "drift_v4": _drift, "benign_24h": _benign}


def run_all(noise: dict, seed: int = SEED, n_sim: int = 10_000, cm_runs: int | None = None, only: tuple | None = None) -> dict:
    cfg = R.load_config()
    out = {}
    for i, (name, build) in enumerate(BUILDERS.items()):
        if only is None or name in only:
            out[name] = build({"noise": noise, "n_sim": n_sim, "cm_runs": cm_runs, "rng": np.random.default_rng([seed, i])}, cfg)
    return out


# ----------------------------------------------------------------------------- the "no gate that cannot fail / cannot pass" meta-test
def _entry_ok(e: dict) -> bool:
    """A statistical entry is runnable; a deterministic one needs both fixtures and, where it also carries an OC, that OC runnable."""
    if e["kind"] == "statistical":
        return bool(e["runnable"])
    return bool(e["good_fixture_passes"] and e["bad_fixture_fails"] and e.get("runnable", True) is not False)


def assert_no_gate_cannot_fail(entries: dict, bar: float = 0.05) -> None:
    bad = [n for n, e in entries.items() if (e["p_pass_null"] > bar if e["kind"] == "statistical" else e["bad_fixture_fails"] is not True)]
    assert not bad, f"gate(s) that cannot fail: {bad}"


def assert_no_gate_cannot_pass(entries: dict, bar: float = 0.90) -> None:
    bad = [n for n, e in entries.items() if (e["p_pass_min"] < bar or e.get("runnable", True) is False if e["kind"] == "statistical" else (e["good_fixture_passes"] is not True or e.get("runnable", True) is False))]
    assert not bad, f"gate(s) that cannot reasonably pass: {bad}"


# ----------------------------------------------------------------------------- stamped result
def _dirty() -> str:
    return V._git("status", "--porcelain", "--", "vlsi/r3/host/", "config/r3_*")


def _plain(o):
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    return float(o)


def _write(out_dir: Path, head: str, stamp: str, res: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:7]}_{stamp}_reverify_oc.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=_plain, allow_nan=False) + "\n")
    return path


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", metavar="DIR")
    ap.add_argument("--n-sim", type=int, default=10_000)
    ap.add_argument("--cm-runs", type=int, default=None)
    a = ap.parse_args(argv)
    if not a.dry and _dirty():
        raise SystemExit("uncommitted analysis code or config: commit it first")
    head = V._git("rev-parse", "HEAD")
    noise = load_noise()
    entries = run_all(noise, SEED, a.n_sim, a.cm_runs)
    res = {"check": "r3_reverify_oc", "label": LABEL, "tier": TIER, "git_sha": head, "batch_nonce": secrets.token_hex(8), "seed": SEED, "n_sim": a.n_sim,
           "noise_sources": noise["sources"], "config_sha256": {n: hashlib.sha256((V.REPO / "config" / n).read_bytes()).hexdigest() for n in CONFIGS},
           "all_runnable": all(_entry_ok(e) for e in entries.values()),
           "entries": entries}
    print(_write(Path(a.dry) if a.dry else V.REPO / "results" / "r3", head, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), res))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
