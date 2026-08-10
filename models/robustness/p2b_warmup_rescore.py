"""P2b — re-score the 94 REAL captures through the BUILT warm-up exclusion.

THIS IS A FAITHFULNESS CHECK ON THE IMPLEMENTATION, NOT A NEW STATISTICAL TEST
==============================================================================
P2 already measured C1: ``b = 12``, ``a = 0``, exact McNemar ``p = 0.000488``
against a bar of ``b >= 7`` fixed in ``P2_PLAN.md`` (``3aab6fd``) before the
first new capture existed. Nothing here re-tests it and nothing here produces a
p-value. The single question is:

    **does the flag, as built, reproduce C1 exactly?**

If it does not, I built something other than C1 and the correct response is to
**fix the code, not to report a new number** (``P2B_PLAN.md`` §10).

A COUNT MATCH IS NOT ACCEPTED AS A PASS
---------------------------------------
"2 survivors" could coincide; the identity of the rows cannot. The gate checks
all four of:

1. flag OFF over the 94 -> **14 FP / 2914 windows** (the committed P2 figure);
2. flag ON -> **2 FP / 2726 adjudicated windows**;
3. the **12 withheld** would-have-been-FPs are *identically* P2's set: every one
   at ``w = 0``, every one class **DPA**;
4. the **2 survivors** are exactly ``run186`` w29 and ``run49`` w16 — both
   FAULT, both mid-capture, neither reachable by any warm-up rule.

WHY IT REFUSES n != 2
---------------------
C1 was selected **and** tested on this same 94-capture corpus. Re-reporting C1
as pre-registered is legitimate; scoring a *variant* on the corpus that already
picked the winner is post-hoc selection, and its number would be meaningless.
So this script scores the pre-registered count and refuses anything else
(``P2B_PLAN.md`` §2). A variant may be BUILT; its benefit needs a fresh capture
campaign to MEASURE.

PROVENANCE
----------
**REAL** silicon, **BENIGN ONLY**, ONE board (Nexys A7-50T, JTAG
``210292B578F2A``), the 94 admissible captures in ``vlsi/reports/p2_fp_runs/``
(untracked, large). Never pooled with SYNTHETIC or HYBRID. The band is never
armed, no bar or threshold is tuned, and **NOTHING IS PROMOTED**.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

P2_RUNS = REPO / "vlsi" / "reports" / "p2_fp_runs"
OUT = REPO / "models" / "robustness" / "reports" / "p2b_warmup_rescore.json"

#: P2_FP_ACCURACY_RESULT.md §1/§4 — the published C1 result, cited as the target.
P2_COMMITTED = {
    "n_captures": 94,
    "n_windows": 2914,
    "fp_before": 14,
    "fp_after": 2,
    "n_windows_after": 2726,
    "b_removed": 12,
    "withheld_all_at_w0": True,
    "withheld_all_class_DPA": True,
    "survivors": [{"capture": "run186.csv", "w": 29, "class_name": "FAULT"},
                  {"capture": "run49.csv", "w": 16, "class_name": "FAULT"}],
    "source": "P2_FP_ACCURACY_RESULT.md §4 + models/robustness/reports/p2_fp_campaign.json",
}


def serve(paths: list[Path], warmup: int | None) -> dict:
    """Serve every capture through a freshly built LIVE pipeline.

    One pipeline per arm, built explicitly. Two configurations sharing one
    interpreter is the ``@lru_cache(maxsize=1)`` trap that cost §4.8 L3 a run;
    the engine is shared (the flag lives in the pipeline, not the model) but the
    pipeline -- which owns the capture-boundary state -- is not.

    ``begin_capture()`` is called per capture exactly as the production feeder
    calls it (``live_traffic_run.score_capture``), because a re-score that
    signalled boundaries differently from the feeder would validate the wrong
    thing.
    """
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from models.robustness.live_traffic_run import (DEVICE_ID, arm_front_end,
                                                    build_pipeline,
                                                    tap_predictions,
                                                    windows_from_capture)

    front_end = arm_front_end()
    _pipe, engine, extractor = build_pipeline()
    pipe = MonitoringPipeline(inference_engine=engine,
                              feature_extractor=extractor,
                              warmup_exclude=warmup)
    assert pipe._warmup_exclude == warmup, (
        f"the pipeline resolved warmup_exclude={pipe._warmup_exclude!r}, not "
        f"{warmup!r} -- the arm is not the arm it claims to be")
    sink: list = []
    tap_predictions(engine, sink)

    captures = []
    for path in paths:
        traces = windows_from_capture(path)
        before = len(sink)
        pipe.begin_capture(DEVICE_ID)
        for row in traces:
            pipe.process_trace(SimpleNamespace(
                device_id=DEVICE_ID, samples=np.asarray(row, dtype=np.float32)))
        windows = [{
            "w": i,
            "class_name": p["class_name"],
            "confidence": round(float(p["confidence"]), 6),
            "margin": round(float(p["margin"]), 6),
            "is_attack": bool(p["is_attack"]),
            "decision": p["decision"],
            "adjudicated": bool(p.get("adjudicated", True)),
            "withheld_is_attack": bool(p.get("withheld_is_attack", False)),
        } for i, p in enumerate(sink[before:])]
        captures.append({
            "capture": path.name, "n_windows": len(windows),
            "classes": dict(Counter(w["class_name"] for w in windows)),
            "attacks": sum(1 for w in windows if w["is_attack"]),
            "windows": windows,
        })
    return {"captures": captures, "front_end": front_end,
            "stats": pipe.get_device_stats(DEVICE_ID)}


def summarise(arm: dict, label: str) -> dict:
    caps = arm["captures"]
    adjudicated = [w for c in caps for w in c["windows"] if w["adjudicated"]]
    withheld = [dict(w, capture=c["capture"])
                for c in caps for w in c["windows"] if not w["adjudicated"]]
    fp = [{"capture": c["capture"], "w": w["w"], "class_name": w["class_name"],
           "margin": w["margin"], "confidence": w["confidence"]}
          for c in caps for w in c["windows"] if w["is_attack"]]
    withheld_fp = [{"capture": w["capture"], "w": w["w"],
                    "class_name": w["class_name"], "margin": w["margin"],
                    "confidence": w["confidence"]}
                   for w in withheld if w["withheld_is_attack"]]
    return {
        "arm": label,
        "provenance": "REAL silicon, BENIGN ONLY, one board",
        "n_captures": len(caps),
        "n_windows_served": sum(c["n_windows"] for c in caps),
        "n_windows_adjudicated": len(adjudicated),
        "n_windows_withheld": len(withheld),
        "fp_adjudicated": len(fp),
        "fp_rows": fp,
        "withheld_detections": len(withheld_fp),
        "withheld_detection_rows": withheld_fp,
        "runtime_stats": arm["stats"],
    }


def gate(off: dict, on: dict, warmup: int) -> dict:
    """The four identity checks. A count match alone is not a pass."""
    checks = []

    def check(name, ok, expected, got, why=""):
        checks.append({"check": name, "pass": bool(ok), "expected": expected,
                       "got": got, **({"why": why} if why else {})})

    check("OFF reproduces the committed P2 window count",
          off["n_windows_served"] == P2_COMMITTED["n_windows"],
          P2_COMMITTED["n_windows"], off["n_windows_served"])
    check("OFF reproduces the committed P2 false-positive count",
          off["fp_adjudicated"] == P2_COMMITTED["fp_before"],
          P2_COMMITTED["fp_before"], off["fp_adjudicated"])
    check("ON adjudicates 2726 windows (188 withheld)",
          on["n_windows_adjudicated"] == P2_COMMITTED["n_windows_after"],
          P2_COMMITTED["n_windows_after"], on["n_windows_adjudicated"])
    check("ON leaves exactly 2 surviving false positives",
          on["fp_adjudicated"] == P2_COMMITTED["fp_after"],
          P2_COMMITTED["fp_after"], on["fp_adjudicated"])
    check("ON withholds exactly b = 12 would-have-been false positives",
          on["withheld_detections"] == P2_COMMITTED["b_removed"],
          P2_COMMITTED["b_removed"], on["withheld_detections"])

    # IDENTITY, not counts. A count of 2 could coincide; these cannot.
    wh = on["withheld_detection_rows"]
    check("every withheld detection is at w = 0 (P2's mechanism)",
          bool(wh) and all(r["w"] == 0 for r in wh),
          "all w == 0", sorted({r["w"] for r in wh}))
    check("every withheld detection is class DPA (P2's mechanism)",
          bool(wh) and all(r["class_name"] == "DPA" for r in wh),
          "all DPA", sorted({r["class_name"] for r in wh}))
    survivors = sorted((r["capture"], r["w"], r["class_name"])
                       for r in on["fp_rows"])
    expected_survivors = sorted((s["capture"], s["w"], s["class_name"])
                                for s in P2_COMMITTED["survivors"])
    check("the survivors are IDENTICALLY run186 w29 and run49 w16, both FAULT",
          survivors == expected_survivors,
          expected_survivors, survivors,
          "both are mid-capture FAULT windows and no warm-up rule reaches "
          "them -- that is P2's finding, not a limitation of this build")
    # a = 0 is claimed BY CONSTRUCTION in P2_PLAN.md §3.2 (withholding a verdict
    # cannot create one). Asserted here rather than assumed: every surviving FP
    # must already have been an FP in the control arm.
    control_fp = {(r["capture"], r["w"]) for r in off["fp_rows"]}
    added = sorted({(r["capture"], r["w"]) for r in on["fp_rows"]} - control_fp)
    check("a = 0: the exclusion created no NEW false positive",
          not added, [], added,
          "asserted, not assumed -- P2_PLAN.md §3.2 claims a = 0 by construction")
    check("the runtime counters make the blind window visible",
          on["runtime_stats"].get("warmup_blinded") == 188
          and on["runtime_stats"].get("warmup_captures_seen") == 94
          and on["runtime_stats"].get("warmup_suppressed_detections") == 12,
          {"warmup_blinded": 188, "warmup_captures_seen": 94,
           "warmup_suppressed_detections": 12},
          {k: on["runtime_stats"].get(k)
           for k in ("warmup_blinded", "warmup_captures_seen",
                     "warmup_suppressed_detections")})

    ok = all(c["pass"] for c in checks)
    return {
        "verdict": "PASS" if ok else "FAIL",
        "meaning": ("PASS = the flag as built IS C1, reproducing the published "
                    "14 -> 2 exactly. FAIL = something other than C1 was built, "
                    "and the response is to FIX THE CODE, not to report a new "
                    "number (P2B_PLAN.md §10)."),
        "not_a_statistical_test": (
            "No p-value is computed here and none is implied. C1's significance "
            "was established in P2 against a bar fixed before the corpus "
            "existed; this is an implementation check against that result."),
        "warmup_windows": warmup,
        "checks": checks,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=str(P2_RUNS))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--warmup", type=int, default=None,
                    help="leading windows to withhold; ONLY the pre-registered "
                         "C1 value is scoreable on this corpus")
    args = ap.parse_args()

    from core.ai_defense.warmup_exclude import C1_WINDOWS, blind_ms, is_evidenced

    warmup = C1_WINDOWS if args.warmup is None else args.warmup
    if not is_evidenced(warmup):
        print(f"REFUSED: n={warmup} is not the pre-registered C1 value "
              f"({C1_WINDOWS}). C1 was selected AND tested on these same 94 "
              f"captures, so scoring a variant here is post-hoc selection on "
              f"the data that already picked the winner. A variant may be "
              f"BUILT; measuring it needs a FRESH capture campaign "
              f"(P2B_PLAN.md §2).", file=sys.stderr)
        return 2

    # I9: the re-score must reproduce the DEPLOYED configuration, not a
    # reconfigured one. Asserted, not trusted -- and ZT_WARMUP_EXCLUDE too,
    # because an env-armed flag would silently arm the CONTROL arm as well.
    for k in ("ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST", "ZT_WARMUP_EXCLUDE"):
        assert not os.environ.get(k), f"{k} must stay unset for this measurement"

    from models.robustness.p2_fp_campaign import census

    runs_dir = Path(args.runs_dir)
    cen = census(runs_dir)
    paths = [runs_dir / c for c in cen["admissible"]]
    print(f"[p2b] {len(paths)} admissible REAL captures")

    off = summarise(serve(paths, None), "OFF (control, = today's behaviour)")
    print(f"[p2b] OFF: {off['fp_adjudicated']} FP / "
          f"{off['n_windows_served']} windows")
    on = summarise(serve(paths, warmup), f"ON (ZT_WARMUP_EXCLUDE={warmup})")
    print(f"[p2b] ON : {on['fp_adjudicated']} FP / "
          f"{on['n_windows_adjudicated']} adjudicated "
          f"({on['n_windows_withheld']} withheld, "
          f"{on['withheld_detections']} of them would have fired)")

    g = gate(off, on, warmup)
    report = {
        "study": "P2b — implementation faithfulness of the warm-up exclusion",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "plan": "P2B_PLAN.md §8",
        "flag": {"name": "ZT_WARMUP_EXCLUDE", "value_scored": warmup,
                 "default": "UNSET (OFF)",
                 "blind_ms_per_capture": blind_ms(warmup),
                 "promoted": False},
        "provenance": {
            "substrate": "REAL SILICON — Nexys A7-50T, JTAG 210292B578F2A, ONE "
                         "board. BENIGN ONLY.",
            "scope": "ADDITIONAL — no committed number recomputed; never pooled "
                     "with SYNTHETIC or HYBRID.",
            "corpus_dir": str(runs_dir.relative_to(REPO)),
        },
        "committed_target": P2_COMMITTED,
        "census": {"n_seen": cen["n_seen"], "n_admissible": cen["n_admissible"],
                   "bar": cen["bar"]},
        "arm_off": off,
        "arm_on": on,
        "gate": g,
    }
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[p2b] gate {g['verdict']} — wrote {args.out}")
    for c in g["checks"]:
        if not c["pass"]:
            print(f"[p2b]   FAIL: {c['check']} — expected {c['expected']!r}, "
                  f"got {c['got']!r}")
    return 0 if g["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
