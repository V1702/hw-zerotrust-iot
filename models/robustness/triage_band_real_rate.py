"""FUTURE_WORK §4.8 L2 — the FIRST REAL quarantine rate.

Every triage-band rate in this repository is SYNTHETIC: 0.0000 plain benign,
0.0433 family mixture, 0.0776 worst-case VRIPPLE per trace, 0.0067 at the
deployed 10:3 consensus (`vlsi/reports/triage_band_verify.json`). All of them
come from the same generators the model was trained against, which the project's
own honesty convention calls optimistic.

This script asks the band the only question that matters before it is armed on
hardware: **what fraction of REAL silicon traffic lands in the queue?**

  REAL      — the benign substrate: on-chip power_proxy_sensor RO edge counts
              from the Nexys A7-50T ILA captures. ONE board, no hardware serial
              recorded anywhere.
  SYNTHETIC — the DPA cohort is training leakage superimposed on that real
              substrate (`real_trace_ood.superimpose_dpa`), reported for
              contrast: an attack should BLOCK, not quarantine.

READ-ONLY. No training, no weights written, no threshold changed, no eval
generator modified. ``ZT_TRIAGE_BAND`` is NOT set on this host and is not set by
this script — the band is passed to the deployed ``decide()`` IN-PROCESS only,
exactly as `markov_confident_miss.py` R4 did. Nothing is promoted.

TWO REGIMES, and only one of them is deployable
-----------------------------------------------
``raw``            — the real device's own scale/offset, untouched. This is the
                     worst case and the honest one.
``domain_matched`` — per-window z-score rescaled to the synthetic benign
                     moments. An EVALUATION ORACLE: it normalises amplitude
                     evidence away and must never be claimed as deployable.

The deployable answer to the raw-regime mismatch is the affine front-end
(`vlsi/sca/raw_frontend.py`), which is per-board and stays UNSET on this
synthetic dev box (measured: benign FP 0.02 -> 1.00 here).

WHICH CAPTURES
--------------
`run20.csv` is a later capture of undocumented provenance. It is committed
(f16c5be) but three documents still call it untracked, and `v5rs_bridge`'s
`run*.csv` glob silently includes it — 213 windows instead of the 183 every
published six-capture number assumes. The headline here is the canonical SIX;
the seven-file figure is reported beside it so the difference is visible rather
than accidental.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from models.robustness import real_trace_ood as rto           # noqa: E402
from models.training_data.generate_dataset import batch_power_features  # noqa: E402
from vlsi.sca.v5rs_bridge import FACTOR3, load_real_sequences, window  # noqa: E402

OUT = REPO / "models" / "robustness" / "reports" / "triage_band_real_rate.json"

#: The six captures every published real-silicon number in this project is based on.
#:
#: CENSUS FOOTNOTE (close-out item (4b), 2026-08-07). Three of these six —
#: ``run01``, ``run08`` and ``run11`` — carry the ILA trigger-position artefact:
#: 2048 stored rows but only 2047 strobes, splitting ``dbg_phase`` 1024/1023
#: instead of 1024/1024 (ATTACKED_CAPTURE_RESULT.md §4.2, the same defect
#: QUEUE_VOLUME_RESULT.md §4c rejected three item-(3) arms for). The artefact row
#: carries ``dbg_strobe = 0`` and every consumer filters ``dbg_strobe == "1"``,
#: so **the null never entered a feature vector and no number computed here is
#: materially affected** — the only effect is 1023 masked encryptions instead of
#: 1024 in those three captures, 0.05 % of a campaign.
#:
#: THIS LIST IS NOT CHANGED, and must not be. Every published figure reproduces
#: from exactly these six files and has to keep reproducing. A fully-admissible
#: capture set was pursued separately as an ADDITIONAL cohort
#: (``vlsi/reports/repair_runs/``, ``vlsi/sca/census_repair_runs.py``); it does
#: not replace the canonical six and is never pooled into it. Any number must
#: say which set it is on.
CANONICAL_SIX = ["run01", "run02", "run03", "run06", "run08", "run11"]

#: The recommended operating point (`triage_band.RECOMMENDED_*`). NOT applied to
#: the environment; passed to the engine in-process.
BAND = (0.0, 0.20)

#: Deployed consensus (`ZT_WINDOW_ALERT=10:3`).
WINDOW_SIZE, WINDOW_THRESHOLD = 10, 3

SEED = 20260802

#: The synthetic figures this is measured against (vlsi/reports/triage_band_verify.json).
SYNTHETIC_REFERENCE = {
    "benign_plain_per_trace": 0.0000,
    "benign_mixture_per_trace": 0.0433,
    "benign_vripple_s1.0_per_trace": 0.0776,
    "benign_mixture_at_10_3_consensus": 0.0067,
}


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact binomial CI. A rate quoted off ~200 windows without one is a guess."""
    from scipy.stats import beta

    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def capture_files(which: str) -> list[str]:
    if which == "six":
        files = [str(FACTOR3 / f"{stem}.csv") for stem in CANONICAL_SIX]
        missing = [f for f in files if not Path(f).exists()]
        if missing:
            raise SystemExit(f"missing canonical captures: {missing}")
        return files
    return sorted(str(p) for p in FACTOR3.glob("run*.csv"))


