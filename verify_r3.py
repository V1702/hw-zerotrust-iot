#!/usr/bin/env python3
"""verify_r3.py -- R3: the hardware loop closed on the Nexys A7-50T. EXPECTED vs ACTUAL,
all-PASS gate, NO MOCKS.

    python verify_r3.py                 # every stage; HW stages need the board
    python verify_r3.py --stages formal,sim,cdc,resources

Exit: 0 PASS (every line PASS), 1 FAIL (any line FAIL), 2 INCOMPLETE (a line NOT-DONE, or
the tree is dirty). A missed target stays missed; no threshold here is ever relaxed.

Every stage writes its JSON into results/r3/<sha>_<utc>_raw/; the batch is then stamped
(git_sha == HEAD, clean, batch_nonce) and validated, and a planted stale file is shown to
FAIL the validator (mutation control). The summary goes to results/r3/<sha>_<utc>.json
(append-only). Evidence tiers are carried per line and never upgraded:
MEASURED-HW, POST-ROUTE, GATE-SIM, RTL-SIM, FORMAL, SW-MEASURED, SW-SYNTHETIC,
DESIGNED-ONLY, NOT-DONE.
"""
from __future__ import annotations

import argparse
import json
import math
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from deployment.r2 import evidence as EV  # noqa: E402

LUT_BUDGET, FF_BUDGET, BRAM_BUDGET, DSP_BUDGET = 24_450, 65_200, 75, 120
R3 = REPO / "vlsi" / "r3"
IMAGE_FORMAL = "ztiot-vlsi:v9"

SCOPE_NOT_DONE = {
    "attack_efficacy_per_class_recall_fpr": "NOT-DONE (R4: held-out sessions, 95% CIs)",
    "puf_inter_device_uniqueness": "NOT-DONE (single board)",
    "bitstream_binding_anti_reflash": "NOT-DONE (R10: second_secret is a test constant)",
    "monotonic_counter_durable_across_power_loss": "NOT-DONE (R10 NV storage)",
    "masking_countermeasure": "NOT-DONE (CM datapath = random dummy rounds only)",
}


def git(*a: str) -> str:
    return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True,
                          check=True).stdout.strip()


def line(name, expected, actual, ok, tier, **extra) -> dict:
    """One EXPECTED vs ACTUAL line. ok is True / False / None (None = NOT-DONE)."""
    return {"name": name, "expected": expected, "actual": actual,
            "verdict": "NOT-DONE" if ok is None else ("PASS" if ok else "FAIL"),
            "tier": "NOT-DONE" if ok is None else tier, **extra}


# --------------------------------------------------------------------------- #
# FORMAL
# --------------------------------------------------------------------------- #
def run_formal(mut: str) -> dict:
    wd = f"/tmp/r3formal_{mut}"
    p = subprocess.run(["docker", "run", "--rm", "-v", f"{REPO}:/repo", IMAGE_FORMAL, "bash", "-c",
                        f"bash /repo/vlsi/r3/formal/run_r3_formal.sh {wd} {mut} >/dev/null 2>&1; "
                        f"cat {wd}/formal_r3.json"],
                       capture_output=True, text=True, timeout=6 * 3600)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"error": (p.stdout + p.stderr)[-2000:]}


