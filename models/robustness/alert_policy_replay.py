"""§7 route A — what does routing alerts through consensus actually COST?

THE MECHANISM, READ FROM CODE
=============================
``monitoring_pipeline.py:167`` dispatched on ``is_attack or win``, so
``ZT_WINDOW_ALERT=10:3`` is an **OR-term, never a gate**: consensus can only add
a reason to page, never withhold one. That is why the live run logged
``window_alerts_10_3 = 0`` **and** five per-window alerts on the same 775
windows. ``ZT_ALERT_POLICY=consensus`` (new, default OFF) makes consensus the
gate instead.

WHAT THIS SCRIPT IS AND IS NOT
------------------------------
The FP side of that change is **already committed** — the consensus rung fired
0 times on the live traffic. Reproducing it is a *faithfulness check*, not a
finding, and it is labelled that way below. **The deliverable is the COST**:
detection latency and dispatch recall that ``consensus`` gives up, measured
rather than assumed.

Three cohorts, and their provenance is never averaged:

* **REAL** — the 25 committed captures, 775 windows, benign, ONE board. Replayed
  from the per-window arrays in ``margin_window_pairing.json`` (which passed its
  own faithfulness gate against what was served) with per-window timestamps
  reconstructed from ``live_traffic_windows.jsonl`` so the 60 s dedup is
  reproduced rather than approximated.
* **SYNTHETIC** — campaign cohorts drawn from the standard eval set, one per
  attack class, plus a benign campaign as the NEGATIVE control.
* **HYBRID** — SYNTHETIC DPA leakage superimposed on the REAL substrate
  (``real_trace_ood.superimpose_dpa``). Labelled HYBRID, never REAL: **the
  project has no real attacked capture** (item (4), closed NEGATIVE for
  structural reasons — the design has three inputs and none admits a stimulus).

I5: the consensus rung is used **exactly as deployed, 10:3**. No rung is tuned or
selected here. The k-of-n table is reported as measurement; choosing a rung is
the user's batched decision.

NOTHING IS PROMOTED. ``ZT_ALERT_POLICY`` stays unset; every policy below is
applied in-process to a replayed stream.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.ai_defense.alert_policy import POLICY_ANY, POLICY_CONSENSUS, should_dispatch

PAIRING = REPO / "models" / "robustness" / "reports" / "margin_window_pairing.json"
JSONL = REPO / "models" / "robustness" / "reports" / "live_traffic_windows.jsonl"
OUT = REPO / "models" / "robustness" / "reports" / "alert_policy_replay.json"

#: The DEPLOYED rung, quoted from the live flag state — never chosen here.
WINDOW_SIZE, WINDOW_THRESHOLD = 10, 3
#: ``Alerter.deduplicate`` default (``alerter.py:155``).
DEDUP_SECONDS = 60
#: HARNESS cadence, from vlsi/reports/campaign_cadence.json. NEVER a fielded rate.
HARNESS_WINDOWS_PER_S = 44.96

#: What the live run recorded. CITED as the reproduction target, not restated as
#: a result of this script.
COMMITTED_LIVE = {
    "n_windows": 775, "n_captures": 25,
    "per_window_alerts_created": 5, "dispatched_past_dedup": 3, "suppressed": 2,
    "consensus_alerts_10_3": 0,
    "composition": {"FAULT": 4, "DPA": 1},
    "confidences": [0.89, 0.55, 0.94, 0.66, 0.93],
    "source": "LIVE_TRAFFIC_RESULT.md §5.3 + LIVE_GAPS_CLOSURE_RESULT.md §2.1",
}


# --------------------------------------------------------------------------- #
# the rungs, as pure functions of an ordered is_attack stream
# --------------------------------------------------------------------------- #
def consensus_stream(is_attack: list[bool], size: int = WINDOW_SIZE,
                     threshold: int = WINDOW_THRESHOLD) -> list[bool]:
    """Reproduce ``InferenceEngine._update_window``: >= threshold of the last size.

    The deque lives on the ENGINE, so in the live run it spans captures — a
    per-capture reset would be a different (and more favourable) experiment.
    """
    from collections import deque

    win: deque = deque(maxlen=size)
    out = []
    for a in is_attack:
        win.append(bool(a))
        out.append(sum(win) >= threshold)
    return out


def dispatch_stream(is_attack: list[bool], window: list[bool], policy: str | None,
                    timestamps: list[float], keys: list[str],
                    dedup_s: int = DEDUP_SECONDS) -> dict:
    """Alerts created / dispatched / suppressed under ``policy``.

    Dedup is the real rule from ``alerter.py:155-165`` — keyed on
    ``(device_id, attack_type)`` over a 60 s wall-clock window — applied to the
    replayed timestamps instead of ``time.time()``. Its position matters: dedup
    runs AFTER the dispatch decision, so a withheld alert never refreshes the
    key, and the two policies can suppress different things.
    """
    created = dispatched = suppressed = 0
    last_seen: dict[str, float] = {}
    rows = []
    for i, (atk, win, ts, key) in enumerate(zip(is_attack, window, timestamps, keys)):
        if not should_dispatch(policy, atk, win):
            continue
        created += 1
        last = last_seen.get(key)
        last_seen[key] = ts
        if last is not None and (ts - last) < dedup_s:
            suppressed += 1
            rows.append({"i": i, "key": key, "outcome": "suppressed",
                         "gap_s": round(ts - last, 1)})
        else:
            dispatched += 1
            rows.append({"i": i, "key": key, "outcome": "dispatched",
                         "gap_s": None if last is None else round(ts - last, 1)})
    return {"created": created, "dispatched": dispatched,
            "suppressed": suppressed, "rows": rows}


def first_fire(flags: list[bool]) -> int | None:
    """Index of the first True, or None. The latency primitive."""
    for i, f in enumerate(flags):
        if f:
            return i
    return None


def windows_to_ms(n_windows: float) -> float:
    """Windows -> milliseconds at the HARNESS cadence. Never a fielded number."""
    return round(1000.0 * n_windows / HARNESS_WINDOWS_PER_S, 1)


def cp95(k: int, n: int) -> list[float] | None:
    """Clopper-Pearson 95% interval. A recall DIFFERENCE without one is not a claim."""
    if n <= 0:
        return None
    from scipy.stats import beta

    lo = 0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(0.975, k + 1, n - k))
    return [round(lo, 4), round(hi, 4)]


# --------------------------------------------------------------------------- #
# REAL: the 775 live windows
# --------------------------------------------------------------------------- #
def load_real_stream() -> dict:
    """Ordered per-window stream over the 25 committed captures, with timestamps.

    Serving order is the capture's own ``t_csv_epoch_ms`` (the live run served
    each capture as it was read back), and windows inside a capture are spaced by
    the recorded ``per_window_ms_mean``. Only the INTER-capture gaps matter for a
    60 s dedup — they are tens to hundreds of seconds, while intra-capture
    spacing is ~4 ms — so this reconstruction is exact where the dedup can see
    it.
    """
    pairing = json.loads(PAIRING.read_text())
    meta = {}
    for line in JSONL.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            meta[row["capture"]] = row

    captures = sorted(pairing["captures"],
                      key=lambda c: float(meta[c["capture"]]["arm_log"]["t_csv_epoch_ms"]))
    is_attack, keys, ts, provenance = [], [], [], []
    for c in captures:
        m = meta[c["capture"]]
        t0 = float(m["arm_log"]["t_csv_epoch_ms"]) / 1000.0
        step = float(m["per_window_ms_mean"]) / 1000.0
        for w in c["windows"]:
            is_attack.append(bool(w["is_attack"]))
            # dedup key = (device_id, attack_type); one device in the live run
            keys.append(f"nexys_a7_50t_real|{w['class_name']}")
            ts.append(t0 + step * w["w"])
            provenance.append({"capture": c["capture"], "w": w["w"],
                               "class_name": w["class_name"],
                               "confidence": w["confidence"]})
    return {"is_attack": is_attack, "keys": keys, "timestamps": ts,
            "provenance": provenance,
            "order": [c["capture"] for c in captures]}


def real_side(stream: dict) -> dict:
    """FP side on REAL traffic, plus the faithfulness check that licenses it."""
    win = consensus_stream(stream["is_attack"])
    any_pol = dispatch_stream(stream["is_attack"], win, POLICY_ANY,
                              stream["timestamps"], stream["keys"])
    cons_pol = dispatch_stream(stream["is_attack"], win, POLICY_CONSENSUS,
                               stream["timestamps"], stream["keys"])

    fp_rows = [dict(stream["provenance"][i], **{"i": i})
               for i, a in enumerate(stream["is_attack"]) if a]
    comp = dict(Counter(r["class_name"] for r in fp_rows))

    c = COMMITTED_LIVE
    checks = {
        "n_windows": (len(stream["is_attack"]), c["n_windows"]),
        "per_window_alerts_created": (any_pol["created"], c["per_window_alerts_created"]),
        "dispatched_past_dedup": (any_pol["dispatched"], c["dispatched_past_dedup"]),
        "suppressed": (any_pol["suppressed"], c["suppressed"]),
        "consensus_alerts_10_3": (sum(win), c["consensus_alerts_10_3"]),
        "composition": (comp, c["composition"]),
    }
    diffs = [f"{k}: replay {got!r} vs committed {want!r}"
             for k, (got, want) in checks.items() if got != want]

    return {
        "provenance": "REAL — 25 committed captures, 775 windows, benign, ONE "
                      "board (210292B578F2A)",
        "faithfulness_gate": {
            "status": "PASS" if not diffs else "FAIL",
            "diffs": diffs,
            "note": "reproduces the live alert stream from the committed "
                    "per-window arrays; a FAIL invalidates every counterfactual "
                    "below and is reported as a finding, not smoothed over",
            "committed_reference": c["source"],
        },
        "policy_any_the_deployed_behaviour": {
            "alerts_created": any_pol["created"],
            "dispatched": any_pol["dispatched"],
            "suppressed_by_dedup": any_pol["suppressed"],
            "rows": any_pol["rows"],
        },
        "policy_consensus": {
            "alerts_created": cons_pol["created"],
            "dispatched": cons_pol["dispatched"],
            "suppressed_by_dedup": cons_pol["suppressed"],
            "rows": cons_pol["rows"],
        },
        "false_positive_windows": fp_rows,
        "READ_THIS_BEFORE_QUOTING_THE_ZERO":
            "The consensus rung firing 0 times on this traffic is ALREADY "
            "COMMITTED (window_alerts_10_3 = 0). This script REPRODUCES it; it "
            "does not discover it. And the per-window FP rate is UNCHANGED by "
            "any policy here — 5/775 windows are still misclassified and still "
            "hard-blocked. What changes is only how many PAGES those 5 produce: "
            "3 -> 0. At n=25 captures / CP95 [0.210%, 1.499%] no reduction in "
            "the FP RATE is claimable, and none is claimed.",
    }


# --------------------------------------------------------------------------- #
# the COST side — SYNTHETIC and HYBRID attack cohorts
# --------------------------------------------------------------------------- #
def score_campaigns(engine, campaigns: list[np.ndarray]) -> list[list[bool]]:
    """is_attack stream per campaign, through the DEPLOYED engine.

    **Never read ``prediction["window_alert"]`` here.** The engine carries its
    own sliding-window deque, armed by ``build_pipeline()``, and that deque spans
    every campaign fed to it in sequence — so its ``window_alert`` is
    cross-contaminated between campaigns that in reality are separate device
    streams. ``is_attack`` has no feedback from the window, so it is clean;
    consensus is recomputed per campaign by :func:`consensus_stream`. Collapsing
    the two would silently measure a different (and more favourable) experiment.
    """
    streams = []
    for feats in campaigns:
        streams.append([bool(engine.predict(v)["is_attack"]) for v in feats])
    return streams


def cost_for_cohort(name: str, provenance: str, streams: list[list[bool]]) -> dict:
    """Latency and dispatch recall under each policy, per campaign.

    ``recall`` here is CAMPAIGN-level dispatch recall — did this campaign raise
    a page at all — which is the quantity the policy can change. Per-window
    detection is identical under both policies by construction; only the paging
    differs, and saying otherwise would misattribute a routing change to the
    model.
    """
    per = []
    for s in streams:
        win = consensus_stream(s)
        i_any, i_con = first_fire(s), first_fire(win)
        per.append({
            "n_windows": len(s),
            "attack_windows": int(sum(s)),
            "first_dispatch_any": i_any,
            "first_dispatch_consensus": i_con,
            "delay_windows": (None if (i_any is None or i_con is None)
                              else i_con - i_any),
        })

    n = len(per)
    fired_any = [p for p in per if p["first_dispatch_any"] is not None]
    fired_con = [p for p in per if p["first_dispatch_consensus"] is not None]
    delays = [p["delay_windows"] for p in per if p["delay_windows"] is not None]
    lost = [p for p in per
            if p["first_dispatch_any"] is not None
            and p["first_dispatch_consensus"] is None]

    def med(xs):
        return None if not xs else float(np.median(xs))

    d_med = med(delays)
    return {
        "cohort": name,
        "provenance": provenance,
        "n_campaigns": n,
        "campaign_dispatch_recall_any": round(len(fired_any) / n, 4) if n else None,
        "campaign_dispatch_recall_any_cp95": cp95(len(fired_any), n),
        "campaign_dispatch_recall_consensus": round(len(fired_con) / n, 4) if n else None,
        "campaign_dispatch_recall_consensus_cp95": cp95(len(fired_con), n),
        "per_window_detection_rate": round(
            sum(p["attack_windows"] for p in per)
            / sum(p["n_windows"] for p in per), 4) if n else None,
        "campaigns_paged_under_any_but_SILENT_under_consensus": len(lost),
        "first_dispatch_window_median_any": med([p["first_dispatch_any"] for p in fired_any]),
        "first_dispatch_window_median_consensus":
            med([p["first_dispatch_consensus"] for p in fired_con]),
        "added_latency_windows_median": d_med,
        "added_latency_ms_median_HARNESS_CADENCE":
            None if d_med is None else windows_to_ms(d_med),
        "added_latency_windows_max": (max(delays) if delays else None),
        "per_campaign": per,
    }


def build_synthetic(per_class: int, campaign_len: int, seed: int) -> dict:
    """One campaign per class from the standard eval set + a benign control."""
    from models.robustness import art_wrapper as W

    # feature_version=2 -> the 88-dim contract the deployed v6 reads. The 80-dim
    # default is the v1/v2/v3 layout and would not even load.
    X, y = W.make_eval_set(per_class=per_class, seed=seed, feature_version=2)
    cohorts = {}
    for idx, cls in enumerate(W.ATTACK_CLASSES):
        Xc = X[y == idx]
        n_camp = len(Xc) // campaign_len
        if n_camp == 0:
            continue
        cohorts[cls] = [Xc[i * campaign_len:(i + 1) * campaign_len]
                        for i in range(n_camp)]
    return cohorts


def build_sparse(campaign_len: int, seed: int, n_campaigns: int) -> dict:
    """The cohorts where the cost actually lives: SPARSE per-window detection.

    A campaign whose every window is an attack is the *floor* of the routing
    cost — consensus needs three fires and gets them immediately. The real cost
    appears when the detector fires on only a few windows of a campaign, which
    is exactly the low-depth AM-CPA and markov regime.

    Depths are taken from the **committed** grid (``amcpa_family.EVAL_DEPTHS``,
    studied in ``AMCPA_LOW_DEPTH_FRONTIER_RESULT.md``); none is invented here,
    and nothing committed is recomputed — these are dispatch-granularity
    measurements, which is a quantity that report never covered.
    """
    from models.robustness import amcpa_family as AM
    from models.robustness import markov_family as MK
    from models.training_data.generate_dataset import batch_power_features

    rng = np.random.default_rng(seed)
    B = campaign_len * n_campaigns
    out = {}
    for depth in (0.10, 0.05):
        raw = AM.gen_amcpa(B, AM.TRACE_LEN, rng, depth=depth)
        feats = batch_power_features(raw, 2)
        out[f"amcpa_depth_{depth:.2f}"] = [
            feats[i * campaign_len:(i + 1) * campaign_len] for i in range(n_campaigns)]

    raw = MK.gen_markov(B, MK.PUBLISHED_N, rng, scale=1.0)
    feats = batch_power_features(raw, 2)
    out["stochastic_markov_glitch"] = [
        feats[i * campaign_len:(i + 1) * campaign_len] for i in range(n_campaigns)]
    return out


def dilution_arithmetic(campaign_len: int, size: int = WINDOW_SIZE,
                        threshold: int = WINDOW_THRESHOLD) -> dict:
    """What k detected windows in a campaign buy under each policy — exactly.

    This is arithmetic on the rung, not an experiment, and it is stated as such:

    * under ``any``, **k >= 1** pages;
    * under ``consensus``, **k < threshold is STRUCTURALLY SILENT** — no
      placement of 1 or 2 fires can ever reach 3-in-10;
    * for **k >= threshold, PLACEMENT DECIDES**. Three *contiguous* fires page;
      three *scattered* more than ``size`` apart never do. Both are reported,
      because quoting only the contiguous case understates the cost and only the
      scattered case overstates it.
    """
    rows = []
    for k in (1, 2, 3, 5, 10):
        contiguous = k >= threshold
        # uniform scatter over the campaign: spacing >= size => never 3 in a window
        spacing = campaign_len / k if k else campaign_len
        scattered = k >= threshold and spacing < size
        rows.append({
            "detected_windows_k": k,
            "pages_under_any": True,
            "pages_under_consensus_if_CONTIGUOUS": contiguous,
            "pages_under_consensus_if_UNIFORMLY_SCATTERED": scattered,
            "scatter_spacing_windows": round(spacing, 2),
        })
    return {
        "campaign_len": campaign_len,
        "rung": f"{size}:{threshold}",
        "kind": "ARITHMETIC on the rung — not a measurement, not a sample",
        "structural_silence_below_k": threshold,
        "rows": rows,
        "why_it_matters": "an attacker who is detected on 1 or 2 windows of a "
                          "campaign raises NO page under consensus, at any "
                          "confidence, forever. That is not a tuning artefact; "
                          "it is what the rung means.",
    }


def warmup_exclusion(stream: dict, drop: int = 2) -> dict:
    """§7 route B — the window-0/1 warm-up question, PRESENTED not adopted.

    Three of the five REAL false positives sit at window 0 or 1, the
    start-of-campaign **step** confirmed on a curve by item (4b)/R3 (bracket
    10.2 µs < tau < 44.5 ms; mechanism uninstrumented and unclaimed). The other
    two sit at w15 and w30, so **position does not explain the set**.

    Excluding warm-up windows is a DEPLOYMENT POLICY with a real cost — blind
    time at the start of every campaign — not a data cleaning step. Adopting it
    to make an inconvenient number smaller is exactly what I5 exists to prevent,
    so this reports the FP **both ways**, with the cost, and adopts neither.
    """
    prov = stream["provenance"]
    atk = stream["is_attack"]
    kept = [i for i, p in enumerate(prov) if p["w"] >= drop]
    n_all, k_all = len(atk), sum(atk)
    n_kept = len(kept)
    k_kept = sum(atk[i] for i in kept)
    survivors = [prov[i] for i in kept if atk[i]]
    return {
        "provenance": "REAL — 25 captures, ONE board, benign",
        "policy": f"exclude the first {drop} window(s) of every capture",
        "kind": "PRESENTED AS AN OPTION, NOT ADOPTED (I5)",
        "with_all_windows": {
            "fp": k_all, "n": n_all,
            "rate": round(k_all / n_all, 6), "cp95": cp95(k_all, n_all)},
        "with_warmup_excluded": {
            "fp": k_kept, "n": n_kept,
            "rate": round(k_kept / n_kept, 6), "cp95": cp95(k_kept, n_kept)},
        "fp_removed": k_all - k_kept,
        "fp_surviving": [{"capture": s["capture"], "w": s["w"],
                          "class_name": s["class_name"]} for s in survivors],
        "cost_blind_windows_per_capture": drop,
        "cost_blind_ms_per_capture_HARNESS_CADENCE": windows_to_ms(drop),
        "cost_blind_fraction_of_a_capture": round(drop / 31.0, 4),
        "honest_reading":
            "the two intervals OVERLAP heavily at n=25/775 (CP95 [0.210%, "
            "1.499%] on the full set), so this is NOT a demonstrated reduction "
            "in the FP rate — it is a policy that removes 3 of 5 KNOWN "
            "positives and cannot reach the other 2 (w15, w30) at any drop "
            "depth short of deleting most of the capture. It buys nothing "
            "against the windows that are not at a boundary.",
    }


def sensitivity_curve(campaign_len: int, seed: int, trials: int = 20000) -> dict:
    """Page probability vs per-window detection rate — DERIVED from the rung.

    The measured cohorts all sit at per-window detection rates high enough that
    consensus still pages every campaign, so they bound the cost from the
    *favourable* side only. This curve bounds it from the other side without
    inventing an attack cohort or a new depth: it is a Bernoulli(p) stream fed
    through the same ``consensus_stream``, i.e. arithmetic on the 10:3 rung
    under an independence assumption.

    **LABEL: DERIVED, not measured.** Real detections are correlated in time
    (an attack that fires on one window tends to fire on the next), and
    correlation *helps* consensus — so this curve is the pessimistic edge, and
    the measured cohorts above are the optimistic one. The truth is between them.
    """
    rng = np.random.default_rng(seed)
    rows = []
    for p in (0.01, 0.02, 0.05, 0.10, 0.20, 0.30, 0.50):
        draws = rng.random((trials, campaign_len)) < p
        any_hits = draws.any(axis=1).mean()
        con_hits = np.mean([any(consensus_stream(list(row))) for row in draws[:2000]])
        rows.append({
            "per_window_detection_rate": p,
            "P_page_under_any": round(float(any_hits), 4),
            "P_page_under_consensus": round(float(con_hits), 4),
        })
    return {
        "kind": "DERIVED — Bernoulli(p) through the 10:3 rung; independence "
                "assumed, which UNDERSTATES consensus (real fires are "
                "time-correlated and correlation helps it)",
        "campaign_len": campaign_len,
        "rows": rows,
        "reading": "the gap between the two columns is what an unattended "
                   "deployment gives up at each detection rate. It is ~0 where "
                   "every measured cohort sits, and it is total at the low end.",
    }


def build_hybrid(campaign_len: int, seed: int) -> dict:
    """SYNTHETIC DPA leakage on the REAL substrate — the v5rs cross-domain cohort."""
    from models.robustness import real_trace_ood as rto
    from models.robustness.live_traffic_run import RUNS, windows_from_capture
    from models.training_data.generate_dataset import batch_power_features

    raw = []
    for path in sorted(RUNS.glob("run*.csv")):
        raw.extend(np.asarray(r, dtype=np.float32) for r in windows_from_capture(path))
    base = np.stack(raw)
    rng = np.random.default_rng(seed)
    dpa = rto.superimpose_dpa(base, rng)
    feats = batch_power_features(dpa, feature_version=2)
    n_camp = len(feats) // campaign_len
    return {"DPA_on_real_substrate":
            [feats[i * campaign_len:(i + 1) * campaign_len] for i in range(n_camp)]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--campaign-len", type=int, default=31,
                    help="windows per campaign; 31 = one real capture")
    ap.add_argument("--per-class", type=int, default=310,
                    help="eval traces per class (10 campaigns at the default length)")
    ap.add_argument("--seed", type=int, default=20260809)
    ap.add_argument("--sparse-campaigns", type=int, default=50,
                    help="campaigns per SPARSE cohort; the recall DIFFERENCE is "
                         "the claim there, so it needs a usable CP95")
    ap.add_argument("--skip-cost", action="store_true",
                    help="REAL/faithfulness side only (no model load)")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    report = {
        "study": "§7 route A — the cost of routing alert dispatch through consensus",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "plan": "FP_ACCURACY_PLAN.md §4",
        "rung": f"{WINDOW_SIZE}:{WINDOW_THRESHOLD} — the DEPLOYED rung, quoted, "
                f"NOT tuned here (I5)",
        "flag": "ZT_ALERT_POLICY (new, default OFF). NOTHING PROMOTED.",
        "cadence_note": f"windows -> ms at {HARNESS_WINDOWS_PER_S} windows/s = the "
                        f"HARNESS cadence (vlsi/reports/campaign_cadence.json). "
                        f"NEVER quotable as a fielded rate.",
    }

    print("[1/3] REAL — replaying the 775 live windows ...", flush=True)
    stream = load_real_stream()
    report["real"] = real_side(stream)
    report["warmup_exclusion_route_B"] = warmup_exclusion(stream)
    gate = report["real"]["faithfulness_gate"]
    print(f"      faithfulness: {gate['status']} {gate['diffs'] or ''}", flush=True)
    if gate["status"] != "PASS":
        report["verdict"] = ("STOPPED — the replay does not reproduce what was "
                             "served, so no counterfactual below is admissible")
        Path(args.out).write_text(json.dumps(report, indent=2))
        print(json.dumps(gate, indent=2))
        return 1

    if not args.skip_cost:
        # The LIVE engine, resolved exactly as gateway/startup.py resolves it —
        # a second engine built by hand is not the deployed one.
        from models.robustness.live_traffic_run import build_pipeline

        _pipe, engine, _fe = build_pipeline()
        cohorts = []

        print("[2/3] SYNTHETIC — per-class campaigns ...", flush=True)
        for cls, camps in build_synthetic(args.per_class, args.campaign_len,
                                          args.seed).items():
            prov = ("SYNTHETIC — standard eval set; the BENIGN class is the "
                    "NEGATIVE control (a policy that fires here is broken)"
                    if cls == "NO_ATTACK" else "SYNTHETIC — standard eval set")
            cohorts.append(cost_for_cohort(cls, prov, score_campaigns(engine, camps)))
            print(f"      {cls}: {len(camps)} campaigns", flush=True)

        print("[3/4] SYNTHETIC — SPARSE-detection cohorts (where the cost is) ...",
              flush=True)
        for cls, camps in build_sparse(args.campaign_len, args.seed,
                                       args.sparse_campaigns).items():
            cohorts.append(cost_for_cohort(
                cls, "SYNTHETIC — sparse per-window detection; depths from the "
                     "COMMITTED grid (amcpa_family.EVAL_DEPTHS). Dispatch "
                     "granularity is ADDITIONAL evidence; no committed number "
                     "is recomputed.",
                score_campaigns(engine, camps)))
            print(f"      {cls}: {len(camps)} campaigns", flush=True)

        print("[4/4] HYBRID — SYNTHETIC DPA on the REAL substrate ...", flush=True)
        for cls, camps in build_hybrid(args.campaign_len, args.seed).items():
            cohorts.append(cost_for_cohort(
                cls, "HYBRID — SYNTHETIC DPA leakage superimposed on REAL "
                     "silicon (real_trace_ood.superimpose_dpa). NOT a real "
                     "attacked capture; the project has none (item (4)).",
                score_campaigns(engine, camps)))
            print(f"      {cls}: {len(camps)} campaigns", flush=True)

        report["cost"] = cohorts
        report["dilution_arithmetic"] = dilution_arithmetic(args.campaign_len)
        report["sensitivity_curve"] = sensitivity_curve(args.campaign_len, args.seed)
        fired = [c for c in cohorts
                 if c["cohort"] != "NO_ATTACK"
                 and (c["campaign_dispatch_recall_consensus"] or 0) > 0]
        benign = next((c for c in cohorts if c["cohort"] == "NO_ATTACK"), None)
        report["controls"] = {
            "positive_control_cohorts_where_consensus_DOES_fire":
                [c["cohort"] for c in fired],
            "positive_control_status": "PASS" if fired else "FAIL",
            "positive_control_note":
                "a zero-expected result needs a cohort where the rung DOES "
                "fire; all([]) is True and a silent policy is indistinguishable "
                "from a dead one without this",
            "negative_control_benign_consensus_recall":
                None if benign is None else benign["campaign_dispatch_recall_consensus"],
        }

    Path(args.out).write_text(json.dumps(report, indent=2))
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
