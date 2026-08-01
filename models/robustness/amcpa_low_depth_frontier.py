"""FUTURE_WORK §3.2 item 1 / §2.1 — the AM-CPA low-depth detection FRONTIER.

READ-ONLY. Trains nothing, writes no model artifact, modifies no eval generator,
no metric and no gate. Plan: ``AMCPA_LOW_DEPTH_FRONTIER_PLAN.md``.

The project records "v6 is blind to AM-CPA below modulation depth 0.18, and
NEITHER red-team battery tests that region". That is an anecdote at three
measured points (d0.18 / d0.10 / d0.05). This script turns it into a curve.

Four questions (plan §1):
  Q1  per-trace detection vs depth, on a dense grid down to 0.01
  Q2  detection at the DEPLOYED decision level, ZT_WINDOW_ALERT=10:3 consensus.
      Every AM-CPA number in this project is single-trace; the live system has
      voted 3-of-10 since 2026-07-26.
  Q3  UNKNOWN-head routing share vs depth (the open-set claim)
  Q4  a leakage-EFFECT-SIZE proxy vs depth -- is the attack useful down there?
      NOT a key-recovery rate: gen_amcpa has no plaintext or key. See §2.4.

ALL COHORTS ARE **SYNTHETIC** (models.robustness.amcpa_family.gen_amcpa), scored
against a detector trained on a deliberately disjoint parameterisation
(models.training_v2.data.fam_amcpa). Same-generator numbers are OPTIMISTIC and
must be reported as such.

Run (foreground, stderr to a FILE -- never 2>$null, it swallows tracebacks):

    python models/robustness/amcpa_low_depth_frontier.py --smoke
    python models/robustness/amcpa_low_depth_frontier.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if not (REPO / "models" / "training_v2").is_dir():  # pragma: no cover
    raise SystemExit(f"cannot locate repo root from {__file__}")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from models.training_data.generate_dataset import batch_power_features  # noqa: E402
from models.robustness.amcpa_family import (  # noqa: E402
    PROBE_SEED, TRACE_LEN, gen_amcpa,
)
from models.robustness.evaluate_ood import Predictor, class_names_for  # noqa: E402

V6 = "models/trained/zerotrust_ai_v6.h5"
V5 = "models/trained/zerotrust_ai_v5.h5"

# Dense below 0.10 (the unmeasured region); 0.18/0.10/0.05 kept so the curve is
# anchored to the published gate points.
DEPTH_GRID = (0.20, 0.18, 0.16, 0.14, 0.12, 0.10, 0.09, 0.08, 0.07,
              0.06, 0.05, 0.04, 0.03, 0.02, 0.01)
ANCHOR_DEPTHS = (0.18, 0.10, 0.05)      # v5 contrast + F-3 path validation

B_DEPTH = 2048          # ledger P3: tail rates need real cohorts
B_BENIGN = 8192         # the FP axis every detection number is read against
N = TRACE_LEN           # 2000
SEED = PROBE_SEED       # 20260720 -- the red-team / gate probe seed

WIN_SIZE, WIN_THRESH = 10, 3    # deployed ZT_WINDOW_ALERT=10:3
WIN_PERMS = 64                  # so the number is not one arbitrary ordering
CONF = 0.5                      # inference_engine.py:177, the deployed rule

# F-3 path validation: published v6 numbers this harness must reproduce before
# any NEW number is believed. d0.10 0.9531 (SERVING_LATENCY L2, both backends)
# / 0.965 (amcpa_gate_v6raw88sg); d0.18 1.0000.
F3_EXPECT = {0.10: (0.90, 1.00), 0.18: (0.97, 1.00)}

# gen_amcpa structure, read off the generator (NOT modified): period-64 carrier
# -> rfft bin n/64; 16 Hamming-weight symbols of n/16 samples -> sidebands at
# +-n/(n/16) = +-16 bins.
CARRIER_BIN = N // 64           # 31
SIDEBAND_OFF = 16
TVLA_T = 4.5                    # the |t| convention used in this project's V8.4
PROXY_MIN_T = 1.0               # below this the proxy cannot resolve an effect


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact binomial CI (ledger P3 -- no bare point estimates)."""
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return round(lo, 5), round(hi, 5)


