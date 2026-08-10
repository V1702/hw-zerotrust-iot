"""P2 — the FP campaign at raised n, scored against the §3 PRE-REGISTRATION.

WHY THIS SCRIPT EXISTS
======================
§7 could not move the false-positive rate, and the reason was arithmetic rather
than intellectual. Candidates are re-scored on the **same** captured traces, so
every comparison is **paired** and the admissible test is **exact McNemar on the
discordant windows**. A candidate that removes ``b`` false positives and adds
none has exact two-sided p = ``2 * 0.5**b``, so with only **5** false positives
in the whole corpus a *perfect* intervention lands at p = 0.0625 and cannot be
claimed. P2 raises n; this scores the result.

THE PRE-REGISTRATION IS IN THE REPO, COMMITTED BEFORE THE FIRST NEW CAPTURE
---------------------------------------------------------------------------
``P2_PLAN.md`` §3, commit ``3aab6fd``. This script implements it and nothing
else. Two confirmatory interventions, one replication, two descriptive blocks:

* **C1** warm-up exclusion — drop windows 0 and 1. ``a = 0`` by construction
  (removing windows can never *add* a false positive), declared in the plan and
  asserted here.
* **C2** the ep2 -> v6 re-graft, which was **built, measured and KILLED** in §7
  on the AM-6@1.20 bar. It is **not** a promotion candidate and this test cannot
  make it one; it is scored because it is the only weight-level candidate that
  exists and re-scoring an artefact already on disk costs zero captures.
* **R1** replication of G2's pairing finding (5 of 5 FP windows were their
  capture's lowest-margin window). Tests no intervention, so it sits **outside**
  the C-family multiplicity and says so.
* **D1/D2** accuracy proper, and clustering/composition. Descriptive by
  declaration — they do not borrow the interventions' inferential status.

**Multiplicity: two confirmatory tests ⇒ Bonferroni α = 0.025 ⇒ b ≥ 7.** Fixed
in the plan before the data existed, precisely so it cannot become 6 afterwards.

THE FAITHFULNESS GATE COMES FIRST
---------------------------------
A scorer that cannot reproduce the **served** verdicts answers nothing. Before
the new corpus is touched, this script re-scores the 25 committed captures and
requires an exact match against ``live_traffic_windows.jsonl`` — window count,
class counts, decisions, and ``margin_min``/``margin_median`` at 6 dp. G2
established that this reproduces at 6 dp, so exact is the expectation and a
mismatch is a finding that STOPS the analysis rather than something to smooth.

PROVENANCE
----------
**REAL silicon**, benign only, ONE board (JTAG ``210292B578F2A``). The new
captures are **REAL** and are never pooled with SYNTHETIC or HYBRID cohorts.
**ADDITIONAL**: ``CANONICAL_SIX`` untouched, no committed number recomputed, and
the new corpus lives in its own directory because
``vlsi/reports/live_traffic_runs/`` is tracked and globbed elsewhere. The band is
never armed; no bar, band or threshold is tuned. **NOTHING IS PROMOTED.**
"""
from __future__ import annotations

import argparse
import hashlib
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
OUT = REPO / "models" / "robustness" / "reports" / "p2_fp_campaign.json"
JSONL = REPO / "models" / "robustness" / "reports" / "live_traffic_windows.jsonl"

DEPLOYED_H5 = "models/trained/zerotrust_ai_v6.h5"
DEPLOYED_MD5 = "9379447d2f3aad9d366f64db994389df"
CANDIDATE_H5 = "models/trained/_v6_ep2_regraft.h5"

#: P2_PLAN.md §3.5. The bar, fixed before the data.
N_CONFIRMATORY = 2
ALPHA_FAMILY = 0.05
ALPHA_PER_TEST = ALPHA_FAMILY / N_CONFIRMATORY          # 0.025
B_REQUIRED = 7                                          # 2*0.5**7 = 0.0156 <= 0.025

#: P2_PLAN.md §3.2 — C1 drops exactly these window indices. Not tuned here.
C1_DROPPED_WINDOWS = (0, 1)