def stage_formal(raw: Path) -> list[dict]:
    res = {m: run_formal(m) for m in ("none", "zeroize_removed", "zeroize_alarm_off", "third_writer",
                                      "const_writer", "output_in_alarm", "key_guard_off",
                                      "diag_gate_drop", "status_ungate", "encryptor_bypass",
                                      "diag_close_drop", "diag_mask_drop", "real_rnd_exposed",
                                      "dummies_live", "uncal_trusted", "out_open_uncal", "per_op_gate_drop",
                                      "eq_cmoff_change", "op_hold_drop", "margin_late_clear",
                                      "no_switch_clear", "out_open_no_con", "ev_exposed",
                                      "vec_exposed", "cut_drop_direct",
                                      # C-08 rebuild controls
                                      "nonce_cmp_drop", "nonce_lock_drop", "blk_cmp_drop", "blk_lock_drop",
                                      "blk_busy_drop", "pn_health_drop", "pn_n_drop", "pn_dead_drop", "pn_var_drop",
                                      "pn_read_drop", "pn_gate_drop",
                                      "ref_exposed")}
    (raw / "formal.json").write_text(json.dumps(res, indent=1))
    base, L = res["none"], []
    t = base.get("tasks", {})
    for p, k in (("p1", "k1"), ("p3", "k3"), ("p5", "k5"), ("p6", "k6"), ("p4", "k4"), ("p7", "k7")):
        L.append(line(f"formal_{p.upper()}_unbounded", "PASS (abc pdr) + PASS (k-induction)",
                      f"{t.get(p)} / {t.get(k)}", t.get(p) == "PASS" and t.get(k) == "PASS", "FORMAL"))
    L.append(line("formal_P1K_unbounded", "PASS (abc pdr)", t.get("p1k"), t.get("p1k") == "PASS", "FORMAL"))
    L.append(line("formal_EQ_detector_identical_cm_off", "A-R3-3b detector == frozen rule-v2 detector "
                  "(detector_r3_v2.sv) with v_cm = 0: every output equal every cycle, op_hit 0: "
                  "PASS (abc pdr, unbounded; the k-induction cross-check keq is not run: TIMEOUT at 1200 s)",
                  t.get("eq"), t.get("eq") == "PASS", "FORMAL"))
    L.append(line("formal_PD_cm_judgement_sequencing", "detector alone, v_cm free, products free: every CM vector "
                  "judged exactly 5 cycles later, op_hit/op_det only with judged for a CM vector, an unjudged CM op "
                  "held (op_hit 1, op_det 0), incl. without a loaded c_on; P10 one window = one mode (A-R3-4 e): "
                  "PASS (abc pdr)", t.get("pd"), t.get("pd") == "PASS", "FORMAL"))
    L.append(line("formal_P9_verdict_trusted_lands", "fsm + detector, products free: an executed VERDICT TRUSTED "
                  "lands in TRUSTED with margin_q already 0, and TRUSTED -> DEGRADED only on a VERDICT DEGRADED or a "
                  "margin_q that rose in TRUSTED (A-R3-4 a): PASS (abc pdr)", t.get("p9"), t.get("p9") == "PASS", "FORMAL"))
    L.append(line("formal_P11_calibration_bound_to_programming", "C-08: the nonce locks once, never changes and is "
                  "never 0, it locks only after its source passed the health test and reads 0 until locked; a CALIB "
                  "loads only with the nonce THIS programming locked (calibrated / out_open only after such a load since "
                  "reset; no data op before the lock); the detector's block size is the last loaded CALIB's, equal to "
                  "blk_sel at its decision, and blk_sel is frozen after a load. Distinctness across programmings is NOT "
                  "proved here (MEASURED-HW, L-07): PASS (abc pdr)",
                  t.get("p11"), t.get("p11") == "PASS", "FORMAL"))
    for m, what in (("nonce_cmp_drop", "the CALIB nonce compare dropped, the lock check kept"),
                    ("nonce_lock_drop", "the CALIB nonce-locked check dropped, the compare kept"),
                    ("blk_cmp_drop", "the CALIB block-select compare dropped"),
                    ("blk_lock_drop", "blk_sel writable after a calibration loaded, the in-flight guard kept"),
                    ("blk_busy_drop", "blk_sel writable while a frame is in flight, the lock guard kept"),
                    ("pn_health_drop", "the nonce locks without a healthy source"),
                    ("pn_n_drop", "health: the full-run sample count dropped"),
                    ("pn_dead_drop", "health: the no-zero-sample term dropped"),
                    ("pn_var_drop", "health: the sample-change term dropped"),
                    ("pn_read_drop", "the unlocked nonce readable"),
                    ("pn_gate_drop", "data ops start before the nonce locked")):
        mr = res[m]
        L.append(line(f"formal_mutation_{m}_P11_cex", f"P11 FAIL with a trace ({what}; b11, bmc3 depth 40)",
                      {"b11": mr.get("tasks", {}).get("b11"), "traces": mr.get("counterexample_traces"),
                       "step": (mr.get("counterexample_step") or {}).get("b11")},
                      mr.get("tasks", {}).get("b11") == "FAIL" and bool((mr.get("counterexample_traces") or {}).get("b11")),
                      "FORMAL"))
    rx = res["ref_exposed"].get("P2F", {})
    rxpost = rx.get("secrets_in_read_cone_after_cut") or {}
    L.append(line("formal_mutation_ref_exposed_P2F_fails", "P2F FAIL: the reference-ring count R0 (C-08) in the clear "
                  "STATUS word reaches an r3_top output pin", rxpost,
                  rx.get("pass") is False and rxpost.get("ref_tot", 0) > 0, "FORMAL"))
    cov = base.get("covers", {})
    vac = all(c and c["reached"] > 0 and c["unreached"] == 0 and c["reached"] == c.get("expected") for c in cov.values()) and len(cov) == 5
    L.append(line("formal_vacuity_covers", "all covers reached (bounded, depths 40/60/20, incl. the CM per-op gate "
                  "shutting an op and the EQ verdict path); unreached = FAIL",
                  cov, vac, "FORMAL"))
    # the two P1 covers by their source line: a live key meets ALARM / zeroize
    props = (REPO / "vlsi/r3/formal/r3_props.sv").read_text().splitlines()
    p1c = [str(i + 1) for i, l in enumerate(props) if "// P1 cover (" in l]
    hit = (cov.get("cover") or {}).get("step_by_line", {})
    L.append(line("formal_P1_covers_reached", "P1 covers (i) k_aes!=0 at ALARM entry, (ii) zero_aes "
                  "rises with k_aes!=0: both reached", {ln: hit.get(ln) for ln in p1c},
                  len(p1c) == 2 and all(ln in hit for ln in p1c), "FORMAL (abstracted source)"))
    pp = base.get("P1path", {})
    L.append(line("formal_P1_path_two_writers", "k_aes D/enable cone reaches only the KDF load "
                  "(u_sha.hash) and the zeroize clear (+ KDF control)", pp.get("cone_sources"),
                  bool(pp.get("pass")) and not pp.get("extra", ["missing"]), "FORMAL"))
    p2 = base.get("P2", {})
    L.append(line("formal_P2_no_key_path_to_read_port", "r3_top, every output pin (HL UART + LEDs): "
                  "secrets in cone after declassified cuts == 0, every listed secret in cone before (aliases resolved), every cut point matched", {"before": p2.get("secrets_in_read_cone_before_cut"),
                                 "after": p2.get("secrets_in_read_cone_after_cut")},
                  bool(p2.get("pass")), "FORMAL"))
    p2f = base.get("P2F", {})
    L.append(line("formal_P2F_no_plaintext_per_op_value_to_read_port", "r3_top, every output pin: "
                  "plaintext features / fdig / detection outputs / capture / ring / provenance in cone after the "
                  "declassified cuts (SCHR v3 encryptor, authenticated DIAG word, masked status, the four 1-bit "
                  "detector verdicts: bounded) == 0; EVERY listed secret (aliases resolved) in cone before the "
                  "cut; every cut matched", {"before": p2f.get("secrets_in_read_cone_before_cut"),
                                                     "after": p2f.get("secrets_in_read_cone_after_cut"),
                                                     "cuts": p2f.get("declassified_cut_points")},
                  bool(p2f.get("pass")), "FORMAL"))
    zr, oa, kg = res["zeroize_removed"], res["output_in_alarm"], res["key_guard_off"]
    for name, r in (("zeroize_removed", zr), ("zeroize_alarm_off", res["zeroize_alarm_off"])):
        L.append(line(f"formal_mutation_{name}_P1K_fails", "P1K FAIL",
                      r.get("tasks", {}).get("p1k"), r.get("tasks", {}).get("p1k") == "FAIL", "FORMAL"))
        L.append(line(f"formal_mutation_{name}_P1_cex", "P1 FAIL with a trace",
                      {"b1": r.get("tasks", {}).get("b1"), "traces": r.get("counterexample_traces"),
                       "step": (r.get("counterexample_step") or {}).get("b1")},
                      r.get("tasks", {}).get("b1") == "FAIL" and bool(r.get("counterexample_traces")),
                      "FORMAL"))
    tw = res["third_writer"].get("P1path", {})
    L.append(line("formal_mutation_third_writer_P1path_fails", "P1-path FAIL (zeroize-forced k_aes != 0 under the SAT check)",
                  {"extra": tw.get("extra"), "sat_pass": tw.get("sat_pass")},
                  tw.get("pass") is False and tw.get("sat_pass") is False, "FORMAL"))
    cw = res["const_writer"].get("P1path", {})
    L.append(line("formal_mutation_const_writer_P1path_fails", "P1-path FAIL (constant writer caught by the SAT check)",
                  {"extra": cw.get("extra"), "sat_pass": cw.get("sat_pass")},
                  cw.get("pass") is False and cw.get("sat_pass") is False, "FORMAL"))
    # P6 cex found by b6 (abc bmc3, depth 40, the P6 asserts on r3_core_fv): ALARM is first
    # reachable at step 32, past the k6 depth, and pdr needs > 1200 s on the A-R3-2 core
    L.append(line("formal_mutation_output_in_alarm_P6_cex", "P6 FAIL with a trace (b6, bmc3 depth 40)",
                  {"b6": oa.get("tasks", {}).get("b6"), "traces": oa.get("counterexample_traces"),
                   "step": (oa.get("counterexample_step") or {}).get("b6")},
                  oa.get("tasks", {}).get("b6") == "FAIL" and bool((oa.get("counterexample_traces") or {}).get("b6")),
                  "FORMAL"))
    kp2 = kg.get("P2", {})
    L.append(line("formal_mutation_key_guard_off_P2_fails", "P2 FAIL (a secret reaches an r3_top output pin)",
                  kp2.get("secrets_in_read_cone_after_cut"),
                  kp2.get("pass") is False and sum((kp2.get("secrets_in_read_cone_after_cut") or {}).values()) > 0,
                  "FORMAL"))
    rp2 = res["real_rnd_exposed"].get("P2", {})
    rpost = rp2.get("secrets_in_read_cone_after_cut") or {}
    L.append(line("formal_mutation_real_rnd_exposed_P2_fails", "P2 FAIL: the real/dummy round indicator "
                  "(A-R3-3) made readable reaches an r3_top output pin", rpost,
                  rp2.get("pass") is False and rpost.get("real_rnd", 0) > 0, "FORMAL"))
    dp2 = res["dummies_live"].get("P2", {})
    dpost = dp2.get("secrets_in_read_cone_after_cut") or {}
    L.append(line("formal_mutation_dummies_live_P2_fails", "P2 FAIL: 0x0020 reverted to the live per-op "
                  "dummy counter (steps at each dummy round) reaches an r3_top output pin", dpost,
                  dp2.get("pass") is False and dpost.get("u_aes.dummies", 0) > 0, "FORMAL"))
    for name, what in (("diag_gate_drop", "per-op data"), ("status_ungate", "STATUS det_state")):
        dg = res[name]
        L.append(line(f"formal_mutation_{name}_P7_cex", f"P7 FAIL with a trace ({what} readable "
                      "without the authenticated DIAG frame)",
                      {"p7": dg.get("tasks", {}).get("p7"), "traces": dg.get("counterexample_traces")},
                      dg.get("tasks", {}).get("p7") == "FAIL" and bool(dg.get("counterexample_traces")), "FORMAL"))
    for m, what in (("diag_close_drop", "DIAG stays open through ALARM entry / REVOKED"),
                    ("diag_mask_drop", "gated reads open in the ALARM entry cycle / REVOKED")):
        dc = res[m]
        L.append(line(f"formal_mutation_{m}_P7_cex", f"P7 FAIL with a trace ({what}; b7, bmc3 depth 60)",
                      {"b7": dc.get("tasks", {}).get("b7"), "traces": dc.get("counterexample_traces"),
                       "step": (dc.get("counterexample_step") or {}).get("b7")},
                      dc.get("tasks", {}).get("b7") == "FAIL" and bool((dc.get("counterexample_traces") or {}).get("b7")),
                      "FORMAL"))
    for m, task, what in (("uncal_trusted", "p3", "P3 FAIL: uncalibrated QUARANTINED -> TRUSTED re-allowed"),
                          ("out_open_uncal", "p3", "P3/P8 FAIL: output gate without the calibration term"),
                          ("per_op_gate_drop", "b6", "P6 FAIL with a trace: release without the CM per-op gate (b6)"),
                          ("eq_cmoff_change", "eq", "EQ FAIL: a CM-off change in the new detector (severity edge)"),
                          ("op_hold_drop", "pd", "PD FAIL: an unjudged CM op no longer held (fail-closed hold dropped)"),
                          ("margin_late_clear", "p9", "P9 FAIL: the pre-fix one-cycle-late history clear (VERDICT TRUSTED bounces)"),
                          ("no_switch_clear", "pd", "P10 FAIL: no window clear on a mode switch (carry-over)"),
                          ("out_open_no_con", "p3", "P3/P8 FAIL: the CM-on output gate without the c_on term")):
        mr = res[m]
        L.append(line(f"formal_mutation_{m}_fails", what,
                      {task: mr.get("tasks", {}).get(task), "traces": mr.get("counterexample_traces")},
                      mr.get("tasks", {}).get(task) == "FAIL", "FORMAL"))
    ex = res["ev_exposed"].get("P2F", {})
    xpost = ex.get("secrets_in_read_cone_after_cut") or {}
    L.append(line("formal_mutation_ev_exposed_P2F_fails", "P2F FAIL: the provenance statistic (ev_d) exposed in the "
                  "clear STATUS word reaches an r3_top output pin (A-R3-4 b)", xpost,
                  ex.get("pass") is False and xpost.get("ev_d", 0) > 0, "FORMAL"))
    for m, sec, what in (("vec_exposed", "vec", "B0 bits in the clear STATUS word, bypassing the verdict bits"),
                         ("cut_drop_direct", "vec", "the op_hit cut removed + a direct B0 path into the public "
                                                    "ct_suppressed counter")):
        mx = res[m].get("P2F", {})
        mpost = mx.get("secrets_in_read_cone_after_cut") or {}
        L.append(line(f"formal_mutation_{m}_P2F_fails", f"P2F FAIL: {what} reaches an r3_top output pin", mpost,
                      mx.get("pass") is False and mpost.get(sec, 0) > 0, "FORMAL"))
    eb = res["encryptor_bypass"].get("P2F", {})
    L.append(line("formal_mutation_encryptor_bypass_P2F_fails", "P2F FAIL (plaintext features reach an "
                  "r3_top output pin)", eb.get("secrets_in_read_cone_after_cut"),
                  eb.get("pass") is False and sum((eb.get("secrets_in_read_cone_after_cut") or {}).values()) > 0,
                  "FORMAL"))
    return L