def window_consensus(mask: np.ndarray, seed: int, size: int = WIN_SIZE,
                     thresh: int = WIN_THRESH, perms: int = WIN_PERMS) -> dict:
    """P(window fires) under the deployed size:thresh consensus.

    Traces in a cohort are i.i.d., which is exactly what a sustained same-depth
    campaign presents to the deployed pipeline. Averaged over random
    permutations so the rate is not an artefact of one trace ordering.
    """
    n = (len(mask) // size) * size
    if n == 0:
        return {"rate": float("nan"), "sd": float("nan"), "n_windows": 0}
    rng = np.random.default_rng(seed)
    m = mask.astype(np.int8)
    rates = []
    for _ in range(perms):
        p = rng.permutation(len(m))[:n]
        w = m[p].reshape(-1, size).sum(axis=1)
        rates.append(float((w >= thresh).mean()))
    return {"rate": round(float(np.mean(rates)), 5),
            "sd": round(float(np.std(rates)), 5),
            "n_windows": n // size}


def sideband_stat(raw: np.ndarray) -> np.ndarray:
    """Per-trace AM sideband band-power at the known carrier +- symbol rate.

    Observable from the traces alone -- no envelope, no key, no generator
    change. This is the attacker's most favourable case (exact carrier and
    symbol rate known).
    """
    sp = np.abs(np.fft.rfft(raw.astype(np.float64), axis=1)) ** 2
    lo, hi = CARRIER_BIN - SIDEBAND_OFF, CARRIER_BIN + SIDEBAND_OFF
    return sp[:, lo] + sp[:, hi]


def welch_t(a: np.ndarray, b: np.ndarray) -> float:
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    d = np.sqrt(va + vb)
    return float((a.mean() - b.mean()) / d) if d > 0 else 0.0


def traces_to_effect(t: float, n_used: int, target: float = TVLA_T) -> float:
    """|t| grows as sqrt(n) -> traces needed to reach |t| = target."""
    if abs(t) <= 0:
        return float("inf")
    return float(n_used * (target / abs(t)) ** 2)


def score_cohort(pred: Predictor, raw: np.ndarray, fv: int) -> dict:
    dist = pred.distribution(batch_power_features(raw, fv))
    probs = dist["probs"]
    ids = np.asarray(dist["class_ids"])
    names = class_names_for(probs.shape[1])
    p1 = probs.max(axis=1)
    n_cls = probs.shape[1]
    unk = n_cls - 1 if n_cls >= 9 else None      # v5 is 8-class: no UNKNOWN
    return {"ids": ids, "p1": p1, "names": names, "unknown_id": unk,
            "n_classes": n_cls}


def summarise(s: dict, depth: float, seed: int) -> dict:
    ids, p1 = s["ids"], s["p1"]
    n = len(ids)
    flagged = ids != 0
    k = int(flagged.sum())
    lo, hi = clopper_pearson(k, n)
    unk_id = s["unknown_id"]
    unk = (ids == unk_id) if unk_id is not None else np.zeros(n, bool)
    # confident miss: called NO_ATTACK with >=0.5 mass on it (FUTURE_WORK §4.2)
    cmiss = (ids == 0) & (p1 >= CONF)
    ck = int(cmiss.sum())
    clo, chi = clopper_pearson(ck, n)
    counts = {s["names"][c]: int((ids == c).sum()) for c in sorted(set(ids.tolist()))}
    return {
        "depth": depth,
        "n": n,
        "flag_rate": round(float(flagged.mean()), 5),
        "flag_ci95": [lo, hi],
        "unknown_rate": round(float(unk.mean()), 5),
        "routing_share": (round(float(unk.sum() / k), 5) if k else None),
        "confident_miss_rate": round(float(cmiss.mean()), 5),
        "confident_miss_ci95": [clo, chi],
        "mean_p1": round(float(p1.mean()), 5),
        "window_10_3": window_consensus(flagged, seed),
        "dominant": max(counts, key=counts.get),
        "breakdown": counts,
    }


def interp_crossing(rows: list, key: str, level: float = 0.50) -> float | None:
    """Depth at which a monotone-ish rate crosses `level`, linearly interpolated.

    Rows are ordered by DESCENDING depth. Returns None if never crossed inside
    the measured grid (report that honestly rather than extrapolating).
    """
    def val(r):
        v = r[key]
        return v["rate"] if isinstance(v, dict) else v
    pts = [(r["depth"], val(r)) for r in rows if r["depth"] > 0]
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if v0 >= level > v1:
            if v0 == v1:
                return round(d1, 4)
            f = (v0 - level) / (v0 - v1)
            return round(d0 + f * (d1 - d0), 4)
    return None


def run_model(tag: str, model: str, depths, b_depth: int, b_benign: int,
              keep_raw: bool) -> tuple[dict, dict]:
    print(f"\n=== {tag}: {model} ===", flush=True)
    pred = Predictor(model)
    fv = pred.feature_version
    rows, raws = [], {}

    for depth in (0.0,) + tuple(depths):
        B = b_benign if depth == 0.0 else b_depth
        t0 = time.time()
        # each cohort gets its OWN rng(seed) -> a cohort's numbers never depend
        # on which other depths were swept alongside it (eval_amcpa_gate.sweep)
        rng = np.random.default_rng(SEED)
        raw = gen_amcpa(B, N, rng, depth)
        if keep_raw:
            raws[depth] = raw
        s = score_cohort(pred, raw, fv)
        row = summarise(s, depth, seed=SEED + int(depth * 1000))
        rows.append(row)
        print(f"  d={depth:<5.2f} B={B:<5d} flag {row['flag_rate']:.4f} "
              f"[{row['flag_ci95'][0]:.4f},{row['flag_ci95'][1]:.4f}]  "
              f"win10:3 {row['window_10_3']['rate']:.4f}  "
              f"unk {row['unknown_rate']:.4f}  "
              f"cmiss {row['confident_miss_rate']:.4f}  "
              f"-> {row['dominant']}   ({time.time()-t0:.1f}s)", flush=True)

    benign = rows[0]
    out = {
        "model": model,
        "n_classes": rows[0]["breakdown"] and None,   # filled below
        "feature_version": fv,
        "benign_control": {
            "trace_fp": benign["flag_rate"],
            "trace_fp_ci95": benign["flag_ci95"],
            "window_10_3_fp": benign["window_10_3"]["rate"],
            "n": benign["n"],
        },
        "d50_trace": interp_crossing(rows, "flag_rate"),
        "d50_window_10_3": interp_crossing(rows, "window_10_3"),
        "d90_trace": interp_crossing(rows, "flag_rate", 0.90),
        "d90_window_10_3": interp_crossing(rows, "window_10_3", 0.90),
        "results": rows,
    }
    out.pop("n_classes")
    return out, raws


def f3_validate(v6_out: dict) -> dict:
    """Gate F-3: reproduce published numbers before believing new ones."""
    fr = {r["depth"]: r["flag_rate"] for r in v6_out["results"]}
    checks = []
    for d, (lo, hi) in F3_EXPECT.items():
        if d not in fr:
            continue
        checks.append({"depth": d, "measured": fr[d], "expected_range": [lo, hi],
                       "pass": bool(lo <= fr[d] <= hi)})
    return {"checks": checks, "pass": all(c["pass"] for c in checks) if checks else False}


def attacker_proxy(raws: dict) -> dict:
    """Q4 -- leakage EFFECT SIZE vs depth. NOT a key-recovery success rate."""
    if 0.0 not in raws:
        return {}
    base = sideband_stat(raws[0.0])
    rows = []
    for depth in sorted((d for d in raws if d > 0), reverse=True):
        st = sideband_stat(raws[depth])
        t = welch_t(st, base)
        n_used = min(len(st), len(base))
        # Below |t| ~ 1 the two-group statistic is indistinguishable from noise
        # at this cohort size (the sign even flips), so extrapolating a trace
        # count from it would be fabricating precision. Report the floor
        # instead: "not resolvable at n=<n_used>".
        resolvable = abs(t) >= PROXY_MIN_T and t > 0
        rows.append({
            "depth": depth,
            "welch_t_vs_benign": round(t, 3),
            "n_per_group": n_used,
            "below_proxy_resolution": not resolvable,
            "traces_to_t4.5": (round(traces_to_effect(t, n_used), 1)
                               if resolvable else None),
            "sideband_power_ratio": round(float(st.mean() / base.mean()), 4),
        })
    return {
        "what_this_is": "Leakage EFFECT-SIZE proxy: Welch t of AM sideband "
                        "band-power (rfft bins %d and %d, i.e. the period-64 "
                        "carrier +- the 16-symbol rate) for each depth cohort "
                        "vs the depth-0 benign control, extrapolated as |t| ~ "
                        "sqrt(n) to the traces needed to reach |t|=4.5."
                        % (CARRIER_BIN - SIDEBAND_OFF, CARRIER_BIN + SIDEBAND_OFF),
        "what_this_is_NOT": "NOT a CPA key-recovery success rate. gen_amcpa has "
                            "no plaintext and no key, so no real CPA can be run "
                            "against it.",
        "direction_of_the_bound": "traces_to_t4.5 is an UPPER bound on attacker "
                                  "cost, i.e. it errs in the DEFENDER-FRIENDLY "
                                  "direction and must never be quoted as proof "
                                  "that low-depth AM-CPA is impractical. A "
                                  "two-group t-test on sideband band-power is a "
                                  "WEAKER attack than CPA: it uses the carrier "
                                  "and symbol rate but NOT the per-trace "
                                  "Hamming-weight hypotheses a real attacker "
                                  "correlates against, and it discards the "
                                  "sideband PHASE. A real attacker with "
                                  "plaintext knowledge needs strictly fewer "
                                  "traces than this, by an unmeasured factor.",
        "tvla_threshold": TVLA_T,
        "results": rows,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true",
                    help="tiny run: anchors only, B=128, to time the path")
    ap.add_argument("--v5-anchors-only", action="store_true",
                    help="stuck protocol: drop the v5 contrast to anchor depths")
    ap.add_argument("--out", default="models/robustness/reports/"
                                     "amcpa_low_depth_frontier.json")
    a = ap.parse_args()

    depths = ANCHOR_DEPTHS if a.smoke else DEPTH_GRID
    b_depth = 128 if a.smoke else B_DEPTH
    b_benign = 256 if a.smoke else B_BENIGN

    t0 = time.time()
    v6_out, raws = run_model("v6 (primary)", V6, depths, b_depth, b_benign,
                             keep_raw=True)
    f3 = f3_validate(v6_out)
    print(f"\nF-3 path validation: {'PASS' if f3['pass'] else 'FAIL'}  {f3['checks']}",
          flush=True)

    v5_depths = ANCHOR_DEPTHS if (a.smoke or a.v5_anchors_only) else depths
    v5_out, _ = run_model("v5 (contrast)", V5, v5_depths, b_depth, b_benign,
                          keep_raw=False)

    proxy = attacker_proxy(raws)
    if proxy:
        print("\n=== Q4 attacker-cost PROXY (not key recovery) ===", flush=True)
        for r in proxy["results"]:
            tt = ("  below proxy resolution" if r["below_proxy_resolution"]
                  else f"{r['traces_to_t4.5']:>14.1f}")
            print(f"  d={r['depth']:<5.2f} welch_t {r['welch_t_vs_benign']:>10.3f}  "
                  f"traces_to_t4.5 {tt}  "
                  f"sideband x{r['sideband_power_ratio']:.4f}", flush=True)

    report = {
        "study": "AM-CPA low-depth detection frontier "
                 "(FUTURE_WORK.md §3.2 item 1 / §2.1; "
                 "plan AMCPA_LOW_DEPTH_FRONTIER_PLAN.md)",
        "date": "2026-08-01",
        "read_only": True,
        "data_provenance": "SYNTHETIC",
        "honesty": {
            "traces": "SYNTHETIC -- models.robustness.amcpa_family.gen_amcpa. "
                      "Never captured on real silicon; the six real Nexys A7 "
                      "captures contain no AM-CPA.",
            "optimism": "Same-generator evaluation. The eval parameterisation "
                        "is deliberately disjoint from the training family "
                        "models.training_v2.data.fam_amcpa (AMCPA_HARDENING_"
                        "PLAN.md §0.4), so this measures generalisation rather "
                        "than memorisation -- but it is still ONE attack model "
                        "and the numbers are optimistic relative to silicon.",
            "window_consensus": "window_10_3 assumes a SUSTAINED same-depth "
                                "campaign, i.e. 10 consecutive inferences drawn "
                                "from the same cohort. Its FP counterpart is in "
                                "benign_control.window_10_3_fp and must be "
                                "quoted with it, never alone.",
        },
        "config": {"depth_grid": list(depths), "B_depth": b_depth,
                   "B_benign": b_benign, "N": N, "seed": SEED,
                   "window": f"{WIN_SIZE}:{WIN_THRESH}",
                   "window_perms": WIN_PERMS, "conf_threshold": CONF,
                   "smoke": a.smoke},
        "f3_path_validation": f3,
        "v6": v6_out,
        "v5": v5_out,
        "attacker_cost_proxy": proxy,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    dest = REPO / a.out
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nwrote {dest}  ({report['elapsed_sec']}s)", flush=True)

    print("\n=== FRONTIER SUMMARY (SYNTHETIC) ===")
    for tag, o in (("v6", v6_out), ("v5", v5_out)):
        print(f"  {tag}: d50 trace {o['d50_trace']}  d50 win10:3 "
              f"{o['d50_window_10_3']}  d90 trace {o['d90_trace']}  "
              f"d90 win10:3 {o['d90_window_10_3']}  | benign FP trace "
              f"{o['benign_control']['trace_fp']} win "
              f"{o['benign_control']['window_10_3_fp']}")


if __name__ == "__main__":
    main()
