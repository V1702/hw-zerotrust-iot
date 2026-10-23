"""A-R3-3 end-point error model test (config/r3_cm_model.json, pre-registered before any board run).

HYPOTHESIS (user 2026-10-23): every maximal run of contiguous real rounds adds one start and one
end snapshot error, so CM-on B0 variance = sigma_real^2 + m * sigma_e^2, m = 2 x runs.

m PER OP (option a, no RTL change): the real/dummy positions are a P2 secret; only the op's total
dummy count T (reg 0x20, last completed data op) is public. E[m | T] is computed exactly from the
RTL schedule (aes256_r3.sv) over all 2^18 values of lfsr_seed[17:0], assumed uniform (the seed is a
free-running 128-bit LFSR mixed with RO noise): D_1 = seed[17:16]; lf = seed[15:0] (0 -> 0xACE1);
for real rounds 2..14, D_r = lf[1:0], then lf <= {lf[14:0], lf15^lf13^lf12^lf10}. T = sum D_r;
runs = 1 + #{r in 2..14 : D_r > 0} (D_1 precedes round 1 and splits nothing).

CAPTURE (diagnostic use of an authenticated prod path; no new path): prod bitstream, normal
enrolment; UNCAL (cm_mode 0) then VERDICT QUARANTINED (cm_mode 1), never calibrated, so the
detector judges every op CLEAR (no rung, no ALARM, no margin freeze) and the output stays closed in
both states. Workload off; single-op GO, the op's T read after it completes; the freeze ring is
read after every burst of <= 64 ops and the record seq is checked gap-free.

    python -m vlsi.r3.host.cm_model

Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import random
import statistics as S
import struct
import sys
import time
from collections import defaultdict

import numpy as np

from vlsi.r3.host import hw_stages, r3_hw, r3_ref
from vlsi.r3.host.freeze_runs import frozen_window

CFG_PATH = hw_stages.REPO / "config" / "r3_cm_model.json"


# ----------------------------------------------------------------- schedule (RTL, exact)
def schedule(seed18: int) -> list[int]:
    """Dummy rounds before real rounds 1..14 for lfsr_seed[17:0] = seed18 (aes256_r3.sv)."""
    d = [seed18 >> 16 & 3]
    lf = seed18 & 0xFFFF or 0xACE1
    for _ in range(13):
        d.append(lf & 3)
        lf = (lf << 1 | (lf >> 15 ^ lf >> 13 ^ lf >> 12 ^ lf >> 10) & 1) & 0xFFFF
    return d


def em_table() -> dict:
    n, sm, unsplit = defaultdict(int), defaultdict(int), 0
    for s in range(1 << 18):
        d = schedule(s)
        n[sum(d)] += 1
        sm[sum(d)] += 2 * (1 + sum(x > 0 for x in d[1:]))
        unsplit += sum(x == 0 for x in d[1:])
    return {"e_m_given_t": {str(t): sm[t] / n[t] for t in sorted(n)},
            "p_t": {str(t): n[t] / (1 << 18) for t in sorted(n)},
            "e_m": sum(sm.values()) / (1 << 18), "p_boundary_unsplit": unsplit / (13 << 18)}


# ----------------------------------------------------------------- evaluation (pre-registered)
def lag1(xs: list[list[int]]) -> float:
    a = np.asarray(xs, float)
    return float(np.mean([np.corrcoef(a[:, i], a[:, i + 1])[0, 1] for i in range(13)]))


def bins_by_t(ts: list[int], k: int) -> list[list[int]]:
    """Quantile bins of whole T values: T goes to bin min(k-1, floor(k * #ops with smaller T / n))."""
    cnt = defaultdict(int)
    for t in ts:
        cnt[t] += 1
    below, b_of = 0, {}
    for t in sorted(cnt):
        b_of[t] = min(k - 1, k * below // len(ts))
        below += cnt[t]
    out = [[] for _ in range(k)]
    for i, t in enumerate(ts):
        out[b_of[t]].append(i)
    return out


def wls(x, y, n) -> tuple[float, float]:
    """Line through (E[m], var) points weighted by 1/SE^2 of a variance estimate, n / (2 var^2)."""
    y = np.asarray(y, float)
    slope, icpt = np.polyfit(np.asarray(x, float), y, 1, w=np.sqrt(np.asarray(n) / (2 * y ** 2)))
    return float(slope), float(icpt)


def evaluate(off: list[dict], on: list[dict], cfg: dict) -> dict:
    """off/on: per-op {"x": [14], "b0": int, "t": int} (warm-up already excluded)."""
    em = {int(t): v for t, v in cfg["derivation"]["e_m_given_t"].items()}
    acc = cfg["acceptance"]
    xo = np.asarray([r["x"] for r in off], float)
    b_off = np.asarray([r["b0"] for r in off], float)
    b_on = np.asarray([r["b0"] for r in on], float)
    var_round = float(np.mean(xo.var(axis=0)))                 # pooled per-round variance (ddof 0)
    se2 = var_round / 2                                        # sigma_e^2
    var_off = float(b_off.var())
    sr2 = max(0.0, var_off - 2 * se2)                          # sigma_real^2
    m_op = np.asarray([em[r["t"]] for r in on])
    pred_sd = float(np.sqrt(sr2 + m_op.mean() * se2))
    sd_on = float(b_on.std())
    med_off, med_on = S.median_low(b_off.tolist()), S.median_low(b_on.tolist())
    a_ok = abs(sd_on / pred_sd - 1) <= acc["A_sd_rel_tol"] and abs(med_on - med_off) <= acc["A_median_tol_counts"]

    k, nmin = acc["B_bins"], acc["B_min_ops_per_bin"]
    bins = bins_by_t([r["t"] for r in on], k)
    bx = [2.0] + [float(m_op[ix].mean()) for ix in bins if ix]
    by = [var_off] + [float(b_on[ix].var()) for ix in bins if ix]
    bn = [len(b_off)] + [len(ix) for ix in bins if ix]
    evaluable = all(len(ix) >= nmin for ix in bins)
    slope, icpt = wls(bx, by, bn)
    rng = np.random.default_rng(acc["B_bootstrap_seed"])
    boot = []
    for _ in range(acc["B_bootstrap_n"]):
        y = [float(b_off[rng.integers(0, len(b_off), len(b_off))].var())]
        y += [float(b_on[rng.choice(ix, len(ix))].var()) for ix in bins if ix]
        boot.append(wls(bx, y, bn)[0])
    ci = [float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))]
    b_ok = (evaluable and abs(slope / se2 - 1) <= acc["B_rel_tol"]
            and abs(icpt - sr2) <= acc["B_rel_tol"] * sr2)

    rho_off = lag1([r["x"] for r in off])
    rho_on = lag1([r["x"] for r in on])
    rho_pred = acc["C_factor"] * rho_off
    c_ok = abs(rho_on - rho_pred) <= acc["C_abs_tol"]
    return {
        "inputs": {"n_off": len(off), "n_on": len(on), "per_round_var_off": var_round,
                   "sigma_e": se2 ** 0.5, "sigma_e2": se2, "var_b0_off": var_off,
                   "sigma_real2": sr2, "mean_m_on": float(m_op.mean())},
        "A": {"pred_sd": pred_sd, "sd_on": sd_on, "sd_ratio": sd_on / pred_sd, "sd_off": float(b_off.std()),
              "median_off": med_off, "median_on": med_on, "pass": bool(a_ok)},
        "B": {"bins": [{"t_range": [min(on[i]["t"] for i in ix), max(on[i]["t"] for i in ix)],
                        "n": len(ix), "mean_e_m": float(m_op[ix].mean()), "var_b0": float(b_on[ix].var()),
                        "pred_var": sr2 + float(m_op[ix].mean()) * se2} for ix in bins if ix],
              "points_x": bx, "points_y": by, "evaluable": evaluable,
              "slope": slope, "slope_pred": se2, "slope_ci95_bootstrap": ci,
              "intercept": icpt, "intercept_pred": sr2, "pass": bool(b_ok)},
        "C": {"rho_off": rho_off, "rho_on": rho_on, "rho_pred": rho_pred, "pass": bool(c_ok)},
        "per_op_pred_sd": {"min": float(np.sqrt(sr2 + m_op.min() * se2)),
                           "max": float(np.sqrt(sr2 + m_op.max() * se2))},
        "verdict": "PASS" if a_ok and b_ok and c_ok else "FAIL"}


# ----------------------------------------------------------------- capture
def capture(b: r3_hw.R3Board, n_ops: int, rng: random.Random, last_seq: list) -> list[dict]:
    """n_ops single-op GO ops in bursts of <= 64; per op: T from 0x20; per burst: ring, gap check."""
    out = []
    while len(out) < n_ops:
        k = min(64, n_ops - len(out))
        ops0, fz0 = b.rd(r3_hw.R_OPS), b.rd(r3_hw.R_FZ_COUNT)
        ts = []
        for i in range(k):
            pt = [rng.getrandbits(32) for _ in range(4)]
            b.hl.transact_many([(r3_hw.OP_WRITE, r3_hw.R_PT + 4 * w, pt[w]) for w in range(4)]
                               + [(r3_hw.OP_WRITE, r3_hw.R_GO, 1)])
            t0 = time.perf_counter()
            while b.rd(r3_hw.R_OPS) != ops0 + i + 1:
                assert time.perf_counter() - t0 < 1.0, "op did not complete"
            ts.append(b.rd(r3_hw.R_FUC) & 0x3F)
        t0 = time.perf_counter()
        while b.rd(r3_hw.R_FZ_COUNT) != fz0 + k:
            assert time.perf_counter() - t0 < 1.0, "op not judged"
        fz = frozen_window(b)
        assert not fz["frozen"], "freeze ring froze"
        recs = fz["window"][-k:]
        assert b.rd(r3_hw.R_OPS) == ops0 + k, "extra op ran"
        for r, t in zip(recs, ts):
            if last_seq[0] is not None:
                assert r["seq"] == last_seq[0] + 1, f"gap: seq {r['seq']} after {last_seq[0]}"
            last_seq[0] = r["seq"]
            out.append({"seq": r["seq"], "x": r["x"], "b0": r["b0"], "t": t, "nx": r["nx"],
                        "mask": r["mask"], "state": r["state"], "det_state": r["det_state"],
                        "both": r["both"], "margin_q": r["margin_q"]})
    return out


def main(argv: list[str]) -> int:
    cfg = json.loads(CFG_PATH.read_text())
    proc = cfg["procedure"]
    table = em_table()
    assert table == {k: cfg["derivation"][k] for k in table}, "registered E[m|T] table does not reproduce"
    R = hw_stages.Run(hw_stages.REPO / "vlsi" / "reports" / "r3_cm_model_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    assert sha == cfg["bitstream_sha256"], "not the registered bitstream"
    hw_stages.enrolment(R)
    R.boot(R.prod, R.helper)                                   # -> UNCAL, no CALIB ever sent
    b = R.board
    kz = b.rd(r3_hw.R_KEY_IS_ZERO)
    b.diag(True)                                               # ack MAC checked under k_ctl
    pre = {"key_is_zero": kz, "alarm_cnt": b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": b.rd(r3_hw.R_MARGIN_CNT)}
    b.set_workload(False)
    rng, last = random.Random(proc["pt_seed"]), [None]
    modes, guard = {}, {}
    for name, verdict, want, cm in (("off", None, "UNCAL", False), ("on", r3_ref.V_QUARANTINED, "QUARANTINED", True)):
        if verdict is not None:
            a = b.ctl(r3_ref.CTL_VERDICT, bytes([verdict]))
            assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
            b.wait_state(want, 2.0)
        st = b.status()
        assert st.state == want and st.cm == cm and not st.calibrated and not st.out_open, st.raw
        t0 = time.time()
        ops = capture(b, proc["warmup_ops"] + proc[f"ops_{name}"], rng, last)
        st2 = b.status()
        guard[name] = {"state_before": st.state, "state_after": st2.state, "cm": [st.cm, st2.cm],
                       "calibrated": [st.calibrated, st2.calibrated], "out_open": [st.out_open, st2.out_open],
                       "span_s": time.time() - t0}
        modes[name] = ops
    post = {"alarm_cnt": b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": b.rd(r3_hw.R_MARGIN_CNT),
            "fz_status": f"{b.rd(r3_hw.R_FZ_STATUS):08x}"}
    b.diag(False)
    w = proc["warmup_ops"]
    off, on = modes["off"][w:], modes["on"][w:]
    every = off + on
    vac = {"key_is_zero": pre["key_is_zero"] == 0,
           "nx14_mask_full_b0_sum": all(r["nx"] == 14 and r["mask"] == 0x3FFF and r["b0"] == sum(r["x"]) for r in every),
           "off_t_all_zero": all(r["t"] == 0 for r in off), "on_t_positive": sum(r["t"] > 0 for r in on) > 0.99 * len(on),
           "never_both_or_margin": not any(r["both"] or r["margin_q"] for r in every),
           "no_alarm_no_margin": post["alarm_cnt"] == pre["alarm_cnt"] and post["margin_cnt"] == pre["margin_cnt"],
           "state_held": guard["off"]["state_after"] == "UNCAL" and guard["on"]["state_after"] == "QUARANTINED",
           "uncalibrated_output_closed": not any(guard[m]["calibrated"][1] or guard[m]["out_open"][1] for m in guard),
           "n_min": len(off) >= proc["ops_off"] and len(on) >= proc["ops_on"]}
    ev = evaluate(off, on, cfg) if all(vac.values()) else {"verdict": "FAIL", "reason": "vacuity"}
    t_hist = defaultdict(int)
    for r in on:
        t_hist[r["t"]] += 1
    out = {"test": "A-R3-3 end-point error model", "tier": cfg["tier"], "bitstream_sha256": sha,
           "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(),
           "script_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
           "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "capture_path": cfg["capture_path"],
           "pre": pre, "post": post, "guard": guard, "vacuity": vac, "evaluation": ev,
           "t_hist_on_info_only": {str(t): c for t, c in sorted(t_hist.items())},
           "warmup_excluded": {m: modes[m][:w] for m in modes}, "ops_off": off, "ops_on": on}
    path = hw_stages.REPO / "vlsi" / "reports" / f"r3_cm_model_{sha[:16]}.json"
    path.write_text(json.dumps(out))
    b.close()
    print(json.dumps({"vacuity": vac, "verdict": ev["verdict"]} | {k: ev.get(k) for k in ("inputs", "A", "C")}))
    print(json.dumps({k: v for k, v in ev.get("B", {}).items() if k != "bins"}))
    print(f"wrote {path.relative_to(hw_stages.REPO)}")
    return 0 if ev["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
