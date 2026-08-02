"""UNKNOWN-head routing — where the v6 aux gate is actually operative.

FUTURE_WORK §3.2 item 3. Plan: ``UNKNOWN_ROUTING_PLAN.md`` (tasks U1-U6).

**READ-ONLY.** Trains nothing, writes no model artifact, modifies no eval
generator, no metric and no bar. Never sets an environment variable outside this
process and never calls ``setx``. No threshold is written; tau is measured
*against*, never changed.

The project publishes ``Out-of-Distribution UNKNOWN Routing Efficiency 46.67%``
(``RED_TEAM_EVALUATION_V6.md`` §3 line [5], ``FUTURE_WORK.md`` §3.2 item 3).
Read from source that is ``unseen_attacks.gen_voltage_glitch_novel`` scored by
``evaluate_ood_v6``, at **n=300**, as a plain **argmax** rate. It carries the two
defects that overturned both previous §3.2 numbers: under-powered (ledger P3
wants B >= 4096 + Clopper-Pearson) and measured at a rung the deployed system
does not decide at (``inference_engine.py:191`` is argmax **and** conf >= 0.5,
then ``ZT_WINDOW_ALERT=10:3`` consensus).

**Routing rate is not a detection rate.** Open-set recall on that vector is
already 0.9933 and campaign detection is 100%. Routing decides (a) whether the
operator is told "UNKNOWN, review this" or the wrong known class name, and
(b) whether the open-set claim is working as designed or detection is happening
incidentally by absorption into a semantically adjacent class. Nothing in this
file may be reported as a detection gain.

THE GATE ALGEBRA, which makes the tau frontier exact rather than a sweep.
``trainer.graft_aux`` folds the gate in as::

    a     = sigmoid(z),  z = k*(z_aux - tau),  k = 50
    p_out = (1 - a) * p_main + a * e_UNKNOWN

so with ``M = max_{c != UNK} p_main[c]``, ``p8 = p_main[UNK]`` and ``D = M - p8``::

    argmax(p_out) == UNKNOWN  <=>  a > D/(1+D)  <=>  z > ln(D)      (D > 0)
                              <=>  always                            (D <= 0)

Define the **routing margin** ``r = z - ln(D)``. Routing is exactly ``r > 0``, and
shifting the calibrated threshold by ``dtau`` shifts ``z`` by ``-k*dtau``, so the
routing rate at any candidate tau is exactly ``mean(r > k*dtau)`` — computable
for every cohort from one forward pass, with no retraining and nothing written.
``U5_gate`` below checks this predicted routing against the actual argmax of the
deployed path and refuses to report the frontier unless they agree exactly.

ALL COHORTS ARE **SYNTHETIC**. The six real Nexys A7-50T captures contain none
of these vectors. Same-generator numbers are optimistic relative to silicon.

Run (stderr to a FILE -- never 2>$null, it swallows tracebacks):

    python models/robustness/unknown_routing_frontier.py --smoke
    python models/robustness/unknown_routing_frontier.py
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
from models.robustness import unseen_attacks  # noqa: E402
from models.robustness.evaluate_ood_v6 import EXTENDED_NOVEL_GENERATORS  # noqa: E402
from models.robustness.eval_v6_novel_attacks import NEW_NOVEL_GENERATORS  # noqa: E402
from models.robustness.glitch_family import (  # noqa: E402
    PUBLISHED_B, PUBLISHED_N, PUBLISHED_SEED, PUBLISHED_UNKNOWN_RATE,
    gen_glitch, verify_anchor,
)
# Reuse the DEPLOYED window semantics rather than reimplementing them.
from models.robustness.markov_confident_miss import aux_gate_probe, pctiles  # noqa: E402
from models.robustness.triage_band_verify import sliding_rate, tumbling_rate  # noqa: E402

V6 = "models/trained/zerotrust_ai_v6.h5"
V5 = "models/trained/zerotrust_ai_v5.h5"   # the FROZEN base inside v6 (U4b)

N = 2000
SEED = 20260802
CONF = 0.5                       # inference_engine.py:191, the deployed rule
K_SHARP = 50.0                   # graft_aux sharpness; z = k*(z_aux - tau)
WIN_SIZE, WIN_THRESH = 10, 3     # deployed ZT_WINDOW_ALERT=10:3

B_MAIN = 4096                    # ledger P3: tail rates need real cohorts
B_SWEEP = 2048
B_BENIGN = 8192

#: Severity grid for the glitch family (U6), descending, anchored at published 1.0.
SCALE_GRID = (2.00, 1.50, 1.00, 0.70, 0.50, 0.35, 0.20, 0.10)

#: Candidate tau shifts for U5. NEGATIVE dtau LOWERS the threshold => more
#: routing and more benign fires. Nothing here is applied; the deployed point is
#: dtau = 0.0 and it stays that way. The grid runs far enough DOWN that the
#: benign FP budget is exhausted inside it — a frontier that stops before its own
#: constraint binds cannot answer whether the lever is viable.
DTAU_GRID = tuple(round(float(x), 4) for x in np.arange(-3.00, 0.5001, 0.02))

#: The deployed gate's real benign FP budget, per V6_AUX_GATE_LEDGER §7 — NOT the
#: 0.02 that TAU_Q=0.980 reads as. Used only to mark the frontier, never as a bar
#: to be moved.
BENIGN_FP_BUDGET = 0.036

#: GATE U1 — published per-vector rates this harness must reproduce BEFORE any
#: new number is believed. Copied from their source reports; never edited to
#: match a result.
#:   robustness_v6_ood.json           seed 20260702, n=300 (6 vectors)
#:   robustness_v6_novel_battery.json seed 20260726, n=300 (4 vectors)
PUBLISHED = {
    "clock_freqscaling":          {"recall": 1.0000, "unknown": 0.0000},
    "thermal_trojan_ramp":        {"recall": 0.9500, "unknown": 0.0000},
    "template_repetition":        {"recall": 1.0000, "unknown": 0.0000},
    "voltage_glitch_novel":       {"recall": 0.9933, "unknown": 0.4667},
    "phase_modulated_chirp":      {"recall": 1.0000, "unknown": 0.0000},
    "amplitude_modulated_glitch": {"recall": 0.9933, "unknown": 0.0000},
    "multi_tone_intermod":        {"recall": 1.0000, "unknown": 0.0000},
    "stochastic_markov_glitch":   {"recall": 0.8567, "unknown": 0.0100},
    "fhss_power_burst":           {"recall": 0.9967, "unknown": 0.0067},
    "subharmonic_resonance_sag":  {"recall": 1.0000, "unknown": 0.0000},
}

#: The blocking sub-gate: the one number this whole item exists to audit.
U1_BLOCKING = "voltage_glitch_novel"


def _ood_v6_battery():
    """The six vectors of ``evaluate_ood_v6``, with their published seeds.

    Seed convention copied from ``_evaluate_novel_attack_battery``:
    ``default_rng(EVAL_SEED + 100 + i)`` over the MERGED dict, in that order.
    """
    gens = {**unseen_attacks.NOVEL_GENERATORS, **EXTENDED_NOVEL_GENERATORS}
    return {name: (gen, 20260702 + 100 + i)
            for i, (name, gen) in enumerate(gens.items())}


def _new_battery():
    """The four vectors of ``eval_v6_novel_attacks``: ``EVAL_SEED + 500 + i``."""
    return {name: (gen, 20260726 + 500 + i)
            for i, (name, gen) in enumerate(NEW_NOVEL_GENERATORS.items())}


def all_vectors() -> dict:
    v = _ood_v6_battery()
    v.update(_new_battery())
    return v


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
    """Deployed single-trace tiled path -> ids, top-1 confidence, probs."""
    feats = batch_power_features(raw, feature_version=pred.feature_version)
    dist = pred.distribution(feats)
    probs = np.asarray(dist["probs"], dtype=np.float64)
    return {"feats": feats,
            "ids": np.asarray(dist["class_ids"]),
            "p1": np.asarray(dist["confidences"], dtype=np.float64),
            "probs": probs,
            "names": class_names_for(probs.shape[1])}


def routing_margin(p_main: np.ndarray, z: np.ndarray) -> dict:
    """The exact routing margin `r`, from the TRUE pre-gate distribution.

    ``p_main`` is the frozen v5 base's own output on the same features — read
    from `zerotrust_ai_v5.h5` directly, NOT algebraically recovered from
    ``p_out``. The recovery ``p_main = p_out/(1-a)`` is correct on paper and
    numerically worthless in practice: the gate is ``sigmoid(50*(z_aux-tau))``,
    so on any routed trace ``a`` saturates to 1.0 in float64, ``1-a`` underflows
    to 0, and every recovered probability is garbage. Measured against v5 it
    claimed 39% of `voltage_glitch_novel` was "already UNKNOWN in the base" when
    v5's true rate on that cohort is **0.00000** — the artifact pointed the
    attribution exactly backwards. Read the base, do not reconstruct it.

    Routing is exactly ``r = z - ln(D) > 0`` with
    ``D = max_{c != UNK} p_main[c] - p_main[UNK]``. ``D <= 0`` means the base
    itself argmaxes UNKNOWN, so the trace routes at any tau (``r = +inf``).
    """
    n_cls = p_main.shape[1]
    unk = n_cls - 1
    M = np.max(np.delete(p_main, unk, axis=1), axis=1)
    D = M - p_main[:, unk]
    base_already_unknown = D <= 0
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(base_already_unknown, np.inf,
                     z - np.log(np.clip(D, 1e-300, None)))
    return {"r": r, "D": D, "base_already_unknown": base_already_unknown,
            "p_main_max_known": M}


def analyse(s: dict, aux: tuple | None, p_main: np.ndarray | None = None) -> dict:
    """Per-vector routing at the four rungs, each with its own semantics."""
    ids, p1 = s["ids"], s["p1"]
    n = len(ids)
    n_cls = s["probs"].shape[1]
    unk_id = n_cls - 1 if n_cls >= 9 else None

    conf = p1 >= CONF
    detected_argmax = ids != 0
    detected_deployed = detected_argmax & conf
    routed = (ids == unk_id) if unk_id is not None else np.zeros(n, bool)
    routed_deployed = routed & conf

    out = {
        "n": n,
        "recall": {
            "R1_argmax": rate(int(detected_argmax.sum()), n),
            "R2_deployed_trace": rate(int(detected_deployed.sum()), n),
            "R3_window_10_3": {
                "sliding": round(sliding_rate(detected_deployed), 5),
                "tumbling": round(tumbling_rate(detected_deployed), 5)},
        },
        "routing": {
            "R1_argmax": rate(int(routed.sum()), n),
            "R2_deployed_trace": rate(int(routed_deployed.sum()), n),
            "R3_window_10_3": {
                "sliding": round(sliding_rate(routed_deployed), 5),
                "tumbling": round(tumbling_rate(routed_deployed), 5)},
            # The conditional the telemetry guardrail actually cares about:
            # of the traces we DID detect, how many are named UNKNOWN?
            "among_detected": (rate(int(routed.sum()), int(detected_argmax.sum()))
                               if detected_argmax.any() else None),
        },
        "mean_confidence": round(float(p1.mean()), 5),
        "mean_confidence_routed": (round(float(p1[routed].mean()), 5)
                                   if routed.any() else None),
        "breakdown": {s["names"][c]: int((ids == c).sum())
                      for c in sorted(set(ids.tolist()))},
        "dominant": s["names"][int(np.bincount(ids, minlength=n_cls).argmax())],
    }

    if aux is not None:
        a, z = aux
        out["aux"] = {"z_pctiles": pctiles(z),
                      "z_median": round(float(np.median(z)), 4)}
        if p_main is not None:
            rm = routing_margin(p_main, z)
            finite = np.isfinite(rm["r"])
            out["aux"].update({
                "r_pctiles": pctiles(rm["r"][finite]) if finite.any() else None,
                "frac_base_already_unknown": round(float(rm["base_already_unknown"].mean()), 5),
                "predicted_routing": round(float((rm["r"] > 0).mean()), 5),
            })
            out["_r"] = rm["r"]      # popped before serialisation
    return out


def u5_gate(rows: dict) -> dict:
    """The closed form must reproduce the DEPLOYED argmax exactly, per cohort.

    If it does not, the tau frontier is not reported (plan §4.2): a frontier
    computed off algebra that cannot reproduce the observed routing is not
    evidence about anything.
    """
    checks = []
    for name, row in rows.items():
        if "aux" not in row:
            continue
        checks.append({
            "cohort": name,
            "observed_argmax_routing": row["routing"]["R1_argmax"]["rate"],
            "predicted_from_margin": row["aux"]["predicted_routing"],
            "pass": bool(abs(row["routing"]["R1_argmax"]["rate"]
                             - row["aux"]["predicted_routing"]) < 1e-9),
        })
    return {"gate": "U5 closed-form routing == deployed argmax",
            "checks": checks, "pass": all(c["pass"] for c in checks) and bool(checks)}


def tau_frontier(rows: dict, benign_r: np.ndarray, dtaus=DTAU_GRID) -> dict:
    """Routing rate vs benign UNKNOWN-fire rate as the calibrated tau moves.

    NOTHING IS APPLIED. This is an exact read of the existing weights: routing
    at threshold ``tau + dtau`` is ``mean(r > k*dtau)``. The deployed operating
    point is ``dtau = 0``.
    """
    grid = []
    for d in dtaus:
        thr = K_SHARP * d
        pt = {"dtau": round(float(d), 4),
              "benign_unknown_fire": round(float((benign_r > thr).mean()), 6)}
        for name, row in rows.items():
            if "_r" in row:
                pt[name] = round(float((row["_r"] > thr).mean()), 5)
        grid.append(pt)
    deployed = next(p for p in grid if p["dtau"] == 0.0)
    # Largest budget-respecting relaxation, i.e. the most routing obtainable
    # WITHOUT retraining and without exceeding the documented benign FP budget.
    admissible = [p for p in grid if p["benign_unknown_fire"] <= BENIGN_FP_BUDGET]
    best = min(admissible, key=lambda p: p["dtau"]) if admissible else None

    # The decisive per-vector number: what does routing a vector at 50% / 90%
    # COST in benign UNKNOWN fires? "unreachable" means it does not get there
    # anywhere on the grid — reported honestly rather than extrapolated.
    cost = {}
    for name in rows:
        if "_r" not in rows[name]:
            continue
        entry = {}
        for level in (0.50, 0.90):
            hit = [p for p in grid if p.get(name, 0.0) >= level]
            if hit:
                p = max(hit, key=lambda q: q["dtau"])   # cheapest such shift
                entry[f"route_{int(level*100)}"] = {
                    "dtau": p["dtau"],
                    "benign_unknown_fire": p["benign_unknown_fire"],
                    "within_budget": bool(p["benign_unknown_fire"] <= BENIGN_FP_BUDGET)}
            else:
                entry[f"route_{int(level*100)}"] = "unreachable on the grid"
        cost[name] = entry

    return {"benign_fp_budget": BENIGN_FP_BUDGET,
            "budget_note": "V6_AUX_GATE_LEDGER §7: the deployed gate's REAL "
                           "benign FP budget is 0.036, not the 0.02 TAU_Q=0.980 "
                           "reads as. It is a documented budget, not a bar that "
                           "may be moved to make this lever look viable (I5).",
            "deployed_point": deployed,
            "best_within_budget": best,
            "cost_to_route": cost,
            "grid": grid}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true",
                    help="tiny run to time the path: small cohorts, 3 scales")
    ap.add_argument("--out", default="models/robustness/reports/"
                                     "unknown_routing_frontier.json")
    a = ap.parse_args()

    assert not os.environ.get("ZT_TRIAGE_BAND"), \
        "ZT_TRIAGE_BAND is set; this study must run with it unset (nothing is promoted here)"

    t0 = time.time()
    b_main = 256 if a.smoke else B_MAIN
    b_sweep = 256 if a.smoke else B_SWEEP
    b_benign = 512 if a.smoke else B_BENIGN
    scales = (1.5, 1.0, 0.35) if a.smoke else SCALE_GRID

    # ---- GATE U0 --------------------------------------------------------- #
    anchor = verify_anchor()
    print(f"GATE U0 bit-identity: {'PASS' if anchor['pass'] else 'FAIL'} "
          f"(max|diff| {anchor['max_abs_diff']})", flush=True)
    if not anchor["pass"]:
        print("STOP: the severity axis is not an extension of the published cohort.")
        return 1

    pred = Predictor(V6)
    fv = pred.feature_version
    print(f"predictor {V6} feature_version={fv}", flush=True)
    probe = aux_gate_probe(V6)
    if probe is None:
        print("STOP: no 'clock_phase_aux' layer; this model has no aux gate.")
        return 1
    # The frozen v5 base is the TRUE pre-gate distribution (see routing_margin).
    pred5 = Predictor(V5)
    print(f"base predictor {V5} feature_version={pred5.feature_version}", flush=True)

    def p_main_of(feats):
        return np.asarray(pred5.distribution(feats)["probs"], dtype=np.float64)

    vectors = all_vectors()

    # ---- GATE U1: reproduce the published cohorts EXACTLY ----------------- #
    print(f"\nGATE U1 exact reproduction (n={PUBLISHED_B}, published seeds):", flush=True)
    u1 = {"n": PUBLISHED_B, "per_vector": {}, "blocking_vector": U1_BLOCKING}
    for name, (gen, seed) in vectors.items():
        s = score(pred, gen(PUBLISHED_B, PUBLISHED_N, np.random.default_rng(seed)))
        rec = round(float((s["ids"] != 0).mean()), 4)
        unk = round(float((s["ids"] == 8).mean()), 4)
        exp = PUBLISHED[name]
        ok = bool(rec == exp["recall"] and unk == exp["unknown"])
        u1["per_vector"][name] = {"seed": seed, "recall": rec, "unknown": unk,
                                  "expected": exp, "pass": ok}
        print(f"   {'ok  ' if ok else 'FAIL'} {name:<28} recall {rec:.4f} "
              f"(want {exp['recall']:.4f})  unknown {unk:.4f} "
              f"(want {exp['unknown']:.4f})", flush=True)
    u1["pass_all"] = all(v["pass"] for v in u1["per_vector"].values())
    u1["pass"] = u1["per_vector"][U1_BLOCKING]["pass"]
    print(f"GATE U1: blocking vector {U1_BLOCKING} "
          f"{'PASS' if u1['pass'] else 'FAIL'}; all ten "
          f"{'PASS' if u1['pass_all'] else 'partial'}")
    if not u1["pass"]:
        print("STOP: the harness cannot reproduce the number under audit; no new "
              "number is reported off it (plan §4.1).")
        (REPO / a.out).write_text(json.dumps(
            {"gate_u0": anchor, "gate_u1": u1}, indent=2), encoding="utf-8")
        return 1

    # ---- benign control --------------------------------------------------- #
    print(f"\nbenign control B={b_benign}", flush=True)
    benign_raw = gen_normal(b_benign, N, np.random.default_rng(SEED + 7))
    s_ben = score(pred, benign_raw)
    p5_ben = p_main_of(s_ben["feats"])
    ben = analyse(s_ben, probe(s_ben["feats"]), p5_ben)
    benign_r = ben.pop("_r")
    print(f"   benign UNKNOWN fire  argmax {ben['routing']['R1_argmax']['rate']:.5f} "
          f"deployed {ben['routing']['R2_deployed_trace']['rate']:.5f} "
          f"window {ben['routing']['R3_window_10_3']['sliding']:.5f}", flush=True)

    # ---- U2/U3/U4: all ten vectors at B_MAIN ------------------------------ #
    print(f"\nU2/U3/U4: ten novel vectors at B={b_main}", flush=True)
    rows = {}
    cohorts = {}
    for vi, (name, (gen, _pub_seed)) in enumerate(vectors.items()):
        t = time.time()
        # Enumeration index, NOT hash(name): str hashing is salted per process
        # (PYTHONHASHSEED), so a name-derived seed would not reproduce on a
        # re-run. Invariant: every cohort in this repo is reproducible.
        rng = np.random.default_rng(SEED + 1000 * vi)
        s = score(pred, gen(b_main, N, rng))
        p5 = p_main_of(s["feats"])
        row = analyse(s, probe(s["feats"]), p5)
        rows[name] = row
        cohorts[name] = (s["feats"], p5)
        pub = PUBLISHED[name]["unknown"]
        inside = ci_contains(row["routing"]["R1_argmax"]["ci95"], pub)
        row["published_unknown_n300"] = pub
        row["published_inside_ci"] = inside
        print(f"   {name:<28} route {row['routing']['R1_argmax']['rate']:.4f} "
              f"{row['routing']['R1_argmax']['ci95']} vs pub {pub:.4f} "
              f"{'in' if inside else 'OUT'}  | recall "
              f"{row['recall']['R1_argmax']['rate']:.4f} -> "
              f"{row['dominant']}  ({time.time()-t:.1f}s)", flush=True)

    # ---- U4b: WHO is doing the routing — the aux gate, or the frozen base? - #
    # v6 = frozen v5 base + aux gate, and v5 is ITSELF 9-class with its own
    # open-set UNKNOWN head, so not every UNKNOWN in v6 is the aux gate's doing.
    # Attribution is therefore MEASURED, by scoring the identical features
    # through v5, rather than argued from the gate algebra.
    print(f"\nU4b attribution: the same cohorts through frozen v5 ({V5})",
          flush=True)
    attrib = {}
    for name, (_feats, p5) in cohorts.items():
        v5_route = float((p5.argmax(1) == p5.shape[1] - 1).mean())
        v6_route = rows[name]["routing"]["R1_argmax"]["rate"]
        attrib[name] = {
            "v5_base_routing": round(v5_route, 5),
            "v6_routing": v6_route,
            "aux_gate_contribution": round(v6_route - v5_route, 5),
        }
        print(f"   {name:<28} v5 base {v5_route:.5f}  v6 {v6_route:.5f}  "
              f"aux adds {v6_route - v5_route:+.5f}", flush=True)
    attrib["_benign_control"] = {
        "v5_base_routing": round(float((p5_ben.argmax(1) == p5_ben.shape[1] - 1).mean()), 5),
        "v6_routing": ben["routing"]["R1_argmax"]["rate"]}
    attrib["_note"] = ("aux_gate_contribution = v6 routing - v5 routing on the "
                       "IDENTICAL features. A vector whose contribution is 0.0 "
                       "is one the aux gate never fires on: its UNKNOWNs, if "
                       "any, are the frozen v5 base's own open-set head.")

    # ---- GATE U5a: the closed form must match the deployed argmax --------- #
    g5 = u5_gate(rows)
    print(f"\nGATE U5 closed form vs deployed argmax: "
          f"{'PASS' if g5['pass'] else 'FAIL'}")
    for c in g5["checks"]:
        if not c["pass"]:
            print(f"   FAIL {c['cohort']}: observed "
                  f"{c['observed_argmax_routing']} predicted "
                  f"{c['predicted_from_margin']}")

    # ---- U5b: the tau frontier -------------------------------------------- #
    frontier = None
    if g5["pass"]:
        frontier = tau_frontier(rows, benign_r)
        d = frontier["deployed_point"]
        b = frontier["best_within_budget"]
        print(f"\nU5 tau frontier (NOTHING APPLIED, dtau=0 is deployed):")
        print(f"   deployed  benign_fire {d['benign_unknown_fire']:.5f}  "
              f"glitch {d.get('voltage_glitch_novel')}  "
              f"markov {d.get('stochastic_markov_glitch')}")
        if b:
            print(f"   best within budget {BENIGN_FP_BUDGET}: dtau {b['dtau']}  "
                  f"benign_fire {b['benign_unknown_fire']:.5f}  "
                  f"glitch {b.get('voltage_glitch_novel')}  "
                  f"markov {b.get('stochastic_markov_glitch')}")
    else:
        print("   tau frontier NOT reported — plan §4.2 (a frontier off algebra "
              "that cannot reproduce observed routing is not evidence).")

    # ---- U6: severity sweep on the glitch family --------------------------- #
    print(f"\nU6: voltage_glitch_novel severity sweep (B={b_sweep})", flush=True)
    sweep = []
    for sc in scales:
        B = b_main if sc == 1.0 else b_sweep
        rng = np.random.default_rng(SEED + int(round(sc * 1000)))
        s = score(pred, gen_glitch(B, N, rng, scale=sc))
        p5s = p_main_of(s["feats"])
        row = analyse(s, probe(s["feats"]), p5s)
        row.pop("_r", None)
        row["scale"] = sc
        row["v5_base_routing"] = round(
            float((p5s.argmax(1) == p5s.shape[1] - 1).mean()), 5)
        row["aux_gate_contribution"] = round(
            row["routing"]["R1_argmax"]["rate"] - row["v5_base_routing"], 5)
        sweep.append(row)
        print(f"   s={sc:<5.2f} B={B:<5d} route "
              f"{row['routing']['R1_argmax']['rate']:.4f}  recall "
              f"{row['recall']['R1_argmax']['rate']:.4f}  -> {row['dominant']}",
              flush=True)

    for row in rows.values():
        row.pop("_r", None)

    report = {
        "study": "UNKNOWN-head routing rate — where the v6 aux gate is operative "
                 "(FUTURE_WORK.md §3.2 item 3; plan UNKNOWN_ROUTING_PLAN.md)",
        "date": "2026-08-02",
        "read_only": True,
        "data_provenance": "SYNTHETIC",
        "model": V6,
        "honesty": {
            "traces": "SYNTHETIC — the published eval generators, called "
                      "unmodified, plus glitch_family.gen_glitch which is "
                      "bit-identical to the published generator at scale=1.0. "
                      "The six real Nexys A7-50T captures contain none of these "
                      "vectors; nothing here has touched silicon.",
            "routing_is_not_detection": "Routing rate is NOT a detection rate. "
                      "Open-set recall on voltage_glitch_novel is 0.9933 and "
                      "campaign detection 100% REGARDLESS of routing. Routing "
                      "decides what the operator is TOLD (Guardrail 3 telemetry) "
                      "and whether open-set detection is by design or by "
                      "absorption into an adjacent known class. No number here "
                      "may be reported as a detection gain.",
            "clustering": "Window rates assume i.i.d. traces. Real campaign "
                      "traffic is temporally CLUSTERED and "
                      "TRIAGE_DASHBOARD_HANDOFF.md §6.3 measured the "
                      "sliding-vs-tumbling ordering to INVERT under clustering.",
            "fp_pairing": "Every routing rate is reported with the benign "
                      "UNKNOWN-fire control at the SAME rung. Never quote one alone.",
            "tau": "NO THRESHOLD WAS WRITTEN. The frontier is an exact read of "
                   "the existing weights via the routing margin r = z - ln(D). "
                   "dtau=0 is the deployed point and remains so. A candidate tau "
                   "would need the full gate battery (v5 gates, PJDL, AM-CPA, "
                   "acc8) before it could even be called a candidate — out of "
                   "scope here, and it is the user's call.",
        },
        "config": {"B_main": b_main, "B_sweep": b_sweep, "B_benign": b_benign,
                   "N": N, "seed": SEED, "conf_threshold": CONF,
                   "window": f"{WIN_SIZE}:{WIN_THRESH}", "k_sharpness": K_SHARP,
                   "scales": list(scales), "smoke": a.smoke},
        "gate_u0_bit_identity": anchor,
        "gate_u1_exact_reproduction": u1,
        "gate_u5_closed_form": g5,
        "u4b_attribution_vs_frozen_v5": attrib,
        "benign_control": ben,
        "per_vector": rows,
        "tau_frontier": frontier,
        "severity_sweep_voltage_glitch": sweep,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    dest = REPO / a.out
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nwrote {dest}  ({report['elapsed_sec']}s)")
    return 0 if (anchor["pass"] and u1["pass"] and g5["pass"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
