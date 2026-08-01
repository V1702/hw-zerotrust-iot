"""FUTURE_WORK §4 T2 gate — the SHIPPED triage code reproduces Step 0's rates.

READ-ONLY. Trains nothing, writes no model artifact, edits no generator.

Step 0 (`triage_queue_rate.py`) measured the queue rate with a local `triage()`
helper written inside the probe script. T1/T2 then put that decision into the
live path (`core.ai_defense.triage_band.decide` + `InferenceEngine`). This
script closes the loop: it rebuilds Step 0's cohorts by IMPORTING that script
(so the generators, seeds and pool weights are literally the same objects, not a
copy that could drift) and re-derives the rates through the **deployed**
functions. If the shipped code disagrees with the measurement the band was
chosen from, the band is not what was measured.

TWO WINDOW SEMANTICS, AND THEY ARE NOT THE SAME NUMBER
------------------------------------------------------
Step 0's `window_rate()` reshapes the mask into NON-OVERLAPPING blocks of 10 and
asks what fraction of blocks contain >= 3 — a *tumbling* window, one decision
per 10 traces. The deployed `InferenceEngine._update_window` is a `deque` of
maxlen 10 evaluated on EVERY inference — a *sliding* window, one decision per
trace. Both are computed and reported: the tumbling column is the
apples-to-apples comparison against §1.1, the sliding column is what the fielded
engine would actually raise. Neither is adjusted to match the other.

MEASURED, and it corrects an intuition worth recording: sliding is **not**
uniformly higher. The reasoning "a burst of 3 keeps the deque hot for 10
inferences, so sliding >= tumbling" only holds when quarantine events CLUSTER.
These cohorts are i.i.d. draws, not a temporal campaign, so events do not
cluster, and the deque's cold start (the first 9 inferences cannot reach a
threshold of 3 from an empty window) pulls sliding slightly *below* tumbling —
0.0047 vs 0.0067 on `benign_mixture`, 0.4629 vs 0.4804 on `markov_glitch`. On a
real board, where an attack campaign IS temporally clustered, the ordering can
invert. Neither column should be quoted as "the" window rate without saying
which semantics and on what kind of traffic.

All cohorts here are SYNTHETIC.
"""
from __future__ import annotations

import json
import sys
from collections import deque
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# Import Step 0 itself: same generators, same seeds, same pool weights.
from models.robustness.triage_queue_rate import (  # noqa: E402
    CONF_THRESHOLD, MODEL, build_cohorts, clopper_pearson, score,
)
from models.robustness.evaluate_ood import Predictor  # noqa: E402
from core.ai_defense.triage_band import (  # noqa: E402  <- the DEPLOYED code
    QUARANTINE, decide, parse_triage_band,
)

OUT = REPO / "vlsi" / "reports" / "triage_band_verify.json"

#: The operating point Step 0 recommends (margin-only, m < 0.20).
BAND = "0.0:0.20"

#: Deployed consensus, ZT_WINDOW_ALERT=10:3.
WIN_SIZE, WIN_THRESH = 10, 3

#: §1.1 / §1.2 of TRIAGE_DASHBOARD_PLAN.md, at m<0.20. What this script must
#: reproduce. Copied from the plan; never edited to match a result.
PUBLISHED = {
    "benign_plain":        {"trace": 0.0000},
    "benign_mixture":      {"trace": 0.0433, "window_tumbling": 0.0067},
    "benign_vripple_s0.5": {"trace": 0.0073},
    "benign_vripple_s1.0": {"trace": 0.0776},
    "markov_glitch":       {"trace": 0.249},
    "thermal_ramp":        {"trace": 0.057},
    "amcpa_d0.10":         {"trace": 0.000},
    "amcpa_d0.05":         {"trace": 0.001},
}