def build_engine():
    """The DEPLOYED engine, with the band armed IN-PROCESS."""
    from core.ai_defense.inference_engine import InferenceEngine
    from core.model_registry import active_model_path, active_version

    path = active_model_path()
    engine = InferenceEngine(path, use_tflite=str(path).endswith(".tflite"),
                             triage_band=BAND)
    engine.load_model()
    # InferenceEngine silently falls back TFLite -> Keras; assert on the backend
    # it actually got, never on the path we asked for.
    engine.enable_sliding_window(WINDOW_SIZE, WINDOW_THRESHOLD)
    return engine, str(path), engine._backend, active_version()


def score(engine, traces: np.ndarray, feature_version: int) -> dict:
    """Decision distribution for one cohort, per trace and at 10:3 consensus."""
    feats = batch_power_features(traces, feature_version)
    engine._window.clear()              # consensus is per cohort, not cumulative
    engine._quarantine_window.clear()
    preds = [engine.predict(f) for f in np.asarray(feats, dtype=np.float32)]

    decisions = [p.decision for p in preds]
    n = len(decisions)
    counts = {d: decisions.count(d) for d in ("allow", "quarantine", "block")}
    k = counts["quarantine"]
    lo, hi = clopper_pearson(k, n)
    q_windows = sum(1 for p in preds if p.quarantine_window_alert)

    margins = np.array([p.margin for p in preds], dtype=np.float64)
    return {
        "n": n,
        "counts": counts,
        "quarantine_rate_per_trace": round(k / n, 6),
        "quarantine_rate_ci95": [round(lo, 6), round(hi, 6)],
        "quarantine_rate_at_10_3_consensus": round(q_windows / n, 6),
        "margin": {
            "median": round(float(np.median(margins)), 6),
            "p05": round(float(np.percentile(margins, 5)), 6),
            "min": round(float(margins.min()), 6),
            "below_band_bound": int((margins < BAND[1]).sum()),
        },
        "predicted_classes": {
            c: sum(1 for p in preds if p.class_name == c)
            for c in sorted({p.class_name for p in preds})
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--captures", choices=["six", "all"], default="six",
                    help="canonical six (default) or every run*.csv present")
    ap.add_argument("--frontend", metavar="CALIB.JSON", nargs="?",
                    const=str(REPO / "vlsi" / "reports" / "frontend_calibration.json"),
                    default=None,
                    help="add the DEPLOYABLE 'raw_frontend' regime by applying the "
                         "affine front-end IN-PROCESS from this calibration file. "
                         "Does NOT set ZT_RAW_FRONTEND, which must stay unset here.")
    args = ap.parse_args()

    assert not os.environ.get("ZT_TRIAGE_BAND"), \
        "ZT_TRIAGE_BAND is set in this environment; L2 must run with it unset " \
        "(the band is passed in-process, and nothing here is promoted)"
    assert not os.environ.get("ZT_RAW_FRONTEND"), \
        "ZT_RAW_FRONTEND must stay unset on this box (measured: benign FP 0.02 -> 1.00)"

    engine, model_path, backend, version = build_engine()
    feature_version = 2 if engine.feature_dim >= 88 else 1

    report = {
        "study": "FUTURE_WORK §4.8 L2 — REAL-silicon triage band quarantine rate",
        "provenance": {
            "benign_substrate": "REAL SILICON — Nexys A7-50T (xc7a50t-1csg324), "
                                "on-chip power_proxy_sensor SIM_MODE=0, RO edge "
                                "count per AES encryption. ONE BOARD, no hardware "
                                "serial recorded.",
            "dpa_cohort": "SYNTHETIC training-DPA leakage superimposed on the REAL "
                          "substrate (real_trace_ood.superimpose_dpa) — cross-domain, "
                          "reported for contrast only.",
            "captures": args.captures,
            "capture_files": [Path(f).name for f in capture_files(args.captures)],
            "run20_note": "run20.csv is a later capture of UNDOCUMENTED provenance. "
                          "It is committed (f16c5be) but FRONTEND_DEPLOYMENT_PLAN.md, "
                          "vlsi/ENG_NOTES.md and WORKSTREAM_D_PLAN.md still call it "
                          "untracked. --captures six excludes it.",
        },
        "deployed": {
            "model_version": version, "model_path": model_path, "backend": backend,
            "feature_version": feature_version, "feature_dim": int(engine.feature_dim),
            "band": {"conf_lo": BAND[0], "margin_lo": BAND[1]},
            "consensus": f"{WINDOW_SIZE}:{WINDOW_THRESHOLD}",
            "band_source": "IN-PROCESS ONLY — ZT_TRIAGE_BAND is not set on this host",
        },
        "synthetic_reference": SYNTHETIC_REFERENCE,
        "regimes": {},
    }

    seqs = load_real_sequences(capture_files(args.captures))
    raw_all = window(seqs["all"])
    report["n_windows_total"] = int(raw_all.shape[0])

    cohorts, meta = rto.build_cohorts(raw_all, seed=SEED)
    report["domain_meta"] = meta
    for regime, cohs in cohorts.items():
        report["regimes"][regime] = {
            "deployable": regime == "raw",
            "note": ("real device scale/offset untouched — the honest worst case"
                     if regime == "raw" else
                     "EVALUATION ORACLE: per-window z-score to the synthetic benign "
                     "moments; normalises amplitude evidence away, NOT deployable"),
            "cohorts": {name: score(engine, batch, feature_version)
                        for name, batch in cohs.items()},
        }

    # ---- the DEPLOYABLE regime -------------------------------------------
    # `raw` is degenerate on this box (benign FP 1.0 -> every window blocks, so
    # no window is ever band-eligible) and `domain_matched` is an oracle. The
    # affine front-end is the per-board answer to that mismatch, so it is the
    # only column that can honestly be called a deployable quarantine rate.
    if args.frontend:
        from vlsi.sca.raw_frontend import AffineFrontEnd

        fe = AffineFrontEnd.from_calibration_file(args.frontend)
        benign = rto.resample_to(fe.transform(raw_all), rto.TRACE_LEN)
        dpa = rto.superimpose_dpa(benign, np.random.default_rng(SEED + 1))
        report["front_end"] = {**fe.meta(), "calibration_file": str(args.frontend),
                               "flag_state": "ZT_RAW_FRONTEND UNSET — applied "
                                             "IN-PROCESS for this measurement only"}
        report["regimes"]["raw_frontend"] = {
            "deployable": True,
            "note": "affine benign-calibrated normalization (per board) — THE "
                    "deployable regime; raw is degenerate here and domain_matched "
                    "is an oracle",
            "cohorts": {"NO_ATTACK": score(engine, benign, feature_version),
                        "DPA": score(engine, dpa, feature_version)},
        }

    # The headline is the canonical six; --captures all writes beside it rather
    # than over it, so the run20.csv contrast stays visible as evidence.
    out = OUT if args.captures == "six" else OUT.with_name(f"{OUT.stem}_all.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))

    print(f"\n=== §4.8 L2 — REAL quarantine rate ({args.captures} captures, "
          f"{report['n_windows_total']} windows) ===")
    print(f"deployed: {version} / {backend} / fv{feature_version}, "
          f"band margin<{BAND[1]}, consensus {WINDOW_SIZE}:{WINDOW_THRESHOLD}")
    for regime, block in report["regimes"].items():
        tag = "DEPLOYABLE" if block["deployable"] else "ORACLE (not deployable)"
        print(f"\n-- {regime} [{tag}]")
        for cohort, m in block["cohorts"].items():
            src = "REAL" if cohort == "NO_ATTACK" else "SYNTHETIC-on-REAL"
            print(f"   {cohort:<10} [{src}] n={m['n']:<4} "
                  f"quarantine {m['quarantine_rate_per_trace']:.4f} "
                  f"CI95 [{m['quarantine_rate_ci95'][0]:.4f}, "
                  f"{m['quarantine_rate_ci95'][1]:.4f}]  "
                  f"10:3 {m['quarantine_rate_at_10_3_consensus']:.4f}  "
                  f"{m['counts']}")
    print(f"\nsynthetic reference (SYNTHETIC): {SYNTHETIC_REFERENCE}")
    print(f"\n[L2] saved -> {out}")
    print("NOTHING PROMOTED. ZT_TRIAGE_BAND remains unset on this host.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