# --------------------------------------------------------------------------- #
# RTL-SIM (+ the sim's SCHR frames through the real verifier)
# --------------------------------------------------------------------------- #
def stage_sim(raw: Path) -> list[dict]:
    from vlsi.r3.host import run_sims, sim_verify
    L = []
    out = {}
    for tb in ("aes", "sha"):
        r = run_sims.run(tb)
        out[tb] = r
        L.append(line(f"rtl_sim_{tb}", "all reference vectors match", r.get("result"), r["pass"], "RTL-SIM"))
    v = sim_verify.Verifier(clock=sim_verify.VirtualClock())   # issue at device time 0
    nonces = [v.issue() for _ in range(3)]
    r = run_sims.run("core", {"R3_NONCES": ",".join(n.hex() for n in nonces)})
    out["core"] = r
    L.append(line("rtl_sim_core_lifecycle", "boot->KDF(key_is_zero 0)->UNCAL->QUAR->VERDICT TRUSTED uncalibrated "
                  "(REFUSED, output closed)->CALIB->VERDICT TRUSTED->TRUSTED->SCHR->ALARM "
                  "(suppressed, key_is_zero 1, round key 0, CM)->CLEAR->DEGRADED->TRUSTED",
                  (r.get("result") or {}).get("result"), r["pass"], "RTL-SIM"))
    nc = (r.get("result") or {}).get("no_con_degraded")
    L.append(line("rtl_sim_cm_on_without_c_on_output_closed", "A-R3-5: CALIB without c_on -> TRUSTED -> VERDICT "
                  "DEGRADED: CM on, calibrated, output closed, 0 released while ops run", nc,
                  bool(r["pass"] and nc and nc["state"] == 5 and nc["cm"] == 1 and nc["out_open"] == 0
                       and nc["released"] == 0 and nc["ops"] > 0), "RTL-SIM"))
    pv = (r.get("result") or {}).get("provenance_alarm")
    L.append(line("rtl_sim_provenance_alarm_event", "A-R3-4 (b): the ALARM judgement is in the DIAG-gated provenance "
                  "ring (both rungs, rung 1, CM off, T 0, op index, Q.8 deviation, var_off); per-op reads refused "
                  "while DIAG is closed", pv, bool(r["pass"] and pv and pv["both"] and pv["r1"] and not pv["cm"]), "RTL-SIM"))
    hold = (r.get("result") or {}).get("cm_hold")
    L.append(line("rtl_sim_cm_degraded_holds", "A-R3-3: 64 CM ops in DEGRADED (dummy rounds seen): every "
                  "B0 == the CM-off median, state stays DEGRADED, 0 new ALARMs", hold,
                  bool(r["pass"] and hold and hold["ops"] == 64 and hold["dummies_seen"] > 0
                       and hold["b0"] == [hold["median"]] and hold["alarm_cnt_delta"] == 0), "RTL-SIM"))
    uv = (r.get("result") or {}).get("uncal_verdict_trusted")
    L.append(line("rtl_sim_uncalibrated_verdict_trusted_output_closed", "A-R3-3b fail-closed: UNCAL -> VERDICT "
                  "QUARANTINED -> VERDICT TRUSTED: acked REFUSED, stays QUARANTINED, output closed, 0 released", uv,
                  bool(r["pass"] and uv and uv["ack_status"] == 4 and uv["state"] == 7 and uv["out_open"] == 0
                       and uv["released"] == 0), "RTL-SIM"))
    um = run_sims.run_mutant("core", "fsm_r3.sv", "                        else if (v_t && calibrated) nstate = S_TRUSTED;\n"
                             "            S_ALARM:", "                        else if (v_t) nstate = S_TRUSTED;\n            S_ALARM:",
                             {"R3_NONCES": ",".join(n.hex() for n in nonces)})
    out["core_mut_uncal_trusted"] = um
    L.append(line("rtl_sim_mutation_uncal_trusted_fails", "uncalibrated QUARANTINED -> TRUSTED re-allowed: the core "
                  "sim FAILS on the fail-closed assertion", {"pass": um.get("pass"), "error": um.get("error")},
                  um.get("pass") is False and "uncalibrated TRUSTED verdict" in (um.get("log") or ""), "RTL-SIM"))
    rb = (r.get("result") or {}).get("rebuild")
    L.append(line("rtl_sim_rebuild_c08", "C-08: XADC register reads and advances (sim model); the nonce reads 0 "
                  "before the KDF and is locked and nonzero after it (reference-ring jitter MODELLED); R0 (DIAG-gated) == "
                  "B0 * ref_rate / sum(rates) exactly; a CALIB with another programming's nonce, the pre-rebuild arg "
                  "(nonce 0) or a mismatched blk_sel is REFUSED, output closed; a blk_sel write while a CALIB is in flight "
                  "does not land; the lifecycle runs calibrated on B0 + 2^15 - 16 R0", rb,
                  bool(r["pass"] and rb and len(rb.get("refused", {})) == 3
                       and all(x == {"ack": 4, "calibrated": 0, "out_open": 0} for x in rb["refused"].values())),
                  "RTL-SIM"))
    nh = (r.get("result") or {}).get("nonce_health") or {}
    L.append(line("rtl_sim_nonce_health_fail_closed", "C-08 (d): a reference ring with no jitter (constant rate) and "
                  "a dead one (rate 0) and one that jitters but gives a zero sample: the nonce never locks (0x00C4 bit 3 = 0, reads 0), no data op runs, and a CALIB carrying the "
                  "nonce the device holds, the reset constant or 0 is REFUSED with the output closed", nh,
                  bool(r["pass"] and set(nh) == {"stuck", "dead", "glitch"} and all(
                      v["c4"] >> 3 & 1 == 0 and v["pnonce_read"] == 0 and v.get("ops") == 0
                      and all(v[t] == {"ack": 4, "calibrated": 0, "out_open": 0} for t in ("held", "reset_constant", "zero"))
                      for v in nh.values())), "RTL-SIM"))
    # C-08 (d) at the PRODUCTION size (256 samples, NCHG 8; the default bench folds 4): a 16/8 PUF run, so
    # NSMP = 2^(16-8) = 256 and NCHG = 8 as at the 18/10 build defaults (r3_core NSMP = 1 << (PUF_LOG2 -
    # PUF_SUB_LOG2)); the 18/10 sub-window width (1024 clks) is not exercised
    prod = {"R3_NONCE_PROD": "1", "R3_PUF_LOG2": "16", "R3_PUF_SUB_LOG2": "8"}
    pr = run_sims.run("core", prod)
    out["core_nonce_prod"] = pr
    pres = pr.get("result") or {}
    e8, nhp = (pres.get("nonce_prod") or {}).get("eight_changes"), pres.get("nonce_health") or {}
    stim = {k: (nhp.get(k) or {}).get("stim") for k in ("prod_seven_changes", "prod_zero_sample")}
    L.append(line("rtl_sim_nonce_health_production_size", "C-08 (d) NSMP/NCHG logic at the production size (256 "
                  "samples, NCHG 8; not the 18/10 sub-window width): 8 sample changes, none 0, locks and the locked "
                  "nonce == r3_ref.pnonce_fold of the 256 samples the device took; 7 changes (none 0), and >= 8 "
                  "changes with one 0 sample, never lock, read 0, and a CALIB with the held nonce, the reset "
                  "constant or 0 is REFUSED, output closed, no data op", {"eight_changes": e8, "fail_closed": nhp},
                  bool(pr["pass"] and e8 and e8["samples"] == 256 and e8["changes"] == 8 and e8["host_healthy"]
                       and e8["c4"] >> 3 & 1 and e8["pnonce"] == e8["host_fold"]
                       and set(nhp) == {"prod_seven_changes", "prod_zero_sample"}
                       and stim["prod_seven_changes"] == {"samples": 256, "changes": 7, "zeros": 0}
                       and (stim["prod_zero_sample"] or {}).get("samples") == 256
                       and stim["prod_zero_sample"]["changes"] >= 8 and stim["prod_zero_sample"]["zeros"] == 1
                       and all(v["c4"] >> 3 & 1 == 0 and v["pnonce_read"] == 0 and v.get("ops") == 0
                               and all(v[t] == {"ack": 4, "calibrated": 0, "out_open": 0} for t in ("held", "reset_constant", "zero"))
                               for v in nhp.values())), "RTL-SIM"))
    # production-size controls: the threshold one below (7: only the 7-change case can kill it), one above
    # (`>`: the 8-change case must stop locking) and the zero-sample term dropped
    for name, a_, b_, msg in (
            ("pn_chg_minus1", "localparam int NCHG = (NSMP >= 32) ? NSMP / 32 : 1;",
             "localparam int NCHG = (NSMP >= 32) ? NSMP / 32 - 1 : 1;",
             "nonce locked without a healthy source (prod_seven_changes)"),
            ("pn_chg_strict", "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);",
             "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg > PN_CHG);",
             "healthy 256-sample run did not lock"),
            ("pn_dead_set_drop", "if (ref_sub == '0) pn_dead <= 1'b1;", "if (1'b0) pn_dead <= 1'b1;",
             "nonce locked without a healthy source (prod_zero_sample)")):
        pm = run_sims.run_mutant("core", "r3_core.sv", a_, b_, prod)
        out[f"core_mut_prod_{name}"] = pm
        L.append(line(f"rtl_sim_mutation_core_prod_{name}_fails", f"C-08 production-size control {name}: the "
                      f"256-sample core sim FAILS ({msg})", {"pass": pm.get("pass"), "error": pm.get("error")},
                      pm.get("pass") is False and msg in (pm.get("log") or ""), "RTL-SIM"))
    # one guard per control; each must fail on ITS OWN assertion message (paired good case: the
    # unmutated bench above passes the same assertion)
    for name, f_, a_, b_, msg in (
            ("ref_drop", "r3_core.sv",
             "wire signed [31:0] b0_diff = $signed(vec[159:128]) + REF_OFS - $signed({10'h0, ref_tot, 4'h0});",
             "wire signed [31:0] b0_diff = $signed(vec[159:128]) + REF_OFS;", "detector input is not B0 + 2^15 - 16 R0"),
            ("nonce_check_drop", "rec_r3.sv", "if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)",
             "if (!pn_lock || m_arg[25:24] != blk_sel)", "('other_programming'"),
            ("nonce_lock_drop", "rec_r3.sv", "if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)",
             "if (m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)", "CALIB loaded with no healthy nonce"),
            ("blk_check_drop", "rec_r3.sv", "if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)",
             "if (!pn_lock || m_arg[95:32] != pnonce)", "('blk_sel_mismatch'"),
            ("blk_lock_drop", "r3_core.sv", "16'h00C4: if (!blk_lock && !rec_busy) blk_sel <= bus_wdata[1:0];",
             "16'h00C4: if (!rec_busy) blk_sel <= bus_wdata[1:0];", "blk_sel writable after an accepted CALIB"),
            ("blk_busy_drop", "r3_core.sv", "16'h00C4: if (!blk_lock && !rec_busy) blk_sel <= bus_wdata[1:0];",
             "16'h00C4: if (!blk_lock) blk_sel <= bus_wdata[1:0];", "blk_sel written while a control frame was in flight"),
            ("pn_health_drop", "r3_core.sv", "if (kdf_done && pn_hok) begin pn_lock <= 1'b1;",
             "if (kdf_done) begin pn_lock <= 1'b1;", "nonce locked without a healthy source"),
            # each health term alone: the stuck ring (no change) and the dead ring (zero samples)
            ("pn_var_drop", "r3_core.sv", "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);",
             "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead;", "nonce locked without a healthy source (stuck)"),
            ("pn_dead_drop", "r3_core.sv", "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);",
             "wire         pn_hok = (pn_n == PN_FULL) && (pn_chg >= PN_CHG);", "nonce locked without a healthy source (glitch)"),
            ("pn_read_drop", "r3_core.sv", "16'h00C8: bus_rdata = pn_lock ? pnonce[63:32] : 32'h0;",
             "16'h00C8: bus_rdata = pnonce[63:32];", "nonce readable before lock"),
            ("pn_gate_drop", "r3_core.sv", "&& !data_op && !pend_valid && (wl_en || go_pulse) && pn_lock;",
             "&& !data_op && !pend_valid && (wl_en || go_pulse);", "data op before the nonce locked")):
        cm = run_sims.run_mutant("core", f_, a_, b_, {"R3_NONCES": ",".join(n.hex() for n in nonces)})
        out[f"core_mut_{name}"] = cm
        L.append(line(f"rtl_sim_mutation_core_{name}_fails", f"C-08 control {name}: the core sim FAILS ({msg})",
                      {"pass": cm.get("pass"), "error": cm.get("error")},
                      cm.get("pass") is False and msg in (cm.get("log") or ""), "RTL-SIM"))
    d = run_sims.run("det")
    out["det"] = d
    ck = (d.get("result") or {}).get("checks", {})
    L.append(line("rtl_sim_detector_bit_exact_both_modes", "A-R3-3b/4/5 detector vs r3_ref.DetectorRef bit-exact on every "
                  "judged op incl. the provenance outputs (measured CM-off 4096 + CM-on 8192 replay, per-T boundary, power, "
                  "random mixed modes, no c_on); CM-on replay centred on the IN-SAMPLE c_on: 0 rung-1 block hits; the "
                  "CM-off rule on the same CM-on ops hits; a 10 LSB CM-on shift is caught by the block and not by the "
                  "per-op gate; without c_on every CM op is held",
                  {k: (d.get("result") or {}).get(k) for k in ("c_on", "on_replay", "old_rule", "median_centred_replay_ref_only",
                                                               "power", "no_con", "checks")},
                  bool(d["pass"] and ck and all(ck.values())), "RTL-SIM"))
    for name, (a_, b_) in {"scale_drop": ("                c_v   <= 24'(sr2) + 24'(em_se >> 8);", "                c_v   <= 24'(var_off);"),
                           "n_blk_1": ("    localparam int N_BLK = 11;", "    localparam int N_BLK = 1;"),
                           # C-08 (c) control: blk_sel ignored (always 11-op blocks)
                           "blk_sel_ignored": ("    wire [6:0] nblk = 7'(N_BLK) << blk_sel;", "    wire [6:0] nblk = 7'(N_BLK);"),
                           "em_index_plus1": ("    wire  [28:0]        em_se = em_q(v_t) * se2;", "    wire  [28:0]        em_se = em_q(v_t + 6'd1) * se2;"),
                           "em_index_minus1": ("    wire  [28:0]        em_se = em_q(v_t) * se2;", "    wire  [28:0]        em_se = em_q(v_t - 6'd1) * se2;"),
                           # A-R3-5 controls: c_on not applied / applied in CM off / sign flipped
                           "con_not_applied": ("    wire signed [40:0]  dq    = $signed({b0[31], b0, 8'h0}) - $signed({{9{con[31]}}, con});",
                                               "    wire signed [40:0]  dq    = $signed({b0[31], b0, 8'h0}) - $signed({1'b0, median, 8'h0});"),
                           "con_in_cm_off": ("    wire signed [32:0] d   = $signed({b0[31], b0}) - $signed({1'b0, median});",
                                             "    wire signed [32:0] d   = $signed({b0[31], b0}) - $signed({{8{con[31]}}, con[31:8]});"),
                           "con_sign_flip": ("    wire signed [40:0]  dq    = $signed({b0[31], b0, 8'h0}) - $signed({{9{con[31]}}, con});",
                                             "    wire signed [40:0]  dq    = $signed({b0[31], b0, 8'h0}) + $signed({{9{con[31]}}, con});"),
                           # A-R3-4 (e) control: no window clear on a mode switch
                           "no_switch_clear": ("    wire               sw     = (j_off && win_cm) || (cm_fin && !win_cm);",
                                               "    wire               sw     = 1'b0;")}.items():
        dm = run_sims.run_mutant("det", "detector_r3.sv", a_, b_)
        out[f"det_mut_{name}"] = dm
        dmsg = {"blk_sel_ignored": "blk1_replay op"}.get(name)       # C-08: must fail on the 22-op replay itself
        L.append(line(f"rtl_sim_mutation_det_{name}_fails", f"detector mutation {name}: the det bench FAILS"
                      + (f" ({dmsg})" if dmsg else ""), {"pass": dm.get("pass"), "error": dm.get("error")},
                      dm.get("pass") is False and (dmsg is None or dmsg in (dm.get("log") or "")), "RTL-SIM"))
    fd = run_sims.run("fd")
    out["fd"] = fd
    L.append(line("rtl_sim_mode_transitions", "fsm + detector: an executed VERDICT TRUSTED over a latched margin_q lands "
                  "and stays in TRUSTED (A-R3-4 a); a CM-on block after a CM-off window with one hit raises no "
                  "margin_q (A-R3-4 e)", (fd.get("result") or {}), fd["pass"], "RTL-SIM"))
    late = ("    assign clear_hist = ((nstate == S_TRUSTED) && (state != S_TRUSTED))\n"
            "                     || ((nstate == S_PUF) && (state == S_ALARM));",
            "    logic clear_q;\n    always_ff @(posedge clk or negedge rst_n)\n        if (!rst_n) clear_q <= 1'b0;\n"
            "        else clear_q <= ((nstate == S_TRUSTED) && (state != S_TRUSTED)) || ((nstate == S_PUF) && (state == S_ALARM));\n"
            "    assign clear_hist = clear_q;")
    for name, f_, (a_, b_), msg in (("margin_late_clear", "fsm_r3.sv", late, "bounce:"),
                                    ("no_switch_clear", "detector_r3.sv",
                                     ("    wire               sw     = (j_off && win_cm) || (cm_fin && !win_cm);",
                                      "    wire               sw     = 1'b0;"), "carry-over:")):
        fm = run_sims.run_mutant("fd", f_, a_, b_)
        out[f"fd_mut_{name}"] = fm
        L.append(line(f"rtl_sim_mutation_fd_{name}_reproduces_old", f"the pre-fix RTL ({name}): the fd bench FAILS on "
                      f"its '{msg}' assertion (the old behaviour reproduced)",
                      {"pass": fm.get("pass"), "error": fm.get("error"),
                       "seen": [l.strip()[:400] for l in (fm.get("log") or "").splitlines() if msg in l][:1]},
                      fm.get("pass") is False and msg in (fm.get("log") or ""), "RTL-SIM"))
    out["xadc"] = xa = run_sims.run("xadc")
    L.append(line("rtl_sim_xadc_drp", "C-42: the DRP reader without R3_SIM reads and advances, resumes after a lost DRDY "
                  "(first, mid-stream, several in a row) and does not re-issue a slow read", {"pass": xa["pass"]},
                  xa["pass"], "RTL-SIM"))
    out["xadc_mut_no_watchdog"] = xm = run_sims.run_mutant("xadc", "xadc_r3.sv", "if (&wd) rd_pend <= 1'b0;", "")
    L.append(line("rtl_sim_mutation_xadc_no_watchdog_fails", "C-42 control: without the DRDY watchdog (the pre-fix reader) "
                  "the xadc bench FAILS on its 'reader stalled' assertion", {"pass": xm.get("pass"), "error": xm.get("error")},
                  xm.get("pass") is False and "reader stalled" in (xm.get("log") or ""), "RTL-SIM"))
    m = run_sims.run_mutant("core", "r3_core.sv", "cnt_gate <= rr_q || puf_busy;", "cnt_gate <= 1'b1;",
                            {"R3_NONCES": ",".join(n.hex() for n in nonces)})
    out["core_mut_count_gate_on"] = m
    caught = any(s in (m.get("log") or "") for s in ("CM ops re-alarmed DEGRADED", "CM-on B0 != CM-off median"))
    L.append(line("rtl_sim_mutation_count_gate_on_fails", "count gate forced on (the pre-A-R3-3 sensor): "
                  "the core sim FAILS on the CM-hold assertion", {"pass": m.get("pass"), "caught_by_cm_hold": caught,
                                                                 "error": m.get("error")},
                  m.get("pass") is False and caught, "RTL-SIM"))
    if r["pass"]:
        chk = v.check_sim(r["result"])
        out["verifier"] = chk
        L.append(line("rtl_sim_schr_through_r2_verifier", "3/3 sim frames accepted at their simulated device "
                      "time; 7/7 copies (incl. v3 ciphertext flip, v3 relabelled v2) rejected for their own reason; a frame delayed > TTL -> nonce_expired "
                      "(functional freshness only; real-time freshness is MEASURED-HW)",
                      chk["summary"], chk["pass"], "RTL-SIM"))
    (raw / "sim.json").write_text(json.dumps(out, indent=1, default=str))
    return L


