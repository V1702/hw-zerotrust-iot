"""`stochastic_markov_glitch` — the DEPLOYED-PATH detection frontier.

FUTURE_WORK §3.2 item 2. Plan: ``MARKOV_CONFIDENT_MISS_PLAN.md`` (tasks M2–M5).

**READ-ONLY.** Trains nothing, writes no model artifact, modifies no eval
generator, no metric and no bar. Sets no environment variable outside this
process and never calls ``setx``.

The project's worst published number is ``open-set recall 0.8567`` with
``7.33%`` missed *confidently*, from ``RED_TEAM_EVALUATION_V6.md`` §6.3 at
**n=300**. Three things make that a poor description of the fielded system:

  1. it is an **argmax** rate, but the deployed rule is
     ``inference_engine.py:191`` = argmax **and** ``confidence >= 0.5``. The
     triage probe measured ``subthreshold_attack_rate`` **0.2031**, i.e. a fifth
     of the cohort is predicted-attack-then-discarded;
  2. ``ZT_WINDOW_ALERT=10:3`` did not exist anywhere in the deployed path when
     0.8567 was measured (``RED_TEAM_EVALUATION_V6.md`` §6.4). It has been
     armed since 2026-07-26;
  3. 7.33% is 22/300 — under-powered per ledger P3 (B >= 4096 + Clopper-Pearson).

So this script measures four nested decision rungs, each quoted with its own
benign false-positive rate, over a severity sweep, and decomposes every trace
into one of five mutually exclusive outcomes.

ALL COHORTS ARE **SYNTHETIC**. The six real Nexys A7-50T captures contain no
Markov glitch. Same-generator numbers are optimistic relative to silicon.

Run (stderr to a FILE -- never 2>$null, it swallows tracebacks):

    python models/robustness/markov_confident_miss.py --smoke
    python models/robustness/markov_confident_miss.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if not (REPO / "models" / "training_v2").is_dir():  # pragma: no cover
    raise SystemExit(f"cannot locate repo root from {__file__}")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from models.training_data.generate_dataset import batch_power_features, gen_normal  # noqa: E402
from models.robustness.evaluate_ood import Predictor, class_names_for  # noqa: E402
from models.robustness.markov_family import (  # noqa: E402
    PUBLISHED_B, PUBLISHED_N, PUBLISHED_SEED, gen_markov, verify_anchor,
)
# Reuse the DEPLOYED window semantics rather than reimplementing them: these are
# the exact estimators §4 T2 was verified with.
from models.robustness.triage_band_verify import sliding_rate, tumbling_rate  # noqa: E402
from core.ai_defense.triage_band import decide, margin_of, parse_triage_band  # noqa: E402

V6 = "models/trained/zerotrust_ai_v6.h5"

N = 2000
SEED = 20260801
CONF = 0.5                       # inference_engine.py:191, the deployed rule
BAND = "0.0:0.20"                # §4 T1 recommended point; set IN-PROCESS only
WIN_SIZE, WIN_THRESH = 10, 3     # deployed ZT_WINDOW_ALERT=10:3

B_ANCHOR = 4096                  # ledger P3: tail rates need real cohorts
B_SWEEP = 2048
B_BENIGN = 8192

#: Descending, anchored at the published cohort (scale=1.0).
SCALE_GRID = (1.50, 1.25, 1.00, 0.80, 0.60, 0.50, 0.40, 0.30, 0.20, 0.10)

#: GATE M2/M3 — published values this harness must reproduce BEFORE any new
#: number is believed. Copied from their sources; never edited to match a result.
#:   red team  RED_TEAM_EVALUATION_V6.md §6.3           (n=300, published seed)
#:   probe     vlsi/reports/triage_queue_rate_probe.json (n=2048)
PUBLISHED_EXACT = {"open_set_recall": 0.8567, "confidently_no_attack": 0.0733}
PUBLISHED_PROBE = {"attack_pred_rate": 0.8584, "subthreshold_attack_rate": 0.20312,
                   "block_rate": 0.65527, "n": 2048}

BUCKETS = ("detected_unknown", "detected_known", "subthreshold_attack",
           "missed_unconfident", "missed_confident")


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> list:
    """Exact binomial CI (ledger P3 — no bare point estimates)."""
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return [round(lo, 5), round(hi, 5)]


def rate(k: int, n: int) -> dict:
    return {"k": int(k), "n": int(n), "rate": round(k / n, 5),
            "ci95": clopper_pearson(int(k), int(n))}


def ci_contains(ci: list, value: float) -> bool:
    return bool(ci[0] <= value <= ci[1])


def score(pred: Predictor, raw: np.ndarray) -> dict:
    """Deployed single-trace tiled path -> ids, top-1 confidence, margin."""
    feats = batch_power_features(raw, feature_version=pred.feature_version)
    dist = pred.distribution(feats)
    probs = dist["probs"]
    return {"feats": feats,
            "ids": np.asarray(dist["class_ids"]),
            "p1": np.asarray(dist["confidences"], dtype=np.float64),
            "margin": np.array([margin_of(p) for p in probs], dtype=np.float64),
            "probs": probs,
            "names": class_names_for(probs.shape[1])}


def analyse(s: dict, scale: float, band) -> dict:
    """The five-bucket decomposition and the four decision rungs."""
    ids, p1, mg = s["ids"], s["p1"], s["margin"]
    n = len(ids)
    n_cls = s["probs"].shape[1]
    unk_id = n_cls - 1 if n_cls >= 9 else None

    conf = p1 >= CONF
    is_atk_pred = ids != 0
    b = {
        "detected_unknown": is_atk_pred & conf & (ids == unk_id)
                            if unk_id is not None else np.zeros(n, bool),
        "detected_known": is_atk_pred & conf & (ids != unk_id)
                          if unk_id is not None else (is_atk_pred & conf),
        "subthreshold_attack": is_atk_pred & ~conf,
        "missed_unconfident": ~is_atk_pred & ~conf,
        "missed_confident": ~is_atk_pred & conf,
    }
    stacked = np.stack([b[k] for k in BUCKETS])
    assert stacked.sum(axis=0).max() == 1 and stacked.sum(axis=0).min() == 1, \
        "buckets must partition the cohort exactly"

    # ---- the four rungs, nested -----------------------------------------
    r1 = is_atk_pred                       # published convention
    r2 = is_atk_pred & conf                # inference_engine.py:191 == is_attack
    decisions = np.array([decide(bool(a), float(c), float(m), band)
                          for a, c, m in zip(r2, p1, mg)])
    quarantined = decisions == "quarantine"
    blocked = decisions == "block"
    not_allowed = decisions != "allow"

    return {
        "scale": scale,
        "n": n,
        "buckets": {k: rate(int(b[k].sum()), n) for k in BUCKETS},
        "rungs": {
            "R1_argmax": rate(int(r1.sum()), n),
            "R2_deployed_trace": rate(int(r2.sum()), n),
            "R3_window_10_3": {
                "tumbling": round(tumbling_rate(r2), 5),
                "sliding": round(sliding_rate(r2), 5),
            },
            "R4_band_0.0_0.20": {
                "block": round(float(blocked.mean()), 5),
                "quarantine": round(float(quarantined.mean()), 5),
                "quarantine_ci95": clopper_pearson(int(quarantined.sum()), n),
                "allow": round(float((decisions == "allow").mean()), 5),
                "not_allowed": round(float(not_allowed.mean()), 5),
                "window_quarantine_tumbling": round(tumbling_rate(quarantined), 5),
                "window_quarantine_sliding": round(sliding_rate(quarantined), 5),
                "window_not_allowed_sliding": round(sliding_rate(not_allowed), 5),
            },
        },
        "mean_p1": round(float(p1.mean()), 5),
        "mean_margin": round(float(mg.mean()), 5),
        "unknown_rate": (round(float((ids == unk_id).mean()), 5)
                         if unk_id is not None else None),
        "breakdown": {s["names"][c]: int((ids == c).sum())
                      for c in sorted(set(ids.tolist()))},
        "dominant": s["names"][int(np.bincount(ids, minlength=n_cls).argmax())],
    }


def interp_crossing(rows: list, get, level: float = 0.50):
    """Scale at which a rate crosses `level`. Rows ordered by DESCENDING scale.

    Returns None when the crossing is outside the measured grid — reported
    honestly rather than extrapolated.
    """
    pts = [(r["scale"], get(r)) for r in rows]
    for (s0, v0), (s1, v1) in zip(pts, pts[1:]):
        if v0 >= level > v1:
            if v0 == v1:
                return round(s1, 4)
            f = (v0 - level) / (v0 - v1)
            return round(s0 + f * (s1 - s0), 4)
    return None


# ------------------------------------------------------------------ M5 ----- #
def aux_gate_probe(model_path: str):
    """A read-only view of the v6 aux gate value `a` in (0,1).

    `a` is the post-sigmoid, pre-StopGradient output of layer
    ``clock_phase_aux``; `a >= 0.5` <=> the aux logit is above its calibrated
    tau <=> the trace is routed to UNKNOWN. Builds a functional view over the
    existing weights: trains nothing, writes nothing, modifies nothing.

    The gate is ``sigmoid(50*(logit - tau))``, so `a` saturates to {0, 1} and its
    percentiles carry no information. The informative quantity is the
    PRE-ACTIVATION ``z = 50*(logit - tau)``: its sign is the routing decision and
    its magnitude is the distance to threshold in gate units (``z/50`` is the
    raw logit margin). Both are returned.

    Returns ``f(feats) -> (a, z)``, or ``None`` if the graph has no such layer.
    """
    import tensorflow as tf
    m = tf.keras.models.load_model(model_path)
    try:
        layer = m.get_layer("clock_phase_aux")
    except ValueError:
        return None
    hidden = tf.keras.Model(m.input, layer.input)
    W, bvec = layer.get_weights()

    def f(feats: np.ndarray):
        seq = np.repeat(np.asarray(feats, np.float32)[:, None, :], 100, axis=1)
        h = np.asarray(hidden.predict(seq, verbose=0))
        z = (h @ W + bvec).ravel().astype(np.float64)
        return 1.0 / (1.0 + np.exp(-z)), z
    return f


def pctiles(x: np.ndarray) -> dict:
    q = (1, 5, 25, 50, 75, 95, 99)
    return {f"p{p}": round(float(np.percentile(x, p)), 6) for p in q}


# ---------------------------------------------------------------- main ----- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true",
                    help="tiny run to time the path: 3 scales, small cohorts")
    ap.add_argument("--scales-5", action="store_true",
                    help="stuck protocol §5.3: cut the grid to five scales")
    ap.add_argument("--out", default="models/robustness/reports/"
                                     "markov_confident_miss.json")
    a = ap.parse_args()

    assert "ZT_TRIAGE_BAND" not in os.environ or not os.environ["ZT_TRIAGE_BAND"], \
        "ZT_TRIAGE_BAND is set in this environment; this study must run with it " \
        "unset and pass the band explicitly (nothing is promoted here)"
    band = parse_triage_band(BAND)

    t0 = time.time()

    # ---- GATE M1 -------------------------------------------------------- #
    anchor = verify_anchor()
    print(f"GATE M1 bit-identity: {'PASS' if anchor['pass'] else 'FAIL'} "
          f"(max|diff| {anchor['max_abs_diff']})", flush=True)
    if not anchor["pass"]:
        print("STOP: severity axis is not an extension of the published cohort.")
        return 1

    scales = ((1.5, 1.0, 0.5) if a.smoke else
              (1.5, 1.0, 0.6, 0.3, 0.1) if a.scales_5 else SCALE_GRID)
    b_anchor = 256 if a.smoke else B_ANCHOR
    b_sweep = 256 if a.smoke else B_SWEEP
    b_benign = 512 if a.smoke else B_BENIGN

    pred = Predictor(V6)
    fv = pred.feature_version
    print(f"predictor {V6} feature_version={fv}", flush=True)

    # ---- GATE M2a: EXACT reproduction of the published red-team cohort --- #
    # Same generator, same seed, same n=300 -> must give 0.8567 / 0.0733 exactly.
    s_pub = score(pred, gen_markov(PUBLISHED_B, PUBLISHED_N,
                                   np.random.default_rng(PUBLISHED_SEED)))
    pub_recall = round(float((s_pub["ids"] != 0).mean()), 4)
    pub_cmiss = round(float(((s_pub["ids"] == 0) & (s_pub["p1"] >= CONF)).mean()), 4)
    m2a = {"n": PUBLISHED_B, "seed": PUBLISHED_SEED,
           "open_set_recall": pub_recall,
           "confidently_no_attack": pub_cmiss,
           "expected": PUBLISHED_EXACT,
           "pass": bool(pub_recall == PUBLISHED_EXACT["open_set_recall"]
                        and pub_cmiss == PUBLISHED_EXACT["confidently_no_attack"])}
    print(f"GATE M2a exact reproduction: {'PASS' if m2a['pass'] else 'FAIL'}  "
          f"recall {pub_recall} (want {PUBLISHED_EXACT['open_set_recall']})  "
          f"cmiss {pub_cmiss} (want {PUBLISHED_EXACT['confidently_no_attack']})",
          flush=True)
    if not m2a["pass"]:
        print("STOP: harness cannot reproduce a published number; no new number "
              "is reported off it (plan §4 stuck protocol 2).")
        json.dump({"gate_m1": anchor, "gate_m2a": m2a},
                  open(REPO / a.out, "w"), indent=2)
        return 1

    # ---- benign control (scale 0.0 == gen_normal, verified) -------------- #
    rb = np.random.default_rng(SEED + 7)
    benign_raw = gen_markov(b_benign, N, rb, scale=0.0)
    rb2 = np.random.default_rng(SEED + 7)
    benign_equiv = bool(np.array_equal(benign_raw, gen_normal(b_benign, N, rb2)))
    print(f"benign control == canonical gen_normal: {benign_equiv}", flush=True)
    t = time.time()
    benign = analyse(score(pred, benign_raw), 0.0, band)
    print(f"  benign  B={b_benign:<5d} R1 {benign['rungs']['R1_argmax']['rate']:.4f} "
          f"R2 {benign['rungs']['R2_deployed_trace']['rate']:.4f}  "
          f"R3sl {benign['rungs']['R3_window_10_3']['sliding']:.5f}  "
          f"R4quar {benign['rungs']['R4_band_0.0_0.20']['quarantine']:.4f}  "
          f"({time.time()-t:.1f}s)", flush=True)

    # ---- the sweep ------------------------------------------------------- #
    rows, anchor_feats, anchor_scored = [], None, None
    for sc in scales:
        B = b_anchor if sc == 1.0 else b_sweep
        t = time.time()
        rng = np.random.default_rng(SEED + int(round(sc * 1000)))
        s = score(pred, gen_markov(B, N, rng, scale=sc))
        row = analyse(s, sc, band)
        rows.append(row)
        if sc == 1.0:
            anchor_feats, anchor_scored = s["feats"], s
        r = row["rungs"]
        print(f"  s={sc:<5.2f} B={B:<5d} R1 {r['R1_argmax']['rate']:.4f} "
              f"R2 {r['R2_deployed_trace']['rate']:.4f} "
              f"R3sl {r['R3_window_10_3']['sliding']:.4f} "
              f"R4na {r['R4_band_0.0_0.20']['not_allowed']:.4f}  "
              f"cmiss {row['buckets']['missed_confident']['rate']:.4f}  "
              f"-> {row['dominant']}  ({time.time()-t:.1f}s)", flush=True)

    # ---- GATE M2b/M3: the anchor cohort vs the published probe ----------- #
    anchor_row = next(r for r in rows if r["scale"] == 1.0)
    ar = anchor_row["rungs"]
    ab = anchor_row["buckets"]
    m2b = {
        "n": anchor_row["n"],
        "checks": [
            {"what": "R1 argmax vs probe attack_pred_rate",
             "measured": ar["R1_argmax"]["rate"], "ci95": ar["R1_argmax"]["ci95"],
             "published": PUBLISHED_PROBE["attack_pred_rate"],
             "pass": ci_contains(ar["R1_argmax"]["ci95"],
                                 PUBLISHED_PROBE["attack_pred_rate"])},
            {"what": "sub-threshold bucket vs probe subthreshold_attack_rate",
             "measured": ab["subthreshold_attack"]["rate"],
             "ci95": ab["subthreshold_attack"]["ci95"],
             "published": PUBLISHED_PROBE["subthreshold_attack_rate"],
             "pass": ci_contains(ab["subthreshold_attack"]["ci95"],
                                 PUBLISHED_PROBE["subthreshold_attack_rate"])},
            {"what": "R2 deployed trace vs probe block_rate",
             "measured": ar["R2_deployed_trace"]["rate"],
             "ci95": ar["R2_deployed_trace"]["ci95"],
             "published": PUBLISHED_PROBE["block_rate"],
             "pass": ci_contains(ar["R2_deployed_trace"]["ci95"],
                                 PUBLISHED_PROBE["block_rate"])},
        ],
    }
    m2b["pass"] = all(c["pass"] for c in m2b["checks"])
    print(f"\nGATE M2b/M3 path validation: {'PASS' if m2b['pass'] else 'FAIL'}")
    for c in m2b["checks"]:
        print(f"   {'ok ' if c['pass'] else 'FAIL'} {c['what']}: "
              f"{c['measured']} {c['ci95']} vs published {c['published']}")
    if not m2b["pass"]:
        print("STOP: plan §4 stuck protocol 2.")

    # ---- M5: aux-gate attribution for the confident misses ---------------- #
    m5 = {}
    if anchor_scored is not None:
        cm = (anchor_scored["ids"] == 0) & (anchor_scored["p1"] >= CONF)
        det = anchor_scored["ids"] != 0
        print(f"\nM5: aux gate on {int(cm.sum())} confident misses "
              f"(scale 1.0, B={anchor_row['n']})", flush=True)
        probe = aux_gate_probe(V6)
        if probe is None:
            m5 = {"available": False,
                  "why": "layer 'clock_phase_aux' not found in the graph"}
        else:
            a_all, z_all = probe(anchor_feats)
            a_ben, z_ben = probe(batch_power_features(benign_raw[:2048],
                                                      feature_version=fv))
            m5 = {
                "available": True,
                "what_a_is": "v6 aux gate. `a` in (0,1) is the post-sigmoid, "
                             "pre-StopGradient output of layer "
                             "'clock_phase_aux'; a >= 0.5 <=> routed to UNKNOWN. "
                             "The gate is sigmoid(50*(logit - tau)), so `a` "
                             "SATURATES to {0,1} and its percentiles are "
                             "uninformative. `z` is the PRE-ACTIVATION = "
                             "50*(logit - tau): sign = the routing decision, "
                             "magnitude = distance to threshold in gate units "
                             "(z/50 = the raw logit margin). Read z, not a.",
                "confident_miss": {
                    "n": int(cm.sum()),
                    "a_frac_above_0.5": (round(float((a_all[cm] >= 0.5).mean()), 5)
                                         if cm.any() else None),
                    "z_pctiles": pctiles(z_all[cm]) if cm.any() else None,
                    "z_max": round(float(z_all[cm].max()), 4) if cm.any() else None},
                "detected": {"n": int(det.sum()), "z_pctiles": pctiles(z_all[det]),
                             "a_frac_above_0.5": round(float((a_all[det] >= 0.5).mean()), 5)},
                "benign_control": {"n": int(len(z_ben)), "z_pctiles": pctiles(z_ben),
                                   "z_q998": round(float(np.percentile(z_ben, 99.8)), 4),
                                   "z_max": round(float(z_ben.max()), 4),
                                   "a_frac_above_0.5": round(float((a_ben >= 0.5).mean()), 5)},
                "interpretation_rule": "NEAR tau (confident-miss a close to the "
                                       "benign q0.998 and to 0.5) => an aux "
                                       "HEAD-CLASS limit, and §3.1's tail-weighted "
                                       "distillation has a concrete target. DEEP "
                                       "inside benign => the frozen v5 base does "
                                       "not represent the morphology, which is a "
                                       "v7 program. Stated as a HYPOTHESIS with "
                                       "its evidence; no root cause is declared "
                                       "without a constructive counterexample.",
            }
            print(f"   confident-miss z: {m5['confident_miss']['z_pctiles']}")
            print(f"   detected       z: {m5['detected']['z_pctiles']}")
            print(f"   benign z q99.8 {m5['benign_control']['z_q998']}  "
                  f"max {m5['benign_control']['z_max']}")

    # ---- crossings -------------------------------------------------------- #
    cross = {
        "s50_R1_argmax": interp_crossing(rows, lambda r: r["rungs"]["R1_argmax"]["rate"]),
        "s50_R2_deployed": interp_crossing(rows, lambda r: r["rungs"]["R2_deployed_trace"]["rate"]),
        "s50_R3_sliding": interp_crossing(rows, lambda r: r["rungs"]["R3_window_10_3"]["sliding"]),
        "s90_R2_deployed": interp_crossing(rows, lambda r: r["rungs"]["R2_deployed_trace"]["rate"], 0.90),
        "s90_R3_sliding": interp_crossing(rows, lambda r: r["rungs"]["R3_window_10_3"]["sliding"], 0.90),
    }

    report = {
        "study": "stochastic_markov_glitch deployed-path detection frontier "
                 "(FUTURE_WORK.md §3.2 item 2; plan MARKOV_CONFIDENT_MISS_PLAN.md)",
        "date": "2026-08-01",
        "read_only": True,
        "data_provenance": "SYNTHETIC",
        "model": V6,
        "honesty": {
            "traces": "SYNTHETIC — models.robustness.markov_family.gen_markov, "
                      "bit-identical to the published generator at scale=1.0. "
                      "The six real Nexys A7-50T captures contain no Markov "
                      "glitch; nothing here has touched silicon.",
            "clustering": "R3/R4 window rates assume i.i.d. traces. Real "
                          "campaign traffic is temporally CLUSTERED, and "
                          "TRIAGE_DASHBOARD_HANDOFF.md §6.3 measured the "
                          "sliding-vs-tumbling ordering to INVERT under "
                          "clustering. These are UPPER estimates for a "
                          "clustered attacker.",
            "fp_pairing": "Every detection rate is reported with the benign "
                          "control at the SAME rung. Never quote one alone.",
            "band": "ZT_TRIAGE_BAND is NOT set on this host and was NOT set by "
                    "this script. R4 passes the band to the deployed decide() "
                    "in-process only. Nothing is promoted.",
        },
        "config": {"scales": list(scales), "B_anchor": b_anchor,
                   "B_sweep": b_sweep, "B_benign": b_benign, "N": N,
                   "seed": SEED, "conf_threshold": CONF, "band": BAND,
                   "window": f"{WIN_SIZE}:{WIN_THRESH}", "smoke": a.smoke},
        "gate_m1_bit_identity": anchor,
        "gate_m2a_exact_reproduction": m2a,
        "gate_m2b_path_validation": m2b,
        "benign_control": benign,
        "benign_control_is_gen_normal": benign_equiv,
        "results": rows,
        "crossings": cross,
        "m5_aux_gate_attribution": m5,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    dest = REPO / a.out
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nwrote {dest}  ({report['elapsed_sec']}s)")

    print("\n=== DEPLOYED-PATH SUMMARY at the published cohort (SYNTHETIC) ===")
    print(f"  R1 argmax (what 0.8567 measured) : {ar['R1_argmax']['rate']:.4f}  "
          f"benign {benign['rungs']['R1_argmax']['rate']:.4f}")
    print(f"  R2 + confidence>=0.5 (DEPLOYED)  : {ar['R2_deployed_trace']['rate']:.4f}  "
          f"benign {benign['rungs']['R2_deployed_trace']['rate']:.4f}")
    print(f"  R3 + 10:3 consensus (DEPLOYED)   : "
          f"{ar['R3_window_10_3']['sliding']:.4f} sliding / "
          f"{ar['R3_window_10_3']['tumbling']:.4f} tumbling  "
          f"benign {benign['rungs']['R3_window_10_3']['sliding']:.5f}")
    print(f"  R4 + band (built, UNSET)         : "
          f"not-allowed {ar['R4_band_0.0_0.20']['not_allowed']:.4f}  "
          f"benign {benign['rungs']['R4_band_0.0_0.20']['not_allowed']:.4f}")
    print(f"  confident miss                   : "
          f"{ab['missed_confident']['rate']:.4f} {ab['missed_confident']['ci95']} "
          f"(published 0.0733 at n=300)")
    print(f"  crossings: {cross}")
    return 0 if (m2b["pass"] and m2a["pass"] and anchor["pass"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
