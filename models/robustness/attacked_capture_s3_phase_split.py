"""ATTACKED_CAPTURE_PLAN §6 (task S3) — the deployed path on the one REAL
countermeasure contrast the board can produce without new gear.

WHAT THIS IS, STATED BEFORE ANY NUMBER
--------------------------------------
Task S0 established that **no honest attack stimulus is reachable on this host
without new gear** (see `ATTACKED_CAPTURE_RESULT.md` §2). So there is no attacked
capture to score. What the committed bitstream *does* already produce, in every
capture ever taken, is a two-phase contrast:

* ``dbg_phase == 0`` — **unprotected**. The AES input is the plaintext directly.
  Real-silicon TVLA on this phase is **|t| = 8.94: the device is leaking**, and a
  first-order DPA against it would succeed.
* ``dbg_phase == 1`` — **plaintext-masked**. Same core, same campaign, fresh mask
  per encryption. Real-silicon TVLA **|t| = 2.44: the leak is suppressed.**

This is **countermeasure-OFF vs countermeasure-ON on real silicon**. It is NOT
attacked-vs-benign, and this file will not call it that. Both phases are the
board running its own campaign; no adversary is present in either. It is
reported because it is the only contrast in the project where *the security-
relevant physical property actually differs* and *both sides are REAL*.

WHY IT IS WORTH SCORING ANYWAY
------------------------------
`FUTURE_WORK` §4.8 found the triage band **INERT on real benign silicon** (0/183,
0/123), margins pinned near 1.0. That was measured on the pooled capture — both
phases together. The open question it leaves is whether the deployed path
distinguishes real silicon that is *leaking* from real silicon that is not. If
the margins are identical across the phases, the §4.8 finding gets stronger and
narrower: the deployed path is insensitive not merely to benign variation but to
a real, TVLA-confirmed change in the device's leakage. That is a result about
real silicon, exactly as plan §10 anticipates.

THE PATH
--------
Identical to `attacked_capture_s1_control.py`: windows go through
`MonitoringPipeline.process_trace` with the live engine and the live feature
extractor, band armed **process-scoped** at the deployed `(0.0, 0.20)`. S1 proved
that path fires; anything near zero here is therefore about the substrate.

LABELLING
---------
**REAL SILICON**, Nexys A7-50T, one board, serial 210292B578F2A. Raw regime — the
device's own scale and offset, untouched. ``ZT_RAW_FRONTEND`` is never set (it
measured benign FP 1.0000 on this host) and is asserted unset. The band is
**NOT armed on the host** and **NOT re-tuned** (invariant I5). Nothing promoted.

Run from repo root::

    python models/robustness/attacked_capture_s3_phase_split.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if not (REPO / "models" / "training_v2").is_dir():  # pragma: no cover
    raise SystemExit(f"cannot locate repo root from {__file__}")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

FACTOR3 = REPO / "vlsi" / "reports" / "factor3_runs"
TIMED = REPO / "vlsi" / "reports" / "timed_runs"

#: The six captures every published real-silicon number in this project rests on.
#: Pinned explicitly — the run*.csv glob is NOT stable (§4.8 L2, run20.csv).
#:
#: CENSUS FOOTNOTE (close-out item (4b), 2026-08-07): ``run01``, ``run08`` and
#: ``run11`` carry the ILA trigger-position artefact — 2048 rows, 2047 strobes,
#: ``dbg_phase`` 1024/1023 (§4.2 below is where this was found). They are
#: INADMISSIBLE under ``admissibility()`` and this file already excludes them
#: from scoring, which is why the canonical-six cohort contributes three
#: captures. No committed number is materially affected: every consumer filters
#: ``dbg_strobe == "1"``, so the null never entered a feature vector. The list is
#: deliberately NOT edited — it is what published figures reproduce from.
CANONICAL_SIX = ["run01", "run02", "run03", "run06", "run08", "run11"]

#: The five admissible arms of close-out item (3), listed in QUEUE_VOLUME_RESULT
#: §4. Same board, same bitstream, captured 2026-08-06. They are scored as a
#: SEPARATE cohort, never pooled into the canonical six.
ITEM3_ADMISSIBLE = ["run01", "run11", "run12", "run13", "run22"]

DEPLOYED_BAND = "0.0:0.20"
BOARD_SERIAL = "210292B578F2A"


def load_capture(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Return (samples, phase) over stored rows with dbg_strobe == 1."""
    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") == "1"]
    samp = np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)
    ph = np.array([int(r["dbg_phase"]) for r in rows], dtype=np.int64)
    return samp, ph