# --------------------------------------------------------------------------- #
# RO-counter read discipline (R3_PUF_LOCK_HANDOFF.md section 9): CDC sim + formal
# --------------------------------------------------------------------------- #
CDC_READS, CDC_RATIOS, CDC_PHYS = 1_000_000, ("1.5", "2.58", "4.0", "0.7"), ("1.5", "2.58", "4.0")


def stage_cdc(raw: Path) -> list[dict]:
    import re
    sh = (f"bash vlsi/r3/formal/cdc/run_cdc_formal.sh >/dev/null 2>&1; "
          f"cat vlsi/r3/formal/cdc/build/cdc_formal.json; echo '@@SIM@@'; "
          f"sh vlsi/r3/tb/cdc/run_cdc.sh {CDC_READS} {' '.join(CDC_RATIOS)} 2>&1")
    p = subprocess.run(["docker", "run", "--rm", "-v", f"{REPO}:/repo", "-w", "/repo",
                        "ztiot-vlsi:v9-r3", "sh", "-c", sh],
                       capture_output=True, text=True, timeout=12 * 3600)
    fpart, _, spart = p.stdout.partition("@@SIM@@")
    try:
        fj = json.loads(fpart)
    except ValueError:
        fj = {"error": (p.stdout + p.stderr)[-2000:]}
    kv = lambda s: {k: v for k, v in re.findall(r"(\w+)=(\S+)", s)}
    sims: dict = {}
    for ln in spart.splitlines():
        if ln.startswith("CDC_SUMMARY"):
            d = kv(ln); sims.setdefault((d["rtl"], f"{float(d['ratio']):.2f}"), {})["summary"] = d
    for rtl in ("fixed", "old"):
        for r in CDC_RATIOS:
            log = R3 / "tb" / "cdc" / "build" / f"{rtl}_{r}.log"
            rings = [kv(l) for l in log.read_text().splitlines() if l.startswith("CDC_RING")] if log.exists() else []
            sims.setdefault((rtl, f"{float(r):.2f}"), {})["rings"] = rings
    (raw / "cdc.json").write_text(json.dumps({"formal": fj, "sim": {f"{k[0]}@{k[1]}": v for k, v in sims.items()},
                                              "reads": CDC_READS}, indent=1))
    I = lambda d, k: int(d.get(k, -1))

    def fixed_ok(r: str, phys: bool) -> bool:
        s = sims.get(("fixed", f"{float(r):.2f}"), {})
        rings, sm = s.get("rings") or [], s.get("summary") or {}
        return (len(rings) == 5 and sm != {}  # C-08: 4 sensing rings + the reference ring, all checked
                and all(I(g, "s_reads") >= CDC_READS and I(g, "p_reads") >= CDC_READS and I(g, "s_torn") == 0
                        and I(g, "s_exact_bad") == 0 and I(g, "p_torn") == 0 and I(g, "p_exact_bad") == 0
                        for g in rings)
                and I(sm, "puf_total_bad") == 0 and I(sm, "x_reads") == 0 and I(sm, "x_over_bound") == 0
                and (I(sm, "x_ffff") == 0 or not phys))

    def old_tears(r: str) -> bool:
        rings = sims.get(("old", f"{float(r):.2f}"), {}).get("rings") or []
        return len(rings) == 4 and all(I(g, "s_torn") > 0 and I(g, "p_torn") > 0 for g in rings)

    f = lambda t: (fj.get(t) or {}).get("status")
    return [
        line("cdc_formal_puf_reads_only_static", "fixed: PASS (abc pdr) + cover reached; pre-fix RTL: FAIL",
             {t: f(t) for t in ("puf_fixed", "puf_cover", "puf_old")},
             f("puf_fixed") == "PASS" and f("puf_cover") == "PASS" and f("puf_old") == "FAIL", "FORMAL"),
        line("cdc_formal_snapshot_stable_while_read", "multiclock: fixed PASS (abc pdr) + covers reached; "
             "pre-fix RTL: FAIL", {t: f(t) for t in ("snap_fixed", "snap_cover", "snap_old")},
             f("snap_fixed") == "PASS" and f("snap_cover") == "PASS" and f("snap_old") == "FAIL", "FORMAL"),
        line("cdc_sim_fixed_no_torn_read", f">= {CDC_READS} reads per ring per consumer at ring/clk ratios "
             f"{', '.join(CDC_PHYS)} (+0.7 stress): 0 torn, 0 inexact, PUF totals exact, no X, every window "
             "physical, no 16'hFFFF at the physical ratios",
             {r: sims.get(("fixed", f"{float(r):.2f}"), {}).get("summary") for r in CDC_RATIOS},
             all(fixed_ok(r, r in CDC_PHYS) for r in CDC_RATIOS), "RTL-SIM (CDC model)"),
        line("cdc_sim_prefix_rtl_tears", "mutation control: the pre-fix RTL tears on every ring, both "
             "consumers, at every ratio",
             {r: sims.get(("old", f"{float(r):.2f}"), {}).get("summary") for r in CDC_RATIOS},
             all(old_tears(r) for r in CDC_RATIOS), "RTL-SIM (CDC model)"),
    ]