def tumbling_rate(mask: np.ndarray, size=WIN_SIZE, thresh=WIN_THRESH) -> float:
    """Step 0's semantics: non-overlapping blocks."""
    n = (len(mask) // size) * size
    if n == 0:
        return float("nan")
    w = mask[:n].reshape(-1, size).sum(axis=1)
    return float((w >= thresh).mean())


def sliding_rate(mask: np.ndarray, size=WIN_SIZE, thresh=WIN_THRESH) -> float:
    """The deployed semantics, byte-for-byte: the engine's own deque update."""
    window: deque[bool] = deque(maxlen=size)
    fired = 0
    for flag in mask:
        window.append(bool(flag))
        if sum(window) >= thresh:
            fired += 1
    return fired / len(mask) if len(mask) else float("nan")


def main() -> int:
    band = parse_triage_band(BAND)
    pred = Predictor(MODEL)
    cohorts = build_cohorts()

    rows, diffs = {}, []
    for name, F in sorted(cohorts.items()):
        s = score(pred, F)
        n = len(s["p1"])
        is_attack = (s["cls"] != 0) & (s["p1"] >= CONF_THRESHOLD)

        # The deployed decision function, called per trace exactly as
        # _build_prediction calls it.
        decisions = np.array([
            decide(bool(a), float(c), float(m), band)
            for a, c, m in zip(is_attack, s["p1"], s["margin"])])
        quarantined = decisions == QUARANTINE

        k = int(quarantined.sum())
        lo, hi = clopper_pearson(k, n)
        row = {
            "n": n,
            "trace_quarantine_rate": round(k / n, 5),
            "ci95": [round(lo, 5), round(hi, 5)],
            "window_tumbling_10_3": round(tumbling_rate(quarantined), 5),
            "window_sliding_10_3": round(sliding_rate(quarantined), 5),
            "block_rate": round(float((decisions == "block").mean()), 5),
            "allow_rate": round(float((decisions == "allow").mean()), 5),
        }

        # Gate: published trace rate must sit inside the exact binomial CI.
        want = PUBLISHED.get(name, {})
        if "trace" in want:
            inside = lo <= want["trace"] <= hi
            row["published_trace_rate"] = want["trace"]
            row["reproduces_published"] = bool(inside)
            if not inside:
                diffs.append(
                    f"{name}: published {want['trace']} outside CI "
                    f"[{lo:.5f}, {hi:.5f}] (measured {k / n:.5f})")
        if "window_tumbling" in want:
            got = row["window_tumbling_10_3"]
            row["published_window_tumbling"] = want["window_tumbling"]
            # A window rate over n/10 blocks is a coarse statistic; compare on
            # the count of firing blocks with its own CI rather than exactly.
            nb = len(np.asarray(quarantined)) // WIN_SIZE
            kb = int(round(got * nb))
            wlo, whi = clopper_pearson(kb, nb)
            row["window_tumbling_ci95"] = [round(wlo, 5), round(whi, 5)]
            row["reproduces_published_window"] = bool(
                wlo <= want["window_tumbling"] <= whi)
            if not row["reproduces_published_window"]:
                diffs.append(
                    f"{name}: published window {want['window_tumbling']} "
                    f"outside CI [{wlo:.5f}, {whi:.5f}] (measured {got})")
        rows[name] = row

    verdict = {
        "harness_status": "PASS" if not diffs else "FAIL",
        "band": BAND,
        "window_alert": f"{WIN_SIZE}:{WIN_THRESH}",
        "model": MODEL,
        "data_provenance": "SYNTHETIC",
        "read_only": "no training, no model artifact written, no generator edited",
        "decision_source": "core.ai_defense.triage_band.decide (the deployed function)",
        "window_semantics_note": (
            "window_tumbling_10_3 uses Step 0's non-overlapping blocks and is "
            "what §1.1 published; window_sliding_10_3 uses the deployed "
            "InferenceEngine deque, one decision per inference. MEASURED: "
            "sliding is slightly LOWER here, not higher — these cohorts are "
            "i.i.d. draws so quarantine events do not cluster, and the deque's "
            "cold start cannot fire in the first 9 inferences. On temporally "
            "clustered real traffic the ordering can invert. Neither number was "
            "adjusted to match the other."),
        "diffs": diffs,
        "cohorts": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(verdict, indent=2), encoding="utf-8")

    hdr = f"{'cohort':>26}{'n':>7}{'trace':>9}{'pub':>9}{'tumb':>9}{'slide':>9}"
    print(hdr)
    print("-" * len(hdr))
    for name, r in rows.items():
        pub = r.get("published_trace_rate")
        print(f"{name:>26}{r['n']:>7}{r['trace_quarantine_rate']:>9.4f}"
              f"{(f'{pub:.4f}' if pub is not None else '-'):>9}"
              f"{r['window_tumbling_10_3']:>9.4f}{r['window_sliding_10_3']:>9.4f}")
    print()
    print("TRIAGE BAND VERIFY " + ("PASS — shipped code reproduces Step 0."
                                   if not diffs else f"FAIL — {diffs}"))
    print(f"result written to {OUT}")
    return 0 if not diffs else 1


if __name__ == "__main__":
    sys.exit(main())
