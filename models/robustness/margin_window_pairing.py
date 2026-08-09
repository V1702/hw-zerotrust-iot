"""G2 — pair margin to WINDOW: is the false positive the low-margin window?

THE QUESTION, AND WHY THE COMMITTED ANSWER IS NOT ONE
=====================================================
The standing-goal run reported a correlation: all five live false positives sat
in captures with a depressed ``margin_min`` — run17 **0.0996**, run34 0.4112,
run15 0.8167, run38 0.8956, run27 0.9031 — while ``margin_median`` was
0.999996–0.999999 everywhere. But ``live_traffic_windows.jsonl`` retained
per-capture **reductions only**, and three low-margin captures (run36, run01,
run24) had **no** FP. So the committed claim is a **capture-granularity
correlation, explicitly not a per-window proof** (`LIVE_TRAFFIC_RESULT.md` §4).

This script answers it at window granularity by **re-scoring the 25 committed
capture CSVs offline** — no board, no human press, no retraining — through the
same LIVE objects, with the same registry-rung front-end, and **persisting the
per-window arrays** rather than their reductions. That last part is the harness
lesson the live run wrote down; this is where it gets applied.

Two questions, and a NO to either is as publishable as a YES:

* **Q1 — pairing.** Is the FP window *itself* the low-margin window, or does a
  capture merely contain both, independently?
* **Q2 — reach.** Would the deployed band ``(0.0, 0.20)`` have landed on the
  windows that went wrong? This is arithmetic on recorded margins; **no band is
  re-tuned and no threshold is changed** (I5).

THE FAITHFULNESS GATE COMES FIRST
---------------------------------
A re-score that does not reproduce what was served cannot answer either
question. Before any analysis this script requires an exact match against
``live_traffic_windows.jsonl``: per-capture class counts, decisions, attack
count, and ``margin_min``/``margin_median`` to the committed 6 decimal places.
TFLite float32 is deterministic, so exact is the expectation — a mismatch is a
**finding to report**, not something to smooth over, and it stops the analysis.

PROVENANCE AND SCOPE
--------------------
REAL silicon, benign only, ONE board (``210292B578F2A``). **ADDITIONAL**: no
committed number is recomputed, ``CANONICAL_SIX`` is untouched, nothing is
pooled. The band is **never armed** here — the re-score runs in the deployed
configuration (band UNSET), exactly as the live run did, and every band
statement below is arithmetic on the recorded margins. NOTHING IS PROMOTED.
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

OUT = REPO / "models" / "robustness" / "reports" / "margin_window_pairing.json"
JSONL = REPO / "models" / "robustness" / "reports" / "live_traffic_windows.jsonl"

#: The DEPLOYED band, quoted from `PROMOTION_DECISION.md` — never chosen here.
BAND_CONF_LO, BAND_MARGIN_LO = 0.0, 0.20

#: Committed by the standing-goal run. CITED as the faithfulness target; the
#: point of the gate is that this script must reproduce them, not restate them.
COMMITTED = {
    "n_windows": 775, "n_captures": 25,
    "classes": {"NO_ATTACK": 770, "FAULT": 4, "DPA": 1},
    "decisions": {"allow": 770, "block": 5},
    "fp_captures": ["run15.csv", "run17.csv", "run27.csv", "run34.csv", "run38.csv"],
    "source": "LIVE_TRAFFIC_RESULT.md §4 + models/robustness/reports/"
              "live_traffic_windows.jsonl",
}


def load_committed_jsonl() -> dict:
    rows = {}
    with open(JSONL, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                r = json.loads(line)
                rows[r["capture"]] = r
    return rows


# --------------------------------------------------------------------------- #
# the re-score
# --------------------------------------------------------------------------- #
def rescore() -> tuple[list[dict], dict]:
    """Serve every window of the 25 committed captures and keep the ARRAYS."""
    from models.robustness.live_traffic_run import (
        DEVICE_ID, RUNS, arm_front_end, build_pipeline, tap_predictions,
        windows_from_capture)

    front_end = arm_front_end()
    pipe, engine, _extractor = build_pipeline()
    sink: list = []
    tap_predictions(engine, sink)

    captures: list[dict] = []
    for path in sorted(RUNS.glob("run*.csv")):
        traces = windows_from_capture(path)
        before = len(sink)
        for row in traces:
            pipe.process_trace(SimpleNamespace(
                device_id=DEVICE_ID, samples=np.asarray(row, dtype=np.float32)))
        preds = sink[before:]
        windows = [{
            "w": i,
            "class_name": p["class_name"],
            "confidence": round(float(p["confidence"]), 6),
            "margin": round(float(p["margin"]), 6),
            "is_attack": bool(p["is_attack"]),
            "decision": p["decision"],
        } for i, p in enumerate(preds)]
        margins = [w["margin"] for w in windows]
        captures.append({
            "capture": path.name,
            "n_windows": len(windows),
            "classes": dict(Counter(w["class_name"] for w in windows)),
            "decisions": dict(Counter(w["decision"] for w in windows)),
            "attacks": sum(1 for w in windows if w["is_attack"]),
            "margin_min": round(min(margins), 6),
            "margin_median": round(float(np.median(margins)), 6),
            "windows": windows,          # THE ARRAY — the whole point of G2
        })
    return captures, front_end


# --------------------------------------------------------------------------- #
# gate: does the re-score reproduce what was SERVED?
# --------------------------------------------------------------------------- #
def faithfulness(captures: list[dict], committed: dict) -> dict:
    """Exact agreement with `live_traffic_windows.jsonl`, per capture.

    Compared: window count, class counts, decision counts, attack count, and
    ``margin_min``/``margin_median`` at the committed 6 dp. Anything else would
    let a re-score that changed the verdicts pass on a summary statistic.
    """
    diffs: list[dict] = []
    for c in captures:
        ref = committed.get(c["capture"])
        if ref is None:
            diffs.append({"capture": c["capture"], "field": "missing_in_jsonl"})
            continue
        for field in ("n_windows", "classes", "decisions", "attacks",
                      "margin_min", "margin_median"):
            if c[field] != ref[field]:
                diffs.append({"capture": c["capture"], "field": field,
                              "rescored": c[field], "committed": ref[field]})
    n_windows = sum(c["n_windows"] for c in captures)
    classes = Counter()
    decisions = Counter()
    for c in captures:
        classes.update(c["classes"])
        decisions.update(c["decisions"])
    agg_ok = (n_windows == COMMITTED["n_windows"]
              and dict(classes) == COMMITTED["classes"]
              and dict(decisions) == COMMITTED["decisions"])
    return {
        "per_capture_diffs": diffs,
        "n_captures": len(captures),
        "n_windows": n_windows,
        "classes": dict(classes),
        "decisions": dict(decisions),
        "aggregate_matches_committed": bool(agg_ok),
        "gate": "PASS" if not diffs and agg_ok else "FAIL",
        "meaning": "PASS = the offline re-score reproduces the served verdicts "
                   "exactly, so the per-window arrays below describe what the "
                   "live gateway actually did. FAIL = the analysis is invalid "
                   "and is not attempted.",
    }


# --------------------------------------------------------------------------- #
# Q1 — pairing, and Q2 — band reach
# --------------------------------------------------------------------------- #
def pairing(captures: list[dict]) -> dict:
    """Q1: is the FP window itself the low-margin window of its capture?"""
    rows = []
    for c in captures:
        ws = c["windows"]
        order = sorted(range(len(ws)), key=lambda i: ws[i]["margin"])
        rank = {i: r for r, i in enumerate(order)}          # 0 = lowest margin
        for w in ws:
            if w["is_attack"]:
                rows.append({
                    "capture": c["capture"], "window": w["w"],
                    "class_name": w["class_name"],
                    "confidence": w["confidence"], "margin": w["margin"],
                    "margin_rank_in_capture": rank[w["w"]],
                    "n_windows": c["n_windows"],
                    "is_capture_min": rank[w["w"]] == 0,
                    "capture_margin_min": c["margin_min"],
                    "capture_margin_median": c["margin_median"],
                })
    n = len(rows)
    n_min = sum(1 for r in rows if r["is_capture_min"])
    return {
        "fp_windows": rows,
        "n_fp": n,
        "n_fp_that_are_their_capture_margin_min": n_min,
        "verdict": ("PAIRED — every FP window IS the lowest-margin window of its "
                    "own capture" if n and n_min == n else
                    f"PARTIAL — {n_min} of {n} FP windows are their capture's "
                    f"margin minimum" if n_min else
                    "NOT PAIRED — no FP window is its capture's margin minimum"),
    }


def exactness(captures: list[dict]) -> dict:
    """How surprising is the pairing? Exact combinatorics, no test machinery.

    Both numbers are closed-form under an explicit null, and both are stated
    with what they do NOT establish: n=5 positives, one board, benign traffic,
    and a correlation is not a mechanism.
    """
    from math import comb

    n_fp = sum(1 for c in captures for w in c["windows"] if w["is_attack"])
    sizes = [c["n_windows"] for c in captures
             if any(w["is_attack"] for w in c["windows"])]
    p_all_min = 1.0
    for s in sizes:
        p_all_min *= 1.0 / s

    # Rank of each FP capture's margin_min among all 25 captures.
    order = sorted(captures, key=lambda c: c["margin_min"])
    fp_ranks = [i for i, c in enumerate(order)
                if any(w["is_attack"] for w in c["windows"])]
    lowest_k = fp_ranks == list(range(len(fp_ranks)))
    p_lowest_k = 1.0 / comb(len(captures), len(fp_ranks)) if lowest_k else None

    return {
        "n_fp": n_fp,
        "p_all_fp_are_capture_min": p_all_min,
        "p_all_fp_are_capture_min_note":
            "null = the FP window is uniform over its capture's windows; "
            f"product of 1/n over the {len(sizes)} FP captures",
        "fp_capture_margin_min_ranks": fp_ranks,
        "fp_captures_occupy_the_lowest_ranks": bool(lowest_k),
        "p_lowest_k_by_chance": p_lowest_k,
        "p_lowest_k_note":
            "null = the FP captures are a uniform 5-subset of the 25; "
            "1/C(25,5). Reported because the live run recorded the WEAKER claim "
            "that three low-margin captures had no FP — they are the 6th, 7th "
            "and 8th lowest, strictly above all five.",
        "what_this_does_NOT_establish":
            "a mechanism, a rate, or anything about attacked traffic. n=5 "
            "positives on ONE board, benign only, and the depressed margin may "
            "be a consequence of the misclassification rather than a cause.",
    }


def band_reach(captures: list[dict]) -> dict:
    """Q2: would the deployed band have landed on the windows that went wrong?

    Two quantities, and conflating them is the trap:

    * ``in_band_by_margin`` — windows whose margin is below 0.20, i.e. what the
      band would catch **if it could see them**.
    * ``quarantined_as_deployed`` — what ``decide()`` actually routes, which is
      0 for any attack-predicted window because ``is_attack`` short-circuits
      **before** the band (`LIVE_TRAFFIC_RESULT.md` §4). The band cannot soften
      an attack verdict, so it cannot reach an FP at all.

    Nothing here arms a band or changes a threshold (I5).
    """
    tp = fp_in = fn_in = tn = 0        # 2x2 over (is_attack) x (margin < bound)
    in_band_rows = []
    all_margins = []
    for c in captures:
        for w in c["windows"]:
            all_margins.append(w["margin"])
            below = w["margin"] < BAND_MARGIN_LO
            if below:
                in_band_rows.append({"capture": c["capture"], "window": w["w"],
                                     "margin": w["margin"],
                                     "class_name": w["class_name"],
                                     "is_attack": w["is_attack"],
                                     "decision": w["decision"]})
            if w["is_attack"] and below:
                tp += 1
            elif w["is_attack"]:
                fn_in += 1
            elif below:
                fp_in += 1
            else:
                tn += 1
    m = np.asarray(all_margins, dtype=float)
    quarantined = sum(1 for c in captures for w in c["windows"]
                      if w["decision"] == "quarantine")
    return {
        "band": f"{BAND_CONF_LO}:{BAND_MARGIN_LO} (the DEPLOYED band, quoted — "
                f"not tuned here)",
        "n_windows": int(m.size),
        "margin_distribution": {
            "min": round(float(m.min()), 6), "p01": round(float(np.percentile(m, 1)), 6),
            "p05": round(float(np.percentile(m, 5)), 6),
            "median": round(float(np.median(m)), 6), "max": round(float(m.max()), 6),
        },
        "table_is_attack_x_margin_below_bound": {
            "attack_and_below": tp, "attack_and_above": fn_in,
            "benign_and_below": fp_in, "benign_and_above": tn,
        },
        "in_band_by_margin": in_band_rows,
        "quarantined_as_deployed": quarantined,
        "why_they_differ": "decide() short-circuits on is_attack BEFORE the "
                           "band, so an attack-predicted window is a hard block "
                           "and can never be quarantined. in_band_by_margin is "
                           "what the band WOULD see; quarantined_as_deployed is "
                           "what it actually routes.",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    for k in ("ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST"):
        assert not os.environ.get(k), (
            f"{k} must stay unset — the re-score must reproduce the DEPLOYED "
            f"configuration the live run served, not a reconfigured one")

    committed = load_committed_jsonl()
    captures, front_end = rescore()
    gate = faithfulness(captures, committed)

    report = {
        "study": "G2 — pair margin to window: is the FP the low-margin window?",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "closes": "LIVE_TRAFFIC_RESULT.md §4 — the low-margin/FP correlation was "
                  "capture-granularity only",
        "provenance": {
            "substrate": "REAL SILICON — Nexys A7-50T, JTAG 210292B578F2A, ONE "
                         "board. BENIGN ONLY.",
            "mode": "OFFLINE RE-SCORE of the 25 committed capture CSVs. No board, "
                    "no human press, no retraining.",
            "scope": "ADDITIONAL — recomputes no committed number, pools with "
                     "nothing, CANONICAL_SIX untouched.",
        },
        "front_end": front_end,
        "committed_reference": COMMITTED,
        "faithfulness_gate": gate,
        "captures": captures,
    }

    if gate["gate"] != "PASS":
        report["verdict"] = ("GATE FAILED — the re-score does not reproduce the "
                             "served verdicts; the pairing analysis is NOT "
                             "attempted. See faithfulness_gate.per_capture_diffs.")
        print(report["verdict"])
    else:
        report["pairing"] = pairing(captures)
        report["exactness"] = exactness(captures)
        report["band_reach"] = band_reach(captures)
        report["verdict"] = report["pairing"]["verdict"]
        print(f"faithfulness: {gate['gate']}  ({gate['n_windows']} windows, "
              f"{gate['classes']})")
        print(f"pairing     : {report['pairing']['verdict']}")
        print(f"band reach  : {report['band_reach']['table_is_attack_x_margin_below_bound']}"
              f"  quarantined_as_deployed="
              f"{report['band_reach']['quarantined_as_deployed']}")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str)
    print(f"  -> {args.out}")
    return 0 if gate["gate"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