# --------------------------------------------------------------------------- #
# POST-ROUTE resources
# --------------------------------------------------------------------------- #
#: ring<->clk crossing classes build_r3.tcl counts: 5 per ring, 16 sensing/PUF rings + the C-08
#: reference ring (u_ref). Builds before C-08 had 80 (16 rings); their stamped results keep their own
#: SHA and bitstream hash and are not re-judged by this predicate.
XING_KEYS = {(str(i), c) for i in range(17) for c in ("bin_to_gray", "snap_to_srd", "ack", "request", "count_gate")}
XING_CLASSES = len(XING_KEYS)
#: ring-loop LUTs r3_ro_loop.tcl locks: 3 per ring, the same 17 rings (48 before L-06 locked u_ref).
LOOP_LUTS = 17 * 3
# what build_r3.tcl writes per variant: the columns of its two exports, and every file the evidence must hold
XING_COLS = {"ring", "class", "from", "to", "worst_startpoint", "worst_endpoint", "exception", "requirement_ns", "slack_ns"}
RING_COLS = {"ring", "net", "loc", "bel", "pins", "loads", "route"}
# the measurements in r3_<variant>_build.json. A bool is an int in Python, so the types are checked by name.
INT_FIELDS = ("slice_luts", "slice_registers", "dsps", "ro_loop_cells", "ro_loop_cells_loc_fixed", "ro_loop_luts",
              "ro_loop_luts_match", "ro_loop_pins", "ro_loop_pins_match", "ro_loop_routes_fixed", "ro_loop_routes_match",
              "xing_paths", "xing_paths_ok", "xing_exceptions_ignored", "bus_skew_violated", "bus_skew_met")
