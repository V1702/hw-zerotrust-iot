"""ATTACKED_CAPTURE_PLAN §4 (task S1) — the POSITIVE CONTROL for the queue producer.

WHY THIS EXISTS
---------------
`FUTURE_WORK` §4.8 read **0/183 offline and 0/123 live** and it took a long time to
believe, because `quarantine_queue.enqueue()` turned out to have **no production caller
at all**. A zero-expected result is worthless without a positive control. §4.8 L3 did
supply one, but at a DEGENERATE band — `(0.0, 1.01)`, which quarantines every non-attack
window by construction. That proves the wiring; it does **not** prove that the
**deployed operating point** `(0.0, 0.20)` can ever route anything.

This script closes that gap. It serves a SYNTHETIC cohort whose margins are known to
fall inside the deployed band through the *same* `MonitoringPipeline.process_trace`
path the real captures use, at the *deployed* band, and shows rows reach the queue.

TWO COHORTS, and the contrast is the whole point
------------------------------------------------
* ``benign_vripple_s1.0`` — the EVAL-ONLY held-out benign stress generator the G10 gate
  uses. `vlsi/reports/triage_band_verify.json` records **0.0776 per trace** in the band.
  **EXPECTED TO FIRE.**
* ``benign_plain`` — the plain `_base` substrate. Recorded at **0.0000 per trace**.
  **EXPECTED NULL.** Without this, a firing control only shows the band fires on
  *everything*, which is the §4.8 failure mode wearing the opposite coat.

Both cohorts are **SYNTHETIC**. Nothing here is real silicon.

WHAT IS NOT DONE
----------------
READ-ONLY with respect to every deployed artefact. No training, no weights written, no
threshold changed, no eval generator modified, no band re-tuned (invariant I5).
``ZT_TRIAGE_BAND`` is **process-scoped** — set in this process's ``os.environ`` only,
never ``setx``; the rollback is "the process exited". ``ZT_RAW_FRONTEND`` is never set
and is asserted unset. ``ZT_BOARD_SERIAL`` is never set. The queue DB is a throwaway
under ``vlsi/reports/``, never the deployed dev sqlite.

TRAP THAT BIT §4.8 L3 AND IS RE-ARMED HERE
------------------------------------------
``get_inference_engine`` is ``@lru_cache(maxsize=1)`` and ``InferenceEngine`` resolves
``default_triage_band()`` ONCE in ``__init__``. The cache must be cleared after the
environment changes or the engine keeps the band it was born with. This script asserts
on ``engine._triage_band`` after building, so an unarmed engine fails loudly instead of
reporting its zero as a result.

Run from repo root::

    python models/robustness/attacked_capture_s1_control.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if not (REPO / "models" / "training_v2").is_dir():  # pragma: no cover
    raise SystemExit(f"cannot locate repo root from {__file__}")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

SEED = 20260806
DEVICE_ID = "s1-control-synthetic"

#: The DEPLOYED operating point from `core/ai_defense/triage_band.py`: confidence gate
#: off, margin is the axis. NOT a candidate, NOT tuned here.
DEPLOYED_BAND = "0.0:0.20"

#: Committed per-trace band rates, `vlsi/reports/triage_band_verify.json`.
EXPECTED = {"benign_vripple_s1.0": 0.0776, "benign_plain": 0.0000}


def cohorts(n_vripple: int, n_plain: int) -> dict[str, np.ndarray]:
    """RAW traces (not features) — the live path extracts its own features."""
    import models.training_v2.data as D
    from models.training_data.generate_dataset import _base
    from models.robustness.vripple_specificity import gen_vripple

    n = D.TRACE_LEN
    rv = np.random.default_rng(SEED + 30)
    rb = np.random.default_rng(SEED + 1)
    return {
        "benign_vripple_s1.0": gen_vripple(n_vripple, n, rv, severity=1.0),
        "benign_plain": _base(n_plain, n, rb, 1.6, 0.35),
    }


class _RecordingPipeline:
    """Thin observer around the LIVE pipeline.

    Subclasses `MonitoringPipeline` and overrides `_store_prediction` only — the
    InfluxDB sink, which is down on this host and is not on the decision path. The
    decision, the band and the enqueue are untouched, so the path under test is the
    deployed one.
    """

    @staticmethod
    def make():
        from core.ai_defense.monitoring_pipeline import MonitoringPipeline

        class Recording(MonitoringPipeline):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.margins: list[float] = []
                self.decisions: list[str] = []

            def _store_prediction(self, device_id, prediction, features):
                self.margins.append(float(prediction.get("margin", float("nan"))))
                self.decisions.append(str(prediction.get("decision", "")))
                return super()._store_prediction(device_id, prediction, features)

        return Recording


def build_pipeline():
    """The LIVE objects, exactly as `gateway/startup.py` wires them (§4.8 L3)."""
    from gateway.api.dependencies import get_feature_extractor, get_inference_engine

    get_inference_engine.cache_clear()
    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()
    pipe = _RecordingPipeline.make()(inference_engine=engine,
                                     feature_extractor=get_feature_extractor())
    return pipe, engine


def serve(name: str, traces: np.ndarray, band: str) -> dict:
    """One serving pass of one cohort at one band, through the live pipeline."""
    from gateway.db import quarantine_queue

    os.environ["ZT_TRIAGE_BAND"] = band
    os.environ["ZT_TRIAGE_PERSIST"] = "1"

    pipe, engine = build_pipeline()
    armed = getattr(engine, "_triage_band", None)
    assert armed is not None, (
        f"{name}: ZT_TRIAGE_BAND={band} did not reach the live engine "
        f"(_triage_band is None) — the lru_cache was not re-resolved")
    assert pipe._triage_persist is True, f"{name}: persistence did not arm"

    device = f"{DEVICE_ID}-{name}"
    # `limit` defaults to 100 (a browser list view); this is a census, so ask for
    # everything or the control silently caps at 100 rows.
    census = dict(device_id=device, limit=10 ** 6)
    rows_before = len(quarantine_queue.list_items(**census))

    t0 = time.perf_counter()
    for s in traces:
        pipe.process_trace(SimpleNamespace(
            device_id=device, samples=np.asarray(s, dtype=np.float32)))
    elapsed = time.perf_counter() - t0

    rows = quarantine_queue.list_items(**census)
    st = dict(pipe._stats[device])
    m = np.asarray(pipe.margins, dtype=float)
    persisted_margins = [float(r["margin"]) for r in rows]
    # `list_items` deliberately omits `features` (88 floats/row, rendered in a
    # browser). §4.4's whole claim is that the features are persisted, so read one
    # back through the detail view, which is where they live.
    detail = quarantine_queue.get(rows[0]["id"]) if rows else None
    feat_len = len(detail.get("features") or []) if isinstance(detail, dict) else None

    return {
        "cohort": name,
        "label": "SYNTHETIC",
        "band": band,
        "band_armed_in_engine": list(armed),
        "backend": getattr(engine, "_backend", None),
        "n_served": int(len(traces)),
        "quarantine_decisions": int(st["quarantined"]),
        "quarantine_rate_per_trace": round(st["quarantined"] / len(traces), 6),
        "expected_rate_committed": EXPECTED[name],
        "rate_note": "The committed rate is a DIFFERENT DRAW (seed 20260731, and "
                     "scored through evaluate_ood.Predictor rather than the serving "
                     "pipeline). It is an order-of-magnitude expectation for this "
                     "control, not a value to reproduce — and nothing here is tuned "
                     "to make the two agree.",
        "queue_rows_written": int(len(rows) - rows_before),
        "attacks": int(st["attacks"]),
        "window_alerts": int(st["window_alerts"]),
        "margin_min": round(float(m.min()), 6),
        "margin_p05": round(float(np.percentile(m, 5)), 6),
        "margin_median": round(float(np.median(m)), 6),
        "margin_frac_below_0.20": round(float((m < 0.20).mean()), 6),
        "persisted_margin_max": (round(max(persisted_margins), 6)
                                 if persisted_margins else None),
        "first_row_feature_len": feat_len,
        "elapsed_s": round(elapsed, 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n-vripple", type=int, default=2048,
                    help="VRIPPLE s1.0 traces to serve (expected ~7.8%% quarantined)")
    ap.add_argument("--n-plain", type=int, default=2048,
                    help="plain-benign traces to serve (expected 0)")
    ap.add_argument("--queue-db",
                    default=str(REPO / "vlsi" / "reports" / "s1_control_queue.sqlite"),
                    help="throwaway queue DB — never the deployed dev sqlite")
    ap.add_argument("--out", default=str(REPO / "vlsi" / "reports"
                                         / "attacked_capture_s1_control.json"))
    args = ap.parse_args()

    assert not os.environ.get("ZT_RAW_FRONTEND"), \
        "ZT_RAW_FRONTEND must stay unset on this host (benign FP 0.0000 -> 1.0000)"
    assert "ztiot_dev.sqlite" not in args.queue_db, \
        "refusing to write the deployed dashboard queue"

    from gateway.db import migrate as migrate_mod

    Path(args.queue_db).parent.mkdir(parents=True, exist_ok=True)
    Path(args.queue_db).unlink(missing_ok=True)
    os.environ["ZT_QUEUE_DB"] = args.queue_db
    assert migrate_mod.apply_sqlite(args.queue_db) is True

    C = cohorts(args.n_vripple, args.n_plain)
    passes = [serve(name, C[name], DEPLOYED_BAND)
              for name in ("benign_vripple_s1.0", "benign_plain")]
    fire, null = passes[0], passes[1]

    out = {
        "study": "ATTACKED_CAPTURE_PLAN §4 (S1) — positive control for the "
                 "quarantine producer at the DEPLOYED band",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "model_version_env": os.environ.get("ZT_MODEL_VERSION"),
        "window_alert_env": os.environ.get("ZT_WINDOW_ALERT"),
        "data_label": "SYNTHETIC — both cohorts are generated, no real silicon here",
        "band_scope": "PROCESS-SCOPED os.environ only. Nothing setx-ed; the rollback "
                      "is that the process exited. The band was NOT tuned (I5).",
        "queue_db": args.queue_db,
        "seed": SEED,
        "passes": passes,
        "gate_A2": {
            "positive_control_fires": fire["quarantine_decisions"] > 0,
            "rows_reached_the_queue": fire["queue_rows_written"] > 0,
            "features_persisted": bool(fire["first_row_feature_len"]),
            "null_cohort_stays_quiet": null["quarantine_decisions"]
                                       <= max(1, int(0.005 * null["n_served"])),
        },
    }
    out["gate_A2"]["PASS"] = all(bool(v) for v in out["gate_A2"].values())
    out["reading"] = (
        "The deployed band (0.0, 0.20) CAN route traffic to the queue through the "
        "live MonitoringPipeline path, and the queue CAN persist it with its 88 "
        "features. Any subsequent zero on real silicon is therefore a statement "
        "about the substrate, not about a dead producer."
        if out["gate_A2"]["PASS"] else
        "GATE A2 FAILED — the producer did not fire at the deployed band. Do not "
        "interpret any real-silicon zero until this is resolved.")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("\n=== S1 — positive control, DEPLOYED band, SYNTHETIC cohorts ===")
    for p in passes:
        print(f"\n-- {p['cohort']}  band={p['band']}  backend={p['backend']}")
        print(f"   served {p['n_served']}  quarantined {p['quarantine_decisions']} "
              f"({p['quarantine_rate_per_trace']}, committed {p['expected_rate_committed']})")
        print(f"   queue rows written {p['queue_rows_written']}  "
              f"feature len {p['first_row_feature_len']}")
        print(f"   margin  min {p['margin_min']}  p05 {p['margin_p05']}  "
              f"median {p['margin_median']}")
    print(f"\nGATE A2: {'PASS' if out['gate_A2']['PASS'] else 'FAIL'}")
    print(f"wrote {args.out}")
    return 0 if out["gate_A2"]["PASS"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