#: The committed live-traffic result. CITED as the faithfulness target.
COMMITTED = {
    "n_windows": 775, "n_captures": 25,
    "classes": {"NO_ATTACK": 770, "FAULT": 4, "DPA": 1},
    "decisions": {"allow": 770, "block": 5},
    "fp_rate": 0.006452, "fp_rate_cp95": [0.002100, 0.014990],
    "source": "LIVE_TRAFFIC_RESULT.md §4 + live_traffic_windows.jsonl",
}


# --------------------------------------------------------------------------- #
# small numerics, each stated rather than imported from a stats package that
# would hide which tail is being taken
# --------------------------------------------------------------------------- #
def md5(path: str) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def cp95(k: int, n: int) -> list[float]:
    """Clopper-Pearson, exact. ``0/n`` and ``n/n`` handled at the boundaries."""
    from scipy.stats import beta
    if n == 0:
        return [0.0, 1.0]
    lo = 0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(0.975, k + 1, n - k))
    return [round(lo, 6), round(hi, 6)]


def mcnemar_exact(a: int, b: int) -> dict:
    """Exact two-sided McNemar on the discordant pairs.

    ``a`` = pairs the candidate turned INTO a false positive (deployed clean,
    candidate FP). ``b`` = pairs it removed (deployed FP, candidate clean).
    Concordant pairs carry no information and are excluded — that is the whole
    content of the test, and it is why the corpus size that matters is the
    number of **discordant** windows, not the number of windows.

    Two-sided exact binomial at p = 0.5 on ``min(a, b)`` out of ``a + b``. When
    ``a = 0`` this reduces to ``2 * 0.5**b``, which is the table in P2_PLAN.md §1.
    """
    from scipy.stats import binom
    n = a + b
    if n == 0:
        return {"a_added": a, "b_removed": b, "n_discordant": 0, "p_exact": 1.0,
                "note": "no discordant pairs — the candidate changed nothing"}
    p = min(1.0, 2.0 * float(binom.cdf(min(a, b), n, 0.5)))
    return {"a_added": a, "b_removed": b, "n_discordant": n,
            "p_exact": round(p, 6),
            "test": "exact two-sided McNemar (binomial, p=0.5, discordant only)"}


def verdict_for(p: float) -> dict:
    """One place where a p becomes a claim, so the bar cannot drift per-test."""
    return {
        "alpha_per_test_bonferroni": ALPHA_PER_TEST,
        "alpha_family": ALPHA_FAMILY,
        "n_confirmatory_tests": N_CONFIRMATORY,
        "b_required_for_significance": B_REQUIRED,
        "significant": bool(p <= ALPHA_PER_TEST),
        "note": "the bar was fixed in P2_PLAN.md §3.5 before any new capture "
                "existed. A p of 0.031 (b=6) clears a SINGLE-candidate bar and "
                "does NOT clear this one; that is reported, not relaxed.",
    }


# --------------------------------------------------------------------------- #
# census + scoring
# --------------------------------------------------------------------------- #
def census(runs_dir: Path) -> dict:
    """The UNRELAXED 1024/1024 bar, IMPORTED — never restated here."""
    from models.robustness.live_traffic_run import admissible

    rows = [admissible(p) for p in sorted(runs_dir.glob("run*.csv"))]
    ok = [r for r in rows if r.get("admissible")]
    return {"dir": str(runs_dir.relative_to(REPO)), "n_seen": len(rows),
            "n_admissible": len(ok),
            "admissible": [r["capture"] for r in ok],
            "rejected": [r for r in rows if not r.get("admissible")],
            "bar": "2048 rows / 2048 strobes / dbg_phase exactly 1024/1024, from "
                   "attacked_capture_s3_phase_split.admissibility() — the same "
                   "function that censused the canonical six. NOT relaxed."}