NUMBER_FIELDS = ("wns_ns", "whs_ns", "block_ram_tile")     # Vivado counts half BRAM tiles
REPORT_FILES = ("timing_summary.rpt", "utilization.rpt", "utilization_hier.rpt", "drc.rpt", "clock_interaction.rpt",
                "methodology.rpt", "bus_skew.rpt", "exceptions_ignored.rpt", "ring_loops.txt", "xing_classes.txt")


VARIANTS = ("prod", "enrol", "keyleak")    # keyleak's mutation control needs prod's PUF too

# L-06: each rule alone must hold for EVERY variant; tests/unit/test_r3_resources.py breaks and disables them one at a time.
# d = the variant's build json + provenance, bitstream hash, HEAD and the two per-row exports.
BUILD_RULES = {
    "wns": lambda d: d["wns_ns"] >= 0,
    "whs": lambda d: d["whs_ns"] >= 0,
    "luts": lambda d: 0 <= d["slice_luts"] <= LUT_BUDGET,
    "bitstream_hash": lambda d: d["bit_sha256"] is not None and d["bit_sha256"] == d["provenance"]["bitstream_sha256"],
    "checkpoint": lambda d: bool(d["dcp_sha256"]),
    "built_at_head": lambda d: d["provenance"]["git_head"] == d["head"],
    "built_clean": lambda d: d["provenance"]["dirty"] is False,
}
LOOP_RULES = {
    "cells_fixed": lambda d: d["ro_loop_cells_loc_fixed"] == d["ro_loop_cells"] > 0,
    "lut_count": lambda d: d["ro_loop_luts"] == LOOP_LUTS,
    "luts_match": lambda d: d["ro_loop_luts_match"] == LOOP_LUTS,
    "pins_match": lambda d: d["ro_loop_pins_match"] == d["ro_loop_pins"] > 0,
    "routes_match": lambda d: d["ro_loop_routes_match"] == d["ro_loop_routes_fixed"] > 0,
}
XING_RULES = {
    "count": lambda d: d["xing_paths"] == XING_CLASSES,
    "count_ok": lambda d: d["xing_paths_ok"] == XING_CLASSES,
    "ignored": lambda d: d["xing_exceptions_ignored"] == 0,
    "skew_violated": lambda d: d["bus_skew_violated"] == 0,
    "skew_met": lambda d: d["bus_skew_met"] > 0,
    "rows": lambda d: {(r["ring"], r["class"]) for r in d["xing_rows"]} == XING_KEYS and len(d["xing_rows"]) == XING_CLASSES,
    "rows_fields": lambda d: all(set(r) == XING_COLS and all(r.values()) for r in d["xing_rows"]),
    "rows_exception": lambda d: all("datapath" in r["exception"].lower() and "max" in r["exception"].lower()
                                    for r in d["xing_rows"]),
    "rows_slack": lambda d: all(0 <= float(r["slack_ns"]) < math.inf for r in d["xing_rows"]),
    "rows_requirement": lambda d: all(0 < float(r["requirement_ns"]) < math.inf for r in d["xing_rows"]),
}