def admissibility(path: Path) -> dict:
    """The plan's own bar, applied per capture and REPORTED whatever it says.

    Admissible == 2048 stored rows splitting 1024/1024 on ``dbg_phase``. The
    1025/1023 artefact is the ILA's trigger-position sample (QUEUE_VOLUME_RESULT
    §4c); it is excluded and never relaxed.
    """
    with open(path, newline="") as fh:
        all_rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") in ("0", "1")]
    strobes = [r for r in all_rows if r["dbg_strobe"] == "1"]
    ph = [int(r["dbg_phase"]) for r in strobes]
    n0, n1 = ph.count(0), ph.count(1)
    return {"capture": path.name, "rows_total": len(all_rows),
            "strobes": len(strobes), "phase0": n0, "phase1": n1,
            "admissible": len(strobes) == 2048 and n0 == 1024 and n1 == 1024}


def windows(seq: np.ndarray, win_len: int = 128, stride: int = 64) -> np.ndarray:
    """Identical slicing to `vlsi/sca/v5rs_bridge.py` (WIN_LEN 128, STRIDE 64)."""
    out = [seq[s:s + win_len]
           for s in range(0, len(seq) - win_len + 1, stride)]
    return np.stack(out).astype(np.float64) if out else np.empty((0, win_len))


def build_pipeline():
    """The LIVE objects. `get_inference_engine` is lru_cache'd and resolves the
    band ONCE in __init__, so the cache must be cleared after os.environ changes."""
    from gateway.api.dependencies import get_feature_extractor, get_inference_engine
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    get_inference_engine.cache_clear()
    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()

    class Recording(MonitoringPipeline):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.records: list[dict] = []

        def _store_prediction(self, device_id, prediction, features):
            self.records.append({
                "class_name": str(prediction.get("class_name")),
                "confidence": float(prediction.get("confidence", 0.0)),
                "margin": float(prediction.get("margin", float("nan"))),
                "is_attack": bool(prediction.get("is_attack")),
                "decision": str(prediction.get("decision", "")),
            })
            return super()._store_prediction(device_id, prediction, features)

    pipe = Recording(inference_engine=engine,
                     feature_extractor=get_feature_extractor())
    return pipe, engine