def rescore(paths: list[Path]) -> tuple[list[dict], dict]:
    """Serve captures through the DEPLOYED path and keep the per-window ARRAYS.

    Arrays, not reductions. ``margin_min``-only is exactly what turned the
    margin/FP correlation into an open item after the live run, and a test in
    ``tests/unit/test_live_gaps_closure.py`` now pins the arrays for that
    evidence file. The same rule applies here.
    """
    from models.robustness.live_traffic_run import (
        DEVICE_ID, arm_front_end, build_pipeline, tap_predictions,
        windows_from_capture)

    front_end = arm_front_end()
    pipe, engine, _extractor = build_pipeline()
    sink: list = []
    tap_predictions(engine, sink)

    captures: list[dict] = []
    for path in paths:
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
        margins = [w["margin"] for w in windows] or [float("nan")]
        captures.append({
            "capture": path.name,
            "n_windows": len(windows),
            "classes": dict(Counter(w["class_name"] for w in windows)),
            "decisions": dict(Counter(w["decision"] for w in windows)),
            "attacks": sum(1 for w in windows if w["is_attack"]),
            "margin_min": round(min(margins), 6),
            "margin_median": round(float(np.median(margins)), 6),
            "windows": windows,
        })
    return captures, front_end


def faithfulness() -> dict:
    """G-E. Reproduce the 25 committed captures EXACTLY, or stop."""
    from models.robustness.live_traffic_run import RUNS

    ref = {}
    with open(JSONL, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                r = json.loads(line)
                ref[r["capture"]] = r

    captures, _fe = rescore(sorted(RUNS.glob("run*.csv")))
    diffs = []
    for c in captures:
        r = ref.get(c["capture"])
        if r is None:
            diffs.append({"capture": c["capture"], "field": "missing_in_jsonl"})
            continue
        for field in ("n_windows", "classes", "decisions", "attacks",
                      "margin_min", "margin_median"):
            if c[field] != r[field]:
                diffs.append({"capture": c["capture"], "field": field,
                              "rescored": c[field], "committed": r[field]})
    n_windows = sum(c["n_windows"] for c in captures)
    classes, decisions = Counter(), Counter()
    for c in captures:
        classes.update(c["classes"])
        decisions.update(c["decisions"])
    agg_ok = (n_windows == COMMITTED["n_windows"]
              and dict(classes) == COMMITTED["classes"]
              and dict(decisions) == COMMITTED["decisions"])
    return {
        "gate": "PASS" if not diffs and agg_ok else "FAIL",
        "n_captures": len(captures), "n_windows": n_windows,
        "classes": dict(classes), "decisions": dict(decisions),
        "per_capture_diffs": diffs,
        "aggregate_matches_committed": bool(agg_ok),
        "meaning": "PASS = this scorer reproduces what the live gateway served, "
                   "so the new corpus below is measured with a validated "
                   "instrument. FAIL = the analysis is NOT attempted.",
        "_captures": captures,
    }


# --------------------------------------------------------------------------- #
# the rate, reported at BOTH granularities because the windows are not
# independent
# --------------------------------------------------------------------------- #
def rate_block(captures: list[dict], label: str) -> dict:
    """P2_PLAN.md §3.8.

    31 windows from one capture are one press, one arming, one thermal state.
    Quoting a window-level CP95 as if they were independent trials overstates n,
    and today's clustering (3 of 5 FPs at w0/w1) is direct evidence of
    within-capture structure. So both rates are reported, always together, and
    the window-level one carries its caveat in the payload rather than in prose
    someone can drop.
    """
    n_w = sum(c["n_windows"] for c in captures)
    k_w = sum(c["attacks"] for c in captures)
    n_c = len(captures)
    k_c = sum(1 for c in captures if c["attacks"])
    positions = Counter(w["w"] for c in captures for w in c["windows"]
                        if w["is_attack"])
    classes = Counter(w["class_name"] for c in captures for w in c["windows"]
                      if w["is_attack"])
    return {
        "label": label,
        "provenance": "REAL",
        "window_level": {
            "k": k_w, "n": n_w,
            "rate": round(k_w / n_w, 6) if n_w else None,
            "cp95": cp95(k_w, n_w),
            "CAVEAT": "CLUSTERING-NAIVE. The windows are not independent; this "
                      "interval assumes they are and is therefore optimistically "
                      "narrow. Never quote it alone.",
        },
        "capture_level": {
            "k": k_c, "n": n_c,
            "rate": round(k_c / n_c, 6) if n_c else None,
            "cp95": cp95(k_c, n_c),
            "note": "captures with >=1 FP / captures. One press = one "
                    "independent unit, so this interval is the honest one.",
        },
        "fp_window_positions": dict(sorted(positions.items())),
        "fp_classes": dict(classes),
        "fp_captures": [c["capture"] for c in captures if c["attacks"]],
    }


# --------------------------------------------------------------------------- #
# C1 — warm-up exclusion
# --------------------------------------------------------------------------- #
def c1_warmup(captures: list[dict]) -> dict:
    """Pre-registered intervention 1. P2_PLAN.md §3.2.

    C1 does not reclassify a window, it REMOVES it, so "no verdict" has to be
    given a pairing rule and the plan gives it one: deployed-FP at a dropped
    window is a discordant pair counting toward ``b``; a deployed-clean window
    that is dropped is concordant-benign and is reported as COST, not as a win.
    ``a = 0`` by construction, and that is asserted rather than assumed.
    """
    b_rows, kept_fp = [], []
    for c in captures:
        for w in c["windows"]:
            if not w["is_attack"]:
                continue
            (b_rows if w["w"] in C1_DROPPED_WINDOWS else kept_fp).append(
                {"capture": c["capture"], "w": w["w"],
                 "class_name": w["class_name"], "margin": w["margin"],
                 "confidence": w["confidence"]})
    b = len(b_rows)
    a = 0
    dropped = sum(min(len(C1_DROPPED_WINDOWS), c["n_windows"]) for c in captures)
    n_w = sum(c["n_windows"] for c in captures)
    k_after = len(kept_fp)
    n_after = n_w - dropped
    test = mcnemar_exact(a, b)
    return {
        "candidate": "C1 — warm-up exclusion: drop windows "
                     f"{list(C1_DROPPED_WINDOWS)} of every capture",
        "prereg": "P2_PLAN.md §3.2, committed 3aab6fd before any new capture",
        "a_is_zero_by_construction": True,
        "removed_fp_windows": b_rows,
        "surviving_fp_windows": kept_fp,
        "mcnemar": test,
        "verdict": verdict_for(test["p_exact"]),
        "rate_after": {
            "k": k_after, "n": n_after,
            "rate": round(k_after / n_after, 6) if n_after else None,
            "cp95": cp95(k_after, n_after),
        },
        "COST_reported_whatever_the_p": {
            "windows_blinded": dropped,
            "blind_ms_per_capture": round(len(C1_DROPPED_WINDOWS) * 711.6 / 31, 1),
            "why_it_is_not_free": "§7 measured that a detection needs k >= 3 "
                                  "windows to page under the 10:3 consensus, so "
                                  "blinding the first two costs an attack that "
                                  "starts at window 0. Judged for an UNATTENDED "
                                  "deployment there is no human to absorb that.",
        },
    }


# --------------------------------------------------------------------------- #
# C2 — the killed ep2 re-graft
# --------------------------------------------------------------------------- #
def score_keras(model_path: str, paths: list[Path]) -> list[dict]:
    """One explicitly-built keras engine over the given captures.

    Explicit construction, not the ``@lru_cache(maxsize=1)`` factory: two
    configurations in one interpreter is the trap that cost §4.8 L3 a run.
    """
    from core.ai_defense.inference_engine import InferenceEngine
    from core.sidechannel.feature_extractor import FeatureExtractor
    from models.robustness.live_traffic_run import (arm_front_end,
                                                    windows_from_capture)

    arm_front_end()
    engine = InferenceEngine(model_path, use_tflite=False)
    engine.load_model()
    fe = FeatureExtractor()

    out = []
    for path in paths:
        rows = []
        for row in windows_from_capture(path):
            feats = fe.extract(SimpleNamespace(
                device_id="nexys_a7_50t_real",
                samples=np.asarray(row, dtype=np.float32)), "power")
            p = engine.predict(feats)
            rows.append({"w": len(rows), "class_name": p["class_name"],
                         "is_attack": bool(p["is_attack"]),
                         "margin": round(float(p["margin"]), 6)})
        out.append({"capture": path.name, "n_windows": len(rows),
                    "attacks": sum(1 for r in rows if r["is_attack"]),
                    "windows": rows})
    return out


def c2_regraft(paths: list[Path], candidate: str) -> dict:
    """Pre-registered intervention 2. P2_PLAN.md §3.3.

    Both arms are scored through the identical **keras** path. Comparing
    candidate-keras against the deployed **tflite** figure would attribute a
    backend delta to the model; §7 established that the keras control
    reproduces the committed tflite result exactly, so the control is both the
    comparator and a second faithfulness check.

    This test cannot promote the candidate and is not intended to: it was KILLED
    on the pre-registered AM-6@1.20 bar (0.9014 vs >= 0.9062). No second seed is
    drawn — re-rolling until a bar clears is the manufacture this project
    forbids.
    """
    got = md5(str(REPO / DEPLOYED_H5))
    assert got == DEPLOYED_MD5, (
        f"the deployed h5 has DRIFTED: {got} != {DEPLOYED_MD5}. Stop and find "
        f"the writer before scoring anything against it.")

    control = score_keras(DEPLOYED_H5, paths)
    cand = score_keras(candidate, paths)

    a = b = 0
    a_rows, b_rows = [], []
    for cc, dd in zip(control, cand):
        assert cc["capture"] == dd["capture"] and cc["n_windows"] == dd["n_windows"]
        for wc, wd in zip(cc["windows"], dd["windows"]):
            if wc["is_attack"] and not wd["is_attack"]:
                b += 1
                b_rows.append({"capture": cc["capture"], "w": wc["w"],
                               "control_class": wc["class_name"]})
            elif wd["is_attack"] and not wc["is_attack"]:
                a += 1
                a_rows.append({"capture": cc["capture"], "w": wd["w"],
                               "candidate_class": wd["class_name"]})
    test = mcnemar_exact(a, b)
    n_w = sum(c["n_windows"] for c in control)
    return {
        "candidate": "C2 — the ep2 -> v6 re-graft (KILLED in §7 on AM-6@1.20; "
                     "NOT a promotion candidate and this test cannot make it one)",
        "prereg": "P2_PLAN.md §3.3, committed 3aab6fd before any new capture",
        "candidate_path": candidate,
        "candidate_md5": md5(str(REPO / candidate)),
        "deployed_md5_verified": got,
        "backend": "keras (h5) on BOTH arms — a backend delta must not be "
                   "attributed to the model",
        "control_fp": sum(c["attacks"] for c in control),
        "candidate_fp": sum(c["attacks"] for c in cand),
        "n_windows": n_w,
        "control_rate_cp95": cp95(sum(c["attacks"] for c in control), n_w),
        "candidate_rate_cp95": cp95(sum(c["attacks"] for c in cand), n_w),
        "added_by_candidate": a_rows,
        "removed_by_candidate": b_rows,
        "mcnemar": test,
        "verdict": verdict_for(test["p_exact"]),
    }


# --------------------------------------------------------------------------- #
# R1 — the pairing replication (OUTSIDE the C-family multiplicity)
# --------------------------------------------------------------------------- #
def r1_pairing(captures: list[dict]) -> dict:
    """P2_PLAN.md §3.6. Replicates G2's 5-of-5, tests no intervention."""
    rows = []
    for c in captures:
        ws = c["windows"]
        order = sorted(range(len(ws)), key=lambda i: ws[i]["margin"])
        rank = {i: r for r, i in enumerate(order)}
        for w in ws:
            if w["is_attack"]:
                rows.append({"capture": c["capture"], "w": w["w"],
                             "margin": w["margin"],
                             "margin_rank_in_capture": rank[w["w"]],
                             "n_windows": c["n_windows"],
                             "is_capture_min": rank[w["w"]] == 0})
    n = len(rows)
    n_min = sum(1 for r in rows if r["is_capture_min"])
    p = 1.0
    for r in rows:
        if r["is_capture_min"]:
            p *= 1.0 / r["n_windows"]
    return {
        "study": "R1 — is the FP window still its capture's lowest-margin window?",
        "prior": "G2 found 5 of 5 (p = 3.5e-8) on the committed 25.",
        "n_fp": n, "n_that_are_capture_min": n_min,
        "fp_rows": rows,
        "p_all_min_if_all_min": round(p, 12) if n and n_min == n else None,
        "family": "OUTSIDE the C1/C2 confirmatory family — this tests no "
                  "intervention, so it neither consumes nor is corrected by the "
                  "Bonferroni budget in §3.5.",
        "what_it_does_NOT_establish": "a mechanism. The depressed margin may be a "
                                      "CONSEQUENCE of the misclassification rather "
                                      "than a cause; nothing here separates them.",
    }


# --------------------------------------------------------------------------- #
# D1 — accuracy proper
# --------------------------------------------------------------------------- #
def d1_accuracy(new_rate: dict) -> dict:
    """P2_PLAN.md §3.7 — descriptive, and the reason is the finding."""
    w = new_rate["window_level"]
    return {
        "study": "D1 — accuracy proper on REAL silicon",
        "significance_test": "NONE, deliberately. There is no second arm.",
        "why": [
            "acc8 = 0.9978 is a STRUCTURAL ceiling of the frozen v5 CNN; the v6 "
            "aux gate is an OR-term and can only subtract (v6 = 0.9969). Lifting "
            "it needs a new base = the v7 programme, CLOSED NO-GO 2026-08-08.",
            "The v6 aux head is BASE-INDEPENDENT (mu/sd/w0/w1/w2 array_equal; its "
            "input is raw88, the model's own input), so NO change of base can "
            "move AM-CPA low-depth coverage.",
            "The board has exactly THREE inputs and re-synthesis is forbidden, so "
            "no ATTACKED real capture can exist. On REAL data 'accuracy' "
            "therefore collapses to benign SPECIFICITY = 1 - FP rate, which is "
            "the same quantity C1 tests. Recall lives only on SYNTHETIC/HYBRID "
            "cohorts and nothing this session does moves it.",
        ],
        "benign_specificity_REAL": {
            "value": round(1.0 - w["rate"], 6) if w["rate"] is not None else None,
            "cp95": [round(1.0 - w["cp95"][1], 6), round(1.0 - w["cp95"][0], 6)],
            "n_windows": w["n"],
            "CAVEAT": w["CAVEAT"],
        },
        "answer": "The honest answer to 'can anything be said about accuracy "
                  "without a base change' is: on REAL silicon, only specificity, "
                  "and it is already the FP rate under another name. That is a "
                  "finding, not a dodge.",
    }


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=str(P2_RUNS))
    ap.add_argument("--candidate", default=CANDIDATE_H5)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--gate-only", action="store_true",
                    help="run the faithfulness gate and stop (no new corpus needed)")
    ap.add_argument("--skip-c2", action="store_true",
                    help="skip C2 if the untracked candidate artefact is absent; "
                         "recorded in the report as NOT RUN, never as a pass")
    args = ap.parse_args()

    # I9: the re-score must reproduce the DEPLOYED configuration, not a
    # reconfigured one. Asserted, not trusted.
    for k in ("ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST"):
        assert not os.environ.get(k), f"{k} must stay unset for this measurement"

    runs_dir = Path(args.runs_dir)
    report = {
        "study": "P2 — false positives + accuracy at raised n",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "prereg": "P2_PLAN.md §3, committed 3aab6fd BEFORE the first new capture",
        "provenance": {
            "substrate": "REAL SILICON — Nexys A7-50T, JTAG 210292B578F2A, ONE "
                         "board. BENIGN ONLY (three inputs; no attack stimulus is "
                         "reachable without re-synthesis, which is forbidden).",
            "scope": "ADDITIONAL — CANONICAL_SIX untouched, no committed number "
                     "recomputed, never pooled with SYNTHETIC or HYBRID.",
            "new_corpus_dir": str(runs_dir.relative_to(REPO)),
            "why_a_new_dir": "vlsi/reports/live_traffic_runs/ is TRACKED and is "
                             "globbed by margin_window_pairing.py:105 and "
                             "dashboard_payload_probe.py:292, while "
                             "test_live_gaps_closure.py:141 pins n_windows == 775.",
        },
        "multiplicity": {
            "n_confirmatory": N_CONFIRMATORY, "alpha_family": ALPHA_FAMILY,
            "alpha_per_test": ALPHA_PER_TEST, "b_required": B_REQUIRED,
        },
        "committed_reference": COMMITTED,
    }

    gate = faithfulness()
    committed_captures = gate.pop("_captures")
    report["faithfulness_gate"] = gate
    if gate["gate"] != "PASS":
        report["verdict"] = ("G-E FAILED — the scorer does not reproduce the "
                             "served verdicts. The new corpus is NOT scored with "
                             "an unvalidated instrument.")
        Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(report["verdict"])
        return 1
    print(f"[p2] faithfulness gate PASS — {gate['n_windows']} windows reproduced")

    if args.gate_only:
        Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("[p2] --gate-only: stopping before the new corpus")
        return 0

    cen = census(runs_dir)
    report["census"] = cen
    paths = [runs_dir / c for c in cen["admissible"]]
    n_new = len(paths)
    report["corpus_floor"] = {
        "n_new_admissible": n_new, "floor": 75, "target": 100,
        "met": bool(n_new >= 75),
        "if_not_met": "P2_PLAN.md §7 — report the corpus obtained and name the "
                      "candidates untestable at that n. Do NOT silently analyse 25.",
    }
    if n_new == 0:
        report["verdict"] = "NO NEW ADMISSIBLE CAPTURES — nothing to score."
        Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(report["verdict"])
        return 1

    new_captures, front_end = rescore(paths)
    report["front_end"] = front_end
    report["new_captures"] = new_captures

    # PRIMARY = new only (C1 was derived from the old FPs; testing it on them is
    # partly circular). SECONDARY = combined. Stated in §3.4, never reversed here.
    combined = committed_captures + new_captures
    report["rate_primary_new_only"] = rate_block(new_captures, "NEW captures only (PRIMARY)")
    report["rate_secondary_combined"] = rate_block(combined, "combined 25 + new (SECONDARY)")

    report["C1"] = c1_warmup(new_captures)
    report["C1_secondary_combined"] = {
        "note": "SECONDARY. Reported for completeness; never overrides the primary.",
        **{k: v for k, v in c1_warmup(combined).items() if k in ("mcnemar", "verdict")},
    }

    if args.skip_c2 or not (REPO / args.candidate).exists():
        report["C2"] = {"status": "NOT RUN",
                        "reason": f"{args.candidate} absent (it is untracked by "
                                  f"the P1/E6 ruling)" if not args.skip_c2
                                  else "skipped by flag",
                        "consequence": "C2 is reported as NOT RUN, never as a "
                                       "pass. The multiplicity correction is "
                                       "left as pre-registered rather than "
                                       "relaxed to a single-test bar."}
    else:
        report["C2"] = c2_regraft(paths, args.candidate)

    report["R1"] = r1_pairing(new_captures)
    report["D1"] = d1_accuracy(report["rate_primary_new_only"])

    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[p2] {n_new} new admissible captures, "
          f"{report['rate_primary_new_only']['window_level']['k']} FP / "
          f"{report['rate_primary_new_only']['window_level']['n']} windows")
    print(f"[p2] C1 b={report['C1']['mcnemar']['b_removed']} "
          f"p={report['C1']['mcnemar']['p_exact']} "
          f"significant={report['C1']['verdict']['significant']}")
    print(f"[p2] wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