def read_rows(text: str) -> list[dict]:
    """A build_r3.tcl per-row export: '|'-separated, header first. Empty or uneven input, or a repeated column, is a ValueError."""
    head, *rows = [[c.strip() for c in x.split("|")] for x in text.splitlines()]
    if len(set(head)) != len(head):
        raise ValueError(f"repeated column in {head}")
    return [dict(zip(head, r, strict=True)) for r in rows]


def read_object(text: str) -> dict:
    d = json.loads(text)
    if not isinstance(d, dict):
        raise ValueError("top level is not an object")
    return d


def broken(rules: dict, d: dict) -> list[str]:
    """Names of the rules d breaks; a missing field breaks the rule (fails closed)."""
    out = []
    for name, rule in rules.items():
        try:
            ok = rule(d)
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok:
            out.append(name)
    return out


def ring_diff(a: list[dict], b: list[dict]) -> list[str]:
    """'ring/net: fields' for every loop net that differs; an incomplete table is itself a difference."""
    A, B = ({(r.get("ring"), r.get("net")): r for r in t} for t in (a, b))
    want = {(str(i), str(j)) for i in range(LOOP_LUTS // 3) for j in range(3)}
    if any(len(t) != LOOP_LUTS or set(m) != want or not all(set(r) == RING_COLS and all(r.values()) for r in t) for t, m in ((a, A), (b, B))):
        return ["incomplete table"]
    return [f"{i}/{j}: " + ",".join(f for f in A[i, j] if A[i, j][f] != B[i, j][f])
            for i, j in sorted(want, key=lambda k: (int(k[0]), int(k[1]))) if A[i, j] != B[i, j]]


def digest(p: Path) -> str | None:
    """sha256, or None if the file is missing, empty or cannot be read."""
    import hashlib
    try:
        t = p.read_bytes()
    except OSError:
        return None
    return hashlib.sha256(t).hexdigest() if t else None


def load_build(b: Path, v: str) -> dict:
    """One variant's build. A file that cannot be read or parsed goes into d["unreadable"] as {file: why}, never
    an exception: the batch must still be recorded, as FAIL."""
    bad = {}

    def read(name, parse, default):
        try:
            return parse((b / name).read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as e:
            bad[name] = getattr(e, "strerror", None) or f"{type(e).__name__}: {e}"   # strerror: no local path
            return default

    def table(name, cols):
        rows = read(name, read_rows, [])
        if name not in bad and not (rows and set(rows[0]) == cols):
            bad[name] = (f"missing columns {sorted(cols - set(rows[0]))}, unexpected columns {sorted(set(rows[0]) - cols)}"
                         if rows else "no rows")
        return rows

    record = f"r3_{v}_build.json"
    d = read(record, read_object, {})
    if not bad:
        wrong = {k: repr(d.get(k)) for k in INT_FIELDS if type(d.get(k)) is not int}
        wrong |= {k: repr(d.get(k)) for k in NUMBER_FIELDS if type(d.get(k)) not in (int, float) or not math.isfinite(d[k])}
        if type(d.get("ro_loc_locked")) is not bool:
            wrong["ro_loc_locked"] = repr(d.get("ro_loc_locked"))
        if wrong:
            bad[record] = f"missing or wrong type: {wrong}"
            d |= dict.fromkeys(wrong)       # None: every rule that uses the field fails
        d["provenance"] = read(f"r3_{v}.bit.provenance.json", read_object, None)
        d["bit_sha256"], d["dcp_sha256"], d["head"] = digest(b / f"r3_{v}.bit"), digest(b / f"r3_{v}_routed.dcp"), git("rev-parse", "HEAD")
        d["xing_rows"] = table(f"r3_{v}_xing_classes.txt", XING_COLS)
        d["ring_rows"] = table(f"r3_{v}_ring_loops.txt", RING_COLS)
    return d | {"unreadable": bad}


def copy_reports(b: Path, raw: Path) -> dict:
    """Reports and exports into the raw dir, LF, the machine name redacted; {name: sha256} of the non-empty ones.
    One that cannot be read is left out, so it counts as missing."""
    import hashlib
    import re
    out = {}
    for p in sorted(x for v in VARIANTS for pat in (f"r3_{v}_*.rpt", f"r3_{v}_*.txt") for x in b.glob(pat)):
        try:
            t = p.read_bytes()
        except OSError:
            continue
        t = re.sub(rb"(?m)^(\| Host\s+: ).*$", rb"\1(redacted)", t.replace(b"\r\n", b"\n"))
        (raw / p.name).write_bytes(t)
        if t.strip():
            out[p.name] = hashlib.sha256(t).hexdigest()
    return out


def stage_resources(raw: Path) -> list[dict]:
    b = R3 / "build"
    if not any((b / f"r3_{v}_build.json").exists() for v in VARIANTS):
        return [line("post_route_resources", f"LUT <= {LUT_BUDGET}", "no build", None, "POST-ROUTE")]
    D = {v: load_build(b, v) for v in VARIANTS}
    d = D["prod"]
    reports = copy_reports(b, raw)
    missing = [f for v in VARIANTS for f in (f"r3_{v}_{x}" for x in REPORT_FILES) if f not in reports]
    (raw / "resources.json").write_text(json.dumps({"builds": D, "reports_sha256": reports}, indent=1))

    def every(name, expected, rules, keys):
        bad = {v: broken(rules, D[v]) for v in VARIANTS}
        return line(name, f"prod, enrol AND keyleak: {expected}",
                    {v: {"broken_rules": bad[v], **{k: D[v].get(k) for k in keys}} for v in VARIANTS},
                    not any(bad.values()), "POST-ROUTE")

    def prod(name, expected, actual, rule):
        return line(name, expected, actual, not broken({name: rule}, d), "POST-ROUTE")
    diffs = {v: ring_diff(d.get("ring_rows", []), D[v].get("ring_rows", [])) for v in VARIANTS[1:]}
    unreadable = {v: D[v]["unreadable"] for v in VARIANTS if D[v]["unreadable"]}
    return [
        line("post_route_inputs_readable", "prod, enrol AND keyleak: build record, provenance and both exports present and "
             "parsed, exactly the expected columns, every measurement a finite number, the lock flag a boolean", unreadable, not unreadable, "POST-ROUTE"),
        prod("post_route_LUT", f"<= {LUT_BUDGET}", d.get("slice_luts"), lambda d: 0 <= d["slice_luts"] <= LUT_BUDGET),
        prod("post_route_FF", f"<= {FF_BUDGET} (reported)", d.get("slice_registers"),
             lambda d: 0 <= d["slice_registers"] <= FF_BUDGET),
        prod("post_route_BRAM36", f"<= {BRAM_BUDGET} (reported)", d.get("block_ram_tile"),
             lambda d: 0 <= d["block_ram_tile"] <= BRAM_BUDGET),
        prod("post_route_DSP", f"<= {DSP_BUDGET} (reported; A-R3-3b detector products infer DSP48s)", d.get("dsps"),
             lambda d: 0 <= d["dsps"] <= DSP_BUDGET),
        prod("post_route_timing", "WNS >= 0 and WHS >= 0", {"wns": d.get("wns_ns"), "whs": d.get("whs_ns")},
             lambda d: d["wns_ns"] >= 0 and d["whs_ns"] >= 0),
        every("post_route_builds_all_variants",
              f"WNS >= 0, WHS >= 0, LUTs <= {LUT_BUDGET}, bitstream hash equals its provenance, "
              "routed checkpoint present, built clean at HEAD",
              BUILD_RULES, ("wns_ns", "whs_ns", "slice_luts", "bit_sha256", "dcp_sha256")),
        prod("puf_ring_placement_locked", "rings LOC/BEL-locked in the production build", d.get("ro_loc_locked"),
             lambda d: d["ro_loc_locked"] is True),
        every("puf_ring_loops_locked_all_variants",
              f"every ring-loop cell LOC-fixed; the {LOOP_LUTS} net-keyed loop LUTs (16 PUF rings + the reference ring) on "
              "the recorded LOC/BEL, every input on its recorded LUT pin, every listed loop net on its "
              "recorded FIXED_ROUTE (r3_ro_loop.tcl)",
              LOOP_RULES, ("ro_loop_cells", "ro_loop_cells_loc_fixed", "ro_loop_luts", "ro_loop_luts_match", "ro_loop_pins",
                           "ro_loop_pins_match", "ro_loop_routes_fixed", "ro_loop_routes_match")),
        line("ring_loops_identical_all_variants",
             f"all {LOOP_LUTS} loop nets: same LOC, BEL, input pins, loads and full route in enrol and keyleak as in prod "
             "(r3_<variant>_ring_loops.txt)", {"differs_from_prod": diffs}, not any(diffs.values()), "POST-ROUTE"),
        every("ro_crossings_constrained_all_variants",
              f"all {XING_CLASSES} ring<->clk crossing classes (17 rings x bin->g_s1, "
              "snap->srd, ack, req, count gate) timed under max_delay -datapath_only with slack >= 0, none ignored "
              "or overridden, every bus_skew met (r3_ro_xing.tcl; one row per class in r3_<variant>_xing_classes.txt)",
              XING_RULES, ("xing_paths", "xing_paths_ok", "xing_exceptions_ignored", "bus_skew_violated", "bus_skew_met")),
        line("post_route_reports_committed", f"all {len(REPORT_FILES)} reports and exports of each variant, not empty; sha256 of "
             "each copy in the raw directory (LF, Host line redacted)", {"missing": missing, "sha256": reports}, not missing,
             "POST-ROUTE"),
    ]


def resources_or_fail(raw: Path) -> list[dict]:
    """stage_resources; an exception nobody foresaw is a FAIL line, so the batch is still stamped."""
    try:
        return stage_resources(raw)
    except Exception as e:                                     # noqa: BLE001 -- reported
        traceback.print_exc()
        (raw / "resources.json").write_text(json.dumps({"error": type(e).__name__}))
        return [line("post_route_resources", "the stage runs to its end", type(e).__name__, False, "POST-ROUTE")]


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="formal,sim,cdc,resources,hw")
    a = ap.parse_args()
    if not EV.clean():
        print("verify_r3: REFUSED -- tracked files modified; commit first")
        return 2
    sha = EV.head()
    utc = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    nonce = secrets.token_hex(8)
    out_dir = REPO / "results" / "r3"
    raw = out_dir / f"{sha[:7]}_{utc}_raw"
    raw.mkdir(parents=True, exist_ok=False)
    t0 = time.time()
    lines: list[dict] = []
    stages = a.stages.split(",")
    if "formal" in stages:
        print("[r3] formal ...", flush=True); lines += stage_formal(raw)
    if "sim" in stages:
        print("[r3] rtl sim ...", flush=True); lines += stage_sim(raw)
    if "cdc" in stages:
        print("[r3] cdc (counter read discipline) ...", flush=True); lines += stage_cdc(raw)
    if "resources" in stages:
        print("[r3] post-route resources ...", flush=True); lines += resources_or_fail(raw)
    if "hw" in stages:
        print("[r3] hardware ...", flush=True)
        from vlsi.r3.host import hw_stages
        lines += hw_stages.run_all(raw)
    # ---- stamp + validate + stale-file mutation control
    errs = EV.stamp(raw, since=t0 - 1, nonce=nonce, full=sha)
    val = EV.validate(raw, nonce=nonce, full=sha)
    mvals = {}
    for kind in ("stale_sha", "stale_nonce"):
        with tempfile.TemporaryDirectory() as td:
            cp = Path(td) / "batch"
            shutil.copytree(raw, cp)
            first = sorted(cp.glob("*.json"))[0]
            stale = json.loads(first.read_text())
            if kind == "stale_sha":
                stale["evidence"]["git_sha"] = "0" * 40
            else:
                stale["evidence"]["batch_nonce"] = "f" * 16
            (cp / f"planted_{kind}.json").write_text(json.dumps(stale))
            mvals[kind] = EV.validate(cp, nonce=nonce, full=sha)
    lines.append(line("evidence_stamped_and_validated", "every stage file sha==HEAD, clean, this nonce",
                      {"stamp_errors": errs, "validate": val}, not errs and val.get("pass") is True,
                      "SW-MEASURED"))
    lines.append(line("evidence_stale_file_fails_validator",
                      "validator FAILS with a planted stale-SHA file and with a stale-nonce file",
                      mvals, all(m.get("pass") is False for m in mvals.values()), "SW-MEASURED"))
    verdicts = [l["verdict"] for l in lines]
    overall = "FAIL" if "FAIL" in verdicts else ("INCOMPLETE" if "NOT-DONE" in verdicts else "PASS")
    summary = {"phase": "R3", "git_sha": sha, "utc": utc, "batch_nonce": nonce, "raw_dir": raw.name,
               "overall": overall, "lines": lines, "scope_not_done": SCOPE_NOT_DONE,
               "elapsed_s": round(time.time() - t0, 1),
               "evidence": {"git_sha": sha, "clean": EV.clean(), "batch_nonce": nonce}}
    path = out_dir / f"{sha[:7]}_{utc}.json"
    path.write_text(json.dumps(summary, indent=1, default=str))
    w = max(len(l["name"]) for l in lines)
    for l in lines:
        print(f"  [{l['verdict']:8}] {l['name']:<{w}}  {l['tier']}")
    for k, v in SCOPE_NOT_DONE.items():
        print(f"  [NOT-DONE] {k} -- {v}")
    print(f"result: {path.relative_to(REPO)}\nOVERALL: {overall}")
    return {"PASS": 0, "FAIL": 1}.get(overall, 2)


if __name__ == "__main__":
    from core.result_store import require_committed_tree
    require_committed_tree(__file__)
    sys.exit(main())