def serve(cohort: str, raw: np.ndarray, frontend: str | None,
          capture_names: list[str]) -> dict:
    """Serve one phase-cohort of REAL windows through the live pipeline.

    ``frontend`` is a calibration JSON applied IN-PROCESS to the windowed raw
    sequence, exactly as §4.8 L2/L3 did. The ``ZT_RAW_FRONTEND`` *flag* stays
    unset on this host (it measured benign FP 1.0000 here) — this is the
    deployable *regime*, not the flag.
    """
    from gateway.db import quarantine_queue
    from models.robustness.real_trace_ood import resample_to, TRACE_LEN

    if frontend:
        from vlsi.sca.raw_frontend import AffineFrontEnd
        raw = AffineFrontEnd.from_calibration_file(frontend).transform(raw)

    pipe, engine = build_pipeline()
    armed = getattr(engine, "_triage_band", None)
    assert armed is not None, (
        f"{cohort}: the band did not reach the live engine — flag not re-resolved")
    assert pipe._triage_persist is True, f"{cohort}: persistence did not arm"

    device = f"real-a7-{cohort}"
    traces = resample_to(raw, TRACE_LEN)
    for t in traces:
        pipe.process_trace(SimpleNamespace(device_id=device,
                                           samples=np.asarray(t, dtype=np.float32)))

    rec = pipe.records
    per_cap = len(traces) // max(1, len(capture_names))

    def capture_of(i: int) -> str:
        return (capture_names[i // per_cap]
                if per_cap and i // per_cap < len(capture_names) else "?")

    m = np.array([r["margin"] for r in rec], dtype=float)
    st = dict(pipe._stats[device])
    rows = quarantine_queue.list_items(device_id=device, limit=10 ** 6)
    classes: dict[str, int] = {}
    for r in rec:
        classes[r["class_name"]] = classes.get(r["class_name"], 0) + 1

    # Every window that is not a confident NO_ATTACK, named individually. At these
    # n a rate is not the useful object — the individual windows are.
    notable = [{"window_index": i, "capture": capture_of(i), **r}
               for i, r in enumerate(rec)
               if r["class_name"] != "NO_ATTACK" or r["decision"] == "quarantine"]

    return {
        "cohort": cohort,
        "label": "REAL SILICON",
        "board_serial": BOARD_SERIAL,
        "regime": ("frontend — benign-calibrated affine normalisation applied "
                   "in-process (DEPLOYABLE regime; the ZT_RAW_FRONTEND flag "
                   "stays unset on this host)"
                   if frontend else
                   "raw — device scale/offset untouched, no front-end"),
        "band": DEPLOYED_BAND,
        "band_armed_in_engine": list(armed),
        "backend": getattr(engine, "_backend", None),
        "n_windows": int(len(traces)),
        "class_counts": dict(sorted(classes.items(), key=lambda kv: -kv[1])),
        "attack_predictions": int(st["attacks"]),
        "window_alerts_10_3": int(st["window_alerts"]),
        "quarantine_decisions": int(st["quarantined"]),
        "queue_rows": int(len(rows)),
        "band_occupancy_rate": round(st["quarantined"] / max(1, len(traces)), 6),
        "margin_min": round(float(m.min()), 6),
        "margin_p05": round(float(np.percentile(m, 5)), 6),
        "margin_median": round(float(np.median(m)), 6),
        "margin_max": round(float(m.max()), 6),
        "margin_frac_below_0.20": round(float((m < 0.20).mean()), 6),
        "captures_in_order": capture_names,
        "windows_per_capture": per_cap,
        "notable_windows": notable,
        "_margins": [round(float(x), 6) for x in m],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queue-db",
                    default=str(REPO / "vlsi" / "reports" / "s3_phase_queue.sqlite"))
    ap.add_argument("--out", default=str(REPO / "vlsi" / "reports"
                                         / "attacked_capture_s3_phase_split.json"))
    ap.add_argument("--frontend",
                    default=str(REPO / "vlsi" / "reports"
                                / "frontend_calibration.json"),
                    help="benign calibration applied IN-PROCESS for the deployable "
                         "regime. The ZT_RAW_FRONTEND flag is never set.")
    args = ap.parse_args()

    assert not os.environ.get("ZT_RAW_FRONTEND"), \
        "ZT_RAW_FRONTEND must stay unset on this host"
    assert "ztiot_dev.sqlite" not in args.queue_db, \
        "refusing to write the deployed dashboard queue"

    from gateway.db import migrate as migrate_mod

    Path(args.queue_db).parent.mkdir(parents=True, exist_ok=True)
    Path(args.queue_db).unlink(missing_ok=True)
    os.environ["ZT_QUEUE_DB"] = args.queue_db
    os.environ["ZT_TRIAGE_BAND"] = DEPLOYED_BAND      # process-scoped, never setx
    os.environ["ZT_TRIAGE_PERSIST"] = "1"
    assert migrate_mod.apply_sqlite(args.queue_db) is True

    sets = {
        "canonical_six": [FACTOR3 / f"{s}.csv" for s in CANONICAL_SIX],
        "item3_admissible": [TIMED / f"{s}.csv" for s in ITEM3_ADMISSIBLE],
    }
    admiss, cohorts, used = {}, {}, {}
    for setname, files in sets.items():
        checks = [admissibility(f) for f in files if f.exists()]
        admiss[setname] = checks
        good = [f for f, c in zip(files, checks) if c["admissible"]]
        un, ma = [], []
        for f in good:
            samp, ph = load_capture(f)
            un.append(windows(samp[ph == 0]))
            ma.append(windows(samp[ph == 1]))
        if good:
            names = [f.name for f in good]
            cohorts[f"{setname}::unprotected"] = np.concatenate(un)
            cohorts[f"{setname}::masked"] = np.concatenate(ma)
            used[f"{setname}::unprotected"] = names
            used[f"{setname}::masked"] = names

    # Two regimes, both reported. `raw` is the worst case and the honest one;
    # `frontend` is the only one that is deployable, and is the only one in which
    # the phase comparison means anything (see the reading below).
    regimes = {"raw": None, "frontend": args.frontend}
    passes = {f"{rname}::{name}": serve(f"{rname}::{name}", raw, fe, used[name])
              for rname, fe in regimes.items()
              for name, raw in cohorts.items()}

    def cmp(setname: str, rname: str = "frontend") -> dict:
        u = passes.get(f"{rname}::{setname}::unprotected")
        k = passes.get(f"{rname}::{setname}::masked")
        if not (u and k):
            return {"available": False}
        from scipy.stats import mannwhitneyu, fisher_exact
        mu, mk = np.array(u["_margins"]), np.array(k["_margins"])
        stat, p = mannwhitneyu(mu, mk, alternative="two-sided")
        # Directional check on the thing that actually varies: how many windows
        # are NOT a confident NO_ATTACK. Fisher, because the counts are single
        # digits and a chi-square here would be nonsense.
        nu, nk = len(u["notable_windows"]), len(k["notable_windows"])
        _, pf = fisher_exact([[nu, len(mu) - nu], [nk, len(mk) - nk]])
        return {
            "notable_unprotected": nu, "notable_masked": nk,
            "fisher_p_notable": round(float(pf), 6),
            "fisher_note": (
                "Every non-NO_ATTACK window in this set falls in the UNPROTECTED "
                "phase — but at these counts that is a DIRECTION, not a result."
                if nu > 0 and nk == 0 else
                "Both phases saturate identically; the split carries no "
                "information here." if nu == len(mu) and nk == len(mk) else
                "Neither phase is cleanly separated by this count."),
            "available": True,
            "n_unprotected": len(mu), "n_masked": len(mk),
            "median_margin_unprotected": round(float(np.median(mu)), 6),
            "median_margin_masked": round(float(np.median(mk)), 6),
            "band_occupancy_unprotected": u["band_occupancy_rate"],
            "band_occupancy_masked": k["band_occupancy_rate"],
            "mannwhitney_u": float(stat), "mannwhitney_p": float(p),
            "separable_at_0.01": bool(p < 0.01),
        }

    out = {
        "study": "ATTACKED_CAPTURE_PLAN §6 (S3) — deployed v6 path on REAL "
                 "countermeasure-OFF vs countermeasure-ON silicon",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "NOT_AN_ATTACKED_CAPTURE": (
            "phase 0 is UNPROTECTED AES, phase 1 is PLAINTEXT-MASKED AES. Both are "
            "the board running its own campaign; no adversary is present in either. "
            "This is a countermeasure contrast, not attacked-vs-benign traffic, and "
            "no row here may be relabelled as an attack. The real attacked corpus "
            "remains EMPTY — see ATTACKED_CAPTURE_RESULT.md §2 (task S0)."),
        "data_label": "REAL SILICON (Nexys A7-50T, one board, serial "
                      f"{BOARD_SERIAL}). No synthetic cohort in this file.",
        "model_version_env": os.environ.get("ZT_MODEL_VERSION"),
        "window_alert_env": os.environ.get("ZT_WINDOW_ALERT"),
        "band_scope": "PROCESS-SCOPED os.environ only. Not setx-ed, not re-tuned "
                      "(invariant I5). Rollback: the process exited.",
        "windowing": {"win_len": 128, "stride": 64,
                      "note": "identical to vlsi/sca/v5rs_bridge.py"},
        "admissibility": admiss,
        "passes": {k: {kk: vv for kk, vv in v.items() if kk != "_margins"}
                   for k, v in passes.items()},
        "comparison": {r: {s: cmp(s, r) for s in sets} for r in regimes},
    }

    # The confound that has to be checked before the phase story is told at all:
    # if every non-NO_ATTACK window is the FIRST window of its capture, the signal
    # is the start-of-campaign transient (S_WARMUP / RO settling), not leakage.
    fe_notable = [w for k, p in passes.items() if k.startswith("frontend::")
                  for w in p["notable_windows"]]
    per_cap_fe = {k: p["windows_per_capture"] for k, p in passes.items()
                  if k.startswith("frontend::")}
    firsts = [w for k, p in passes.items() if k.startswith("frontend::")
              for w in p["notable_windows"]
              if p["windows_per_capture"] and
              w["window_index"] % p["windows_per_capture"] == 0]
    out["start_of_campaign_confound"] = {
        "notable_windows_total": len(fe_notable),
        "of_which_first_window_of_a_capture": len(firsts),
        "windows_per_capture": per_cap_fe,
        "verdict": (
            "ALL of them. The non-NO_ATTACK windows are the FIRST window of an "
            "unprotected-phase campaign — the S_WARMUP / ring-oscillator settling "
            "transient at campaign start, which phase 1 does not repeat because "
            "the RO is already warm by the phase switch. This is the leading "
            "explanation and it is NOT leakage detection. Any claim that the "
            "detector 'sees' the unprotected phase must first exclude it."
            if fe_notable and len(firsts) == len(fe_notable) else
            "Not all notable windows are at a capture boundary, so the transient "
            "does not explain them all — report both."
            if fe_notable else "No notable windows to explain."),
    }

    six = out["comparison"]["frontend"]["canonical_six"]
    out["reading"] = (
        "In the DEPLOYABLE (front-end) regime the deployed path does NOT separate "
        "real leaking silicon from real masked silicon: margins overlap and band "
        "occupancy is unchanged. Read next to the §4.8 finding — the band is inert "
        "on real silicon even when the device's own measured TVLA leakage changes "
        "by 3.67x between the two cohorts."
        if six.get("available") and not six.get("separable_at_0.01") else
        "The deployed path DOES separate the two real phases at p<0.01. Report the "
        "effect size, not just the p-value: at these n a tiny shift is significant."
        if six.get("available") else
        "No admissible capture pair was available.")
    out["raw_regime_note"] = (
        "The `raw` regime saturates: every window is UNKNOWN at confidence ~1.0 and "
        "margin exactly 1.0, in BOTH phases. That is the documented raw-regime "
        "mismatch (real device mean ~2860 vs the synthetic substrate's ~1.6), the "
        "same effect the affine front-end was built for — it is NOT evidence about "
        "the phases, and the phase comparison in that regime is vacuous by "
        "construction. It is reported because suppressing the worst case would be "
        "the dishonest half of a two-regime convention.")

    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("\n=== S3 — REAL silicon, countermeasure OFF vs ON, deployed band ===")
    for name, p in out["passes"].items():
        print(f"\n-- {name}  n={p['n_windows']}  backend={p['backend']}")
        print(f"   classes {p['class_counts']}")
        print(f"   quarantined {p['quarantine_decisions']} "
              f"({p['band_occupancy_rate']})   window_alerts {p['window_alerts_10_3']}")
        print(f"   margin min {p['margin_min']}  p05 {p['margin_p05']}  "
              f"median {p['margin_median']}")
    for s, c in out["comparison"].items():
        print(f"\n[{s}] {c}")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
