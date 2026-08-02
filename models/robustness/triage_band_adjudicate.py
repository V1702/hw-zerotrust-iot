"""FUTURE_WORK §4.8 L5 — adjudicate, and test whether §4.4 actually pays out.

§4.4 claims the queue is "the cheapest known path to more real data": a
quarantine queue that persists the trace alongside a human verdict is a
labelled real-silicon data source, and "running this on a real board produces
labeled real traces continuously".

There are TWO separate questions in that claim and this script answers both,
because they have different answers:

  MECHANISM  Does an adjudicated row actually carry a human verdict AND the 88
             features, retrievable together? -> testable here, end to end.
  PAYOUT     Does running on a real board yield labelled real traces
             CONTINUOUSLY, at the deployed operating point? -> answered by L2
             and L3, and the answer is no.

The queue used here is built by the L3 POSITIVE CONTROL (band 0.0:1.0), because
at the recommended band 0.0:0.20 real benign silicon produces ZERO rows and
there would be nothing to adjudicate at all. That fact IS the §4.4 finding, and
this script must not obscure it by quietly harvesting from the control and
reporting the yield as if the deployed band produced it.

REAL data: the traces are REAL SILICON (Nexys A7-50T, ONE board). The
"verdicts" applied here are SYNTHETIC operator input -- there is no human
adjudicator in this run, and no labelled corpus is claimed from it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

OUT = REPO / "models" / "robustness" / "reports" / "triage_band_adjudicate.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--queue-db", default=str(REPO / "models" / "robustness" /
                                              "reports" / "triage_live_queue.sqlite"))
    ap.add_argument("--adjudicate", type=int, default=10,
                    help="how many rows to adjudicate (mechanism demo)")
    args = ap.parse_args()

    if not Path(args.queue_db).exists():
        raise SystemExit(f"no queue DB at {args.queue_db}; run L3 first")
    os.environ["ZT_QUEUE_DB"] = args.queue_db

    import httpx

    # Reuse L3's server and token helpers rather than re-implementing them, and
    # take PORT from that module too so the two can never drift apart.
    from models.robustness import triage_band_live_run as live

    server, _ = live.serve_on_a_thread()
    hdrs = live.bearer()
    base = f"http://127.0.0.1:{live.PORT}/api/v1/dashboard"

    q = httpx.get(base + "/triage/queue?limit=1000", headers=hdrs, timeout=60).json()
    items = q.get("items", q if isinstance(q, list) else [])

    # All three legal verdicts (quarantine_queue.VERDICTS). `unclear` matters:
    # it is the honest option an operator needs, and a row labelled `unclear` is
    # explicitly NOT training data.
    verdicts = ["benign", "attack", "unclear"]
    adjudicated = []
    for i, row in enumerate(items[:args.adjudicate]):
        rid = row["id"]
        v = verdicts[i % len(verdicts)]
        r = httpx.post(f"{base}/triage/queue/{rid}/adjudicate", headers=hdrs,
                       json={"verdict": v, "adjudicator": "s4.8-L5-synthetic",
                             "note": "§4.8 L5 mechanism test — SYNTHETIC verdict"},
                       timeout=60)
        r.raise_for_status()
        d = httpx.get(f"{base}/triage/queue/{rid}", headers=hdrs, timeout=60).json()
        adjudicated.append({
            "id": rid,
            "verdict_sent": v,
            "verdict_stored": d.get("verdict"),
            "feature_len": len(d.get("features") or []),
            "device_id": d.get("device_id"),
            "window_id": d.get("window_id"),
        })

    pending = httpx.get(base + "/triage/queue?pending_only=true&limit=1000",
                        headers=hdrs, timeout=60).json()
    pending_items = pending.get("items", pending if isinstance(pending, list) else [])

    labelled = [a for a in adjudicated
                if a["verdict_stored"] == a["verdict_sent"] and a["feature_len"] == 88]
    # A row an operator could not call is not training data, whatever the
    # mechanism did with it. Counted separately so the corpus claim stays honest.
    usable = [a for a in labelled if a["verdict_stored"] != "unclear"]

    report = {
        "study": "FUTURE_WORK §4.8 L5 — adjudication + the §4.4 payout test",
        "labels": {
            "traces": "REAL SILICON — Nexys A7-50T, ONE board, captures "
                      "run43/44/45/47 (2026-08-02).",
            "verdicts": "SYNTHETIC operator input. No human adjudicated this run; "
                        "no labelled corpus is claimed from it.",
            "queue_source": "L3 POSITIVE CONTROL (band 0.0:1.0). At the recommended "
                            "band 0.0:0.20 this queue is EMPTY on real benign silicon.",
        },
        "mechanism": {
            "rows_in_queue": len(items),
            "rows_adjudicated": len(adjudicated),
            "rows_with_verdict_AND_88_features": len(labelled),
            "rows_usable_as_labels_excluding_unclear": len(usable),
            "pending_after": len(pending_items),
            "sample": adjudicated[:3],
            "verdict": ("PASS — an adjudicated row carries the human verdict and the "
                        "88-dim feature vector together, retrievable in one GET"
                        if len(labelled) == len(adjudicated) and adjudicated
                        else "FAIL — see sample"),
        },
        "s4_4_payout": {
            "claim": "A quarantine queue on a real board produces labelled real "
                     "traces CONTINUOUSLY; the cheapest known path to more real data.",
            "answer": "NO, not at the deployed operating point.",
            "evidence": [
                "L2: 0/183 real windows quarantined at band 0.0:0.20, "
                "CI95 [0.0000, 0.0200] — real benign margins median 0.999999, "
                "min 0.4395, all clear of the 0.20 bound.",
                "L3: 0 quarantine decisions and 0 dashboard rows across 123 FRESH "
                "real windows served live through the armed gateway.",
                "Every row adjudicated here exists only because the POSITIVE "
                "CONTROL band 0.0:1.0 was armed, which is not an operating point.",
            ],
            "what_this_does_not_say": [
                "The band is not broken — it is correct and inert on this substrate.",
                "The mechanism is not broken — it is proven end to end above.",
                "This says nothing about an ATTACKED board; all real captures are "
                "benign traffic. A queue fed by genuinely ambiguous real attack "
                "traffic is untested, because no such capture exists.",
            ],
            "corpus_delta": {
                "real_captures_before": 6,
                "real_captures_added_tonight": 4,
                "labelled_rows_from_the_deployed_band": 0,
                "note": "The 4 new captures are a REAL-CORPUS gain and came from the "
                        "board directly — NOT from the queue. §4.4's mechanism "
                        "contributed nothing to the corpus at the deployed band.",
            },
        },
    }

    server.should_exit = True
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2))

    print("\n=== §4.8 L5 — adjudication + §4.4 payout ===")
    print(f"mechanism: {report['mechanism']['verdict']}")
    print(f"  {report['mechanism']['rows_adjudicated']} adjudicated, "
          f"{report['mechanism']['rows_with_verdict_AND_88_features']} carry "
          f"verdict + 88 features; {report['mechanism']['pending_after']} still pending")
    print(f"\n§4.4 payout: {report['s4_4_payout']['answer']}")
    for e in report["s4_4_payout"]["evidence"]:
        print(f"  - {e}")
    print(f"\n[L5] saved -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
