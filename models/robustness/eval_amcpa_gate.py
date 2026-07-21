"""AM-1..AM-6 acceptance gate for the AM-CPA low-depth blind spot.

Drives the eval-only ``amcpa_family.gen_amcpa`` generator through the deployed
single-trace tiled path (``evaluate_ood.Predictor``) at every depth in
``EVAL_DEPTHS`` plus a benign control, scores the numbered gates from
AMCPA_HARDENING_PLAN.md §7, and writes
``models/robustness/reports/amcpa_gate_<tag>.json``.

Baseline for every comparison is the frozen-v5 red-team measurement
(``redteam_amcpa_v5.json``, B=128 N=2000 seed 20260720). All data is SYNTHETIC.

Usage (INLINE — cold TF import + backgrounding has hung in this repo before):

    python -c "from models.robustness.eval_amcpa_gate import run_gate; \
               run_gate('models/trained/zerotrust_ai_v5.h5', tag='v5_baseline')"
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from models.robustness.amcpa_family import (
    EVAL_DEPTHS, HELDOUT_DEPTHS, PROBE_B, PROBE_SEED, TRACE_LEN, gen_amcpa,
)
from models.robustness.evaluate_ood import Predictor, class_names_for

REPORT_DIR = Path("models/robustness/reports")
BASELINE_REPORT = REPORT_DIR / "redteam_amcpa_v5.json"

# Frozen-v5 red-team flag_rates, keyed by depth (0.0 == benign control).
V5_BASELINE = {0.0: 0.0, 1.20: 0.9141, 0.80: 0.8047, 0.50: 0.5312,
               0.30: 0.1094, 0.18: 0.0078, 0.10: 0.0, 0.05: 0.0}

# The red-team probe used B=128, where a flag_rate near 0.8 carries a binomial
# std of ~0.035 — large enough that re-running the UNMODIFIED v5 trips AM-6
# (measured 0.7812 vs. the recorded 0.8047) on sampling noise alone. Acceptance
# runs therefore use a larger cohort, and AM-6 compares against a v5 reference
# measured at the SAME B (``--baseline``), not against the B=128 red-team
# numbers. B=128 parity with the red-team report is still available by passing
# B=PROBE_B explicitly.
B_GATE = 1024
V5_REFERENCE = REPORT_DIR / "amcpa_gate_v5_reference.json"


def load_baseline(path=None) -> tuple[dict, str]:
    """AM-6 comparison rates: a same-B v5 gate report if available, else the
    B=128 red-team numbers."""
    p = Path(path) if path else V5_REFERENCE
    if p.exists():
        rows = json.loads(p.read_text(encoding="utf-8"))["results"]
        return {r["depth"]: r["flag_rate"] for r in rows}, str(p)
    return dict(V5_BASELINE), f"{BASELINE_REPORT} (red-team B=128 fallback)"


def sweep(model_path: str, depths=EVAL_DEPTHS, B: int = PROBE_B,
          n: int = TRACE_LEN, seed: int = PROBE_SEED) -> list:
    """Deployed-path flag_rate at each depth, plus the depth=0 benign control.

    Each cohort gets its OWN ``default_rng(seed)`` so a cohort's numbers do not
    depend on which other depths were swept alongside it.
    """
    from models.training_data.generate_dataset import batch_power_features

    pred = Predictor(model_path)
    fv = pred.feature_version
    rows = []
    for depth in (0.0,) + tuple(depths):
        rng = np.random.default_rng(seed)
        raw = gen_amcpa(B, n, rng, depth)
        dist = pred.distribution(batch_power_features(raw, fv))
        ids = dist["class_ids"]
        names = class_names_for(dist["probs"].shape[1])
        counts = {names[c]: int((ids == c).sum()) for c in sorted(set(ids.tolist()))}
        rows.append({
            "depth": depth,
            "tag": "BENIGN(depth=0)" if depth == 0.0 else f"AM-CPA depth={depth:.2f}",
            "held_out_depth": depth in HELDOUT_DEPTHS,
            "flag_rate": round(float((ids != 0).mean()), 4),
            "dominant": max(counts, key=counts.get),
            "breakdown": counts,
            "v5_baseline_flag_rate": V5_BASELINE.get(depth),
        })
    return rows


def score(rows: list, base: dict | None = None) -> dict:
    """AM-1..AM-6 verdicts (plan §7). AM-3 is a stretch goal, not a blocker."""
    fr = {r["depth"]: r["flag_rate"] for r in rows}
    base = base or V5_BASELINE

    def g(name, value, target, op, note):
        ok = value >= target if op == ">=" else value <= target
        return {"gate": name, "value": value, "target": f"{op} {target}",
                "pass": bool(ok), "note": note}

    gates = [
        g("AM-1", fr[0.18], 0.90, ">=", "depth 0.18 (v5 baseline 0.0078)"),
        g("AM-2", fr[0.10], 0.50, ">=", "depth 0.10 (v5 baseline 0.0)"),
        g("AM-3", fr[0.05], 0.20, ">=", "STRETCH, not a promotion blocker"),
        g("AM-4a", fr[0.22], 0.70, ">=", "held-out depth 0.22"),
        g("AM-4b", fr[0.14], 0.40, ">=", "held-out depth 0.14"),
        g("AM-5", fr[0.0], 0.02, "<=", "BENIGN control floor — tightest gate"),
    ]
    for d in (0.50, 0.80, 1.20):
        gates.append(g(f"AM-6@{d:.2f}", fr[d], base[d], ">=",
                       "no regression at already-caught depths"))
    blockers = [x for x in gates if x["gate"] != "AM-3"]
    return {"gates": gates,
            "all_blockers_pass": all(x["pass"] for x in blockers),
            "am3_stretch_pass": next(x["pass"] for x in gates
                                     if x["gate"] == "AM-3")}


def run_gate(model_path: str, tag: str, B: int = B_GATE,
             seed: int = PROBE_SEED, baseline=None) -> dict:
    rows = sweep(model_path, B=B, seed=seed)
    base, base_src = load_baseline(baseline)
    verdict = score(rows, base)
    report = {
        "gate": "AM-CPA low-depth detection floor (AMCPA_HARDENING_PLAN.md §7)",
        "model": model_path,
        "tag": tag,
        "B": B, "N": TRACE_LEN, "seed": seed,
        "data_provenance": "synthetic",
        "baseline_reference": str(BASELINE_REPORT),
        "am6_comparison_source": base_src,
        "honesty": {
            "traces": "SYNTHETIC — generated by models/robustness/amcpa_family."
                      "gen_amcpa; never captured on real silicon.",
            "leakage": "eval generator parameterisation is disjoint from the "
                       "training family models.training_v2.data.fam_amcpa "
                       "(see AMCPA_HARDENING_PLAN.md §0.4); depths "
                       f"{HELDOUT_DEPTHS} are held out of training entirely.",
        },
        "results": rows,
        **verdict,
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"amcpa_gate_{tag}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\nAM-CPA gate — {tag}  ({model_path}, B={B})")
    print(f"AM-6 reference: {base_src}")
    print(f"{'depth':>8}{'flag_rate':>12}{'v5 base':>10}{'dominant':>12}   held-out")
    for r in rows:
        b = base.get(r["depth"])
        print(f"{r['depth']:>8.2f}{r['flag_rate']:>12.4f}"
              f"{('-' if b is None else f'{b:.4f}'):>10}{r['dominant']:>12}"
              f"   {'YES' if r['held_out_depth'] else ''}")
    print()
    for x in verdict["gates"]:
        print(f"  {x['gate']:<10}{x['value']:>8.4f}  {x['target']:<8}"
              f"{'PASS' if x['pass'] else 'FAIL':>6}   {x['note']}")
    print(f"\nblockers: {'PASS' if verdict['all_blockers_pass'] else 'FAIL'}"
          f"   AM-3 stretch: {'PASS' if verdict['am3_stretch_pass'] else 'fail'}")
    print(f"wrote {out}")
    return report
