"""P5 — the per-window arrays the live artefacts do not keep, with a faithfulness gate.

WHY THIS EXISTS
===============
``live_traffic_run.main()`` strips every ``_``-prefixed key from BOTH the
committed JSON and the JSONL (``if not k.startswith("_")``), and never records
per-window class, confidence or verdict at all. So a live run persists only
per-capture REDUCTIONS -- the defect this project has named before ("persist
per-window arrays, not reductions"). It cannot be fixed inside a run that has
already happened.

So the P5 captures are served AGAIN, in the order the live consumer served them,
through the identical deployed path (same resolvers, same RAW front-end via the
registry, same ``score_capture``), and every window's verdict is recorded.

THE GATE THAT MAKES THIS ADMISSIBLE
-----------------------------------
A re-score is only evidence about the live run if it reproduces it. Per capture,
the re-score must equal the LIVE JSONL line exactly on: n_windows, classes,
decisions, attacks, window_alerts, margin_min, margin_median. Any mismatch fails
the gate and the arrays are not to be quoted. Serving order is preserved because
the 10:3 deque and the warm-up counters carry state across captures.

THE PAGER IS CLEARED IN THIS PROCESS. ``ZT_ALERT_WEBHOOK_URL`` is removed before
anything is built: a re-score must not page a human. Verdicts do not depend on
delivery, and the gate compares verdicts only. Delivery counts are the live
run's, not this file's.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.config.hive import read_hive                         # noqa: E402
from core.config.settings import ALL_DEPLOYMENT_FLAGS          # noqa: E402

REPORTS = REPO / "models" / "robustness" / "reports"
LIVE_JSONL = REPORTS / "p5_live_windows.jsonl"
RUNS = REPO / "vlsi" / "reports" / "p5_live_runs"
OUT = REPORTS / "p5_per_window.json"
GATED = ("n_windows", "classes", "decisions", "attacks", "window_alerts",
         "margin_min", "margin_median")
KEEP = ("class_name", "confidence", "margin", "is_attack", "decision",
        "window_alert", "long_window_alert", "withheld_is_attack")


def seed_from_hive_without_pager() -> None:
    for f in ALL_DEPLOYMENT_FLAGS:
        v = read_hive(f)
        if v:
            os.environ[f] = v
        else:
            os.environ.pop(f, None)
    os.environ.pop("ZT_ALERT_WEBHOOK_URL", None)


def _num(v):
    if hasattr(v, "item"):
        v = v.item()
    return round(v, 6) if isinstance(v, float) else v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live-jsonl", default=str(LIVE_JSONL))
    ap.add_argument("--runs-dir", default=str(RUNS))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    seed_from_hive_without_pager()
    from models.robustness import live_traffic_run as ltr

    live = [json.loads(l) for l in Path(args.live_jsonl).read_text(
        encoding="utf-8").splitlines() if l.strip()]
    front_end = ltr.arm_front_end()
    pipe, engine, extractor = ltr.build_pipeline()
    sink: list = []
    ltr.tap_predictions(engine, sink)
    assert not os.environ.get("ZT_ALERT_WEBHOOK_URL"), "pager must be cleared"

    captures, diffs = [], []
    for row in live:
        path = Path(args.runs_dir) / row["capture"]
        before = len(sink)
        res = ltr.score_capture(pipe, extractor, sink, path, -1.0)
        preds = sink[before:]
        for k in GATED:
            if res[k] != row[k]:
                diffs.append({"capture": row["capture"], "field": k,
                              "live": row[k], "rescore": res[k]})
        captures.append({
            "capture": row["capture"],
            "n_windows": res["n_windows"],
            "windows": [{"w": i, **{k: _num(p.get(k)) for k in KEEP}}
                        for i, p in enumerate(preds)],
        })

    warm = int(os.environ.get("ZT_WARMUP_EXCLUDE") or 0)
    flat = [(c["capture"], w) for c in captures for w in c["windows"]]
    adjudicated = [(c, w) for c, w in flat if w["w"] >= warm]
    per_trace_fp = [(c, w) for c, w in adjudicated if w["is_attack"]]
    withheld = [(c, w) for c, w in flat
                if w["w"] < warm and w.get("withheld_is_attack")]
    raw_non_benign = [(c, w) for c, w in flat if w["class_name"] != "NO_ATTACK"]
    consensus = [(c, w) for c, w in flat
                 if w["window_alert"] or w.get("long_window_alert")]
    stats = pipe.get_device_stats(ltr.DEVICE_ID)

    gate = {"verdict": "PASS" if not diffs else "FAIL",
            "compared_fields": list(GATED), "captures_compared": len(live),
            "diffs": diffs}
    report = {
        "study": "P5 — per-window arrays, re-served through the deployed path",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "why": ("the live JSON and JSONL keep per-capture reductions only; "
                "live_traffic_run strips every '_' key from both"),
        "pager": "CLEARED in this process — a re-score must not page anyone",
        "serving_order": [r["capture"] for r in live],
        "front_end": {k: front_end[k] for k in ("model_version", "model_path",
                                                "feature_version", "gain")},
        "warmup_exclude_windows": warm,
        "faithfulness_gate": gate,
        "per_trace": {
            "windows_served": len(flat),
            "windows_adjudicated": len(adjudicated),
            "windows_blinded": len(flat) - len(adjudicated),
            "adjudicated_false_positives": len(per_trace_fp),
            "adjudicated_fp_rows": [{"capture": c, **w} for c, w in per_trace_fp],
            "withheld_detections": len(withheld),
            "withheld_rows": [{"capture": c, **w} for c, w in withheld],
            "raw_non_NO_ATTACK_windows_any_verdict": [
                {"capture": c, **w} for c, w in raw_non_benign],
        },
        "consensus_10_3": {
            "window_alert_windows": len(consensus),
            "rows": [{"capture": c, **w} for c, w in consensus],
        },
        "pipeline_counters_in_this_process": {
            k: stats.get(k) for k in ("processed", "attacks", "warmup_blinded",
                                       "warmup_suppressed_detections",
                                       "warmup_alert_tripped", "window_alerts",
                                       "alerts_withheld", "quarantined")},
        "captures": captures,
    }
    Path(args.out).write_text(json.dumps(report, indent=1, default=str),
                              encoding="utf-8")
    print(f"[p5-per-window] gate {gate['verdict']} over {len(live)} captures; "
          f"diffs {len(diffs)}")
    print(f"[p5-per-window] served {len(flat)} adjudicated {len(adjudicated)} "
          f"FP {len(per_trace_fp)} withheld {len(withheld)} "
          f"raw non-NO_ATTACK {len(raw_non_benign)} consensus {len(consensus)}")
    for c, w in raw_non_benign:
        print(f"[p5-per-window]   {c} w{w['w']} {w['class_name']} "
              f"conf {w['confidence']} margin {w['margin']} decision "
              f"{w['decision']} withheld_is_attack {w.get('withheld_is_attack')}")
    return 0 if gate["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
