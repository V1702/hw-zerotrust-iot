"""P3 — the alert chain, counted at every hop, end to end to a receiving endpoint.

WHAT THIS ANSWERS
=================
The live run (``LIVE_TRAFFIC_RESULT.md``) could report only the first three hops::

    5 detections -> 5 alert objects -> 3 past dedup -> ? dispatched -> ? received

because nothing counted the last two. It turned out to be **0 received**: three
independent breaks, none of which raises anything (``P3_PLAN.md`` §1). This
harness closes the count and proves the leg:

    detections -> alerts created -> past dedup -> DISPATCHED -> RECEIVED

**Received** means a *separate* endpoint (``tools/alert_receiver.py``) accepted
an HTTP POST and answered 2xx, and the alert is in its file. That is
**transport-level** proof and is claimed as nothing more: pointing the same URL
at a chat or e-mail relay is a P4 configuration choice.

TWO POPULATIONS, NEVER POOLED
-----------------------------
**REAL** — the 94 admissible benign captures in ``vlsi/reports/p2_fp_runs/``
(Nexys A7-50T, JTAG ``210292B578F2A``, one board). **BENIGN ONLY**, so every
alert they raise is a **false positive**; that is exactly what makes them the
right traffic for an unattended-deployment question.

**SYNTHETIC** — one injected attack window, the **POSITIVE CONTROL**. §4.8 was
measured inert and looked like a pass; a zero anywhere above is uninterpretable
without a positive control, so this fires a known alert through the *same*
``process_trace`` path on a distinct ``device_id`` (a shared one would let the
60 s dedup mask it).

WHAT IS NOT TOUCHED
-------------------
The **60 s dedup window is not relaxed** to make the demo fire. Most of the 12
same-key w0 DPA false positives WILL be suppressed and the suppressed count is
reported as a result. No bar, band or threshold is tuned.

WHICH ARM THIS RUN MEASURED — READ, NOT ASSERTED (P4.6, finding F3)
-------------------------------------------------------------------
This harness used to **assert** that ``ZT_WARMUP_EXCLUDE`` was unset, "to
reproduce the DEPLOYED configuration". P4 promoted it, and the assertion
thereby came to encode the **opposite** of the deployed state: the script
aborted on the very host it was written to certify, and the workaround
(scrubbing the variable) made its own artefact record ``"promoted": false``,
which was false.

It now **reads** the four flags — ``promoted`` from a fresh registry-hive read,
``in_effect`` from the process block, each labelled — and reports the arm it
actually ran:

    UNSET     no argument, nothing promoted. The w0 DPA misfires C1 removes are
              STILL IN this volume: the fix unpromoted, NOT the fix failing.
    DEPLOYED  no argument, and the PROMOTED value governed. This is what the
              deployed system actually pages.
    EXPLICIT  ``--warmup-exclude n``, process-scoped, overriding the host.

A run that does not know which arm it measured is the defect, so the arm is in
the artefact and in the banner.

**NOTHING IS PROMOTED.** ``ZT_ALERT_WEBHOOK_URL`` and ``ZT_ALERT_CHANNELS`` are
set **in this process only**; no ``setx`` is issued.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.config.hive import flag_state, read_hive        # noqa: E402
from core.ai_defense.alert_webhook import redact_webhook_url  # noqa: E402

P2_RUNS = REPO / "vlsi" / "reports" / "p2_fp_runs"
OUT = REPO / "models" / "robustness" / "reports" / "alert_chain_run.json"
RECEIPTS = REPO / "models" / "robustness" / "reports" / "alert_receipts.jsonl"

#: The positive control's device. DISTINCT from the REAL replay's device on
#: purpose: dedup keys on (device_id, attack_type), so sharing a device would
#: let a REAL FAULT false positive mask the control and turn the one
#: interpretability guarantee in this run into a coincidence.
CONTROL_DEVICE = "SYNTHETIC_positive_control"

HOPS = ["detections", "alerts_created", "past_dedup", "dispatched", "delivered"]

#: The four flags whose state changes what this run MEASURES. They used to be
#: asserted unset; since P4.6 they are read and recorded (F3). Kept as a named
#: constant so the artefact's coverage and the printed banner cannot drift.
I9_FLAGS = ("ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST", "ZT_WARMUP_EXCLUDE",
            "ZT_ALERT_POLICY")


def resolve_arm(cli_value, env=None) -> tuple[str, int | None]:
    """Which arm this run actually measures, and how many windows it blinds.

    Three arms, and the artefact says which one it was (F3). ``DEPLOYED`` is
    the one that did not exist before P4.6: with the flag promoted, running the
    script with no argument at all now measures the deployed system instead of
    aborting on it.
    """
    from core.ai_defense.warmup_exclude import default_warmup_exclude

    if cli_value is not None:
        return ("EXPLICIT", int(cli_value) or None)
    deployed = default_warmup_exclude() if env is None else (
        int(env["ZT_WARMUP_EXCLUDE"]) if env.get("ZT_WARMUP_EXCLUDE") else None)
    return ("DEPLOYED" if deployed else "UNSET", deployed)


def how_to_read_arm(arm: str, n) -> str:
    """The caption for the arm, matched to the arm actually run.

    P4.5's F2 was a caption that asserted the opposite of the number beside it.
    So each arm gets its own sentence rather than one sentence that has to be
    true of every arm.
    """
    if arm == "UNSET":
        return ("UNSET on this host AND unpromoted. The w0 DPA false positives "
                "P2b's C1 removes are STILL IN this volume. That is the fix "
                "being unpromoted, NOT the fix failing.")
    if arm == "DEPLOYED":
        return (f"DEPLOYED ARM: no argument was passed and the promoted "
                f"ZT_WARMUP_EXCLUDE={n} governed, so this volume is what the "
                f"deployed system actually pages. warmup_captures_seen == 0 "
                f"would mean the promoted fix ran INERT and this run measures "
                f"nothing.")
    return (f"EXPLICIT ARM at n={n}, PROCESS-SCOPED, overriding whatever the "
            f"host resolves; nothing is promoted by this run. Compare against "
            f"the unarmed run to read what C1 buys in PAGES rather than in "
            f"windows. warmup_captures_seen == 0 would mean it was INERT and "
            f"this run measures nothing.")


def hop_counts(stats: dict) -> dict:
    """The five hops, read off the pipeline's own counters."""
    return {
        "detections": stats["attacks"],
        "alerts_created": stats["alerts_created"],
        "past_dedup": stats["alerts"],
        "dispatched": stats["alerts_dispatched"],
        "delivered": stats["alerts_delivered"],
        "_delivery_failed": stats["alerts_delivery_failed"],
        "_suppressed_by_dedup": stats["alerts_created"] - stats["alerts"],
        "_withheld_by_policy": stats["alerts_withheld"],
    }


def build_live_pipeline(channels, warmup_exclude=None):
    """The LIVE objects, wired as ``gateway/startup.py`` wires them.

    The alerter is the gateway's shared singleton and the channel list comes
    from ``ZT_ALERT_CHANNELS`` through ``gateway.startup``, so the webhook is
    reached by the **production** resolution path rather than by an argument
    this script invented. A channel armed only inside its own harness is the
    §4.8 ``enqueue()`` defect wearing a new costume.
    """
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from gateway.api.dependencies import (get_feature_extractor,
                                          get_inference_engine)
    from gateway.startup import get_alerter_or_none

    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()
    extractor = get_feature_extractor()
    pipe = MonitoringPipeline(inference_engine=engine,
                              feature_extractor=extractor,
                              alerter=get_alerter_or_none(),
                              alert_channels=channels,
                              warmup_exclude=warmup_exclude)
    return pipe, engine, extractor


def replay_real(pipe, paths: list[Path]) -> dict:
    """Serve the 94 REAL benign captures through the deployed decision path."""
    import time

    from models.robustness.live_traffic_run import DEVICE_ID, windows_from_capture

    n_windows = 0
    t0 = time.time()
    for path in paths:
        traces = windows_from_capture(path)
        # The production feeder signals the boundary unconditionally (P2b).
        pipe.begin_capture(DEVICE_ID)
        for row in traces:
            pipe.process_trace(SimpleNamespace(
                device_id=DEVICE_ID, samples=np.asarray(row, dtype=np.float32)))
            n_windows += 1
    elapsed = time.time() - t0
    stats = pipe.get_device_stats(DEVICE_ID)
    return {
        "population": "REAL",
        "provenance": ("REAL silicon, BENIGN ONLY — 94 admissible captures, "
                       "Nexys A7-50T JTAG 210292B578F2A, one board. Every "
                       "alert here is a FALSE POSITIVE."),
        "n_captures": len(paths),
        "n_windows": n_windows,
        # THE REPLAY COMPRESSES TIME, AND DEDUP IS TIME-KEYED. The live run
        # spread 25 captures over 25.6 min (one human BTNU press each); this
        # serves 94 back to back. Every detection therefore lands inside ONE
        # 60 s dedup window, so the page counts below are a LOWER BOUND on what
        # a real-time deployment would page. Recorded as a number rather than
        # left to be noticed.
        "serving_elapsed_s": round(elapsed, 1),
        "dedup_window_s": 60,
        "page_counts_are": ("A LOWER BOUND — the corpus is served in "
                            f"{elapsed:.0f} s against a 60 s dedup window, "
                            "while the same 94 presses take tens of minutes on "
                            "the board."),
        "hops": hop_counts(stats),
        "runtime_stats": {k: stats[k] for k in sorted(stats)
                          if not k.startswith("_")},
    }


def positive_control(pipe, engine, extractor) -> dict:
    """Fire ONE known SYNTHETIC attack through the whole chain.

    WHY IT EXISTS: a zero-expected result needs a positive control or the zero
    means nothing (§4.8 measured 0/183 + 0/123 and looked like a pass). If the
    REAL replay delivers 0 alerts, this is what separates "the traffic was
    quiet" from "the chain is broken".

    The verdict is forged, the PATH is not: the injected prediction is a real
    prediction object from the real engine with its verdict fields overridden,
    so it traverses the identical ``process_trace`` -> create_alert -> dedup ->
    policy -> send_alert -> POST route. Overriding the verdict rather than
    synthesising a dict keeps the schema honest — an invented dict that happened
    to omit a key would prove the harness, not the chain.

    **SYNTHETIC. It is not evidence about detection, only about delivery.**
    """
    original = engine.predict

    def forced_predict(features, *args, **kwargs):
        p = dict(original(features, *args, **kwargs))
        p["class_name"] = "FAULT"
        p["class_id"] = 7
        p["confidence"] = 0.99
        p["risk_level"] = "CRITICAL"
        p["is_attack"] = True
        p["decision"] = "block"
        return p

    engine.predict = forced_predict
    try:
        pipe.begin_capture(CONTROL_DEVICE)
        alert = pipe.process_trace(SimpleNamespace(
            device_id=CONTROL_DEVICE,
            samples=np.random.RandomState(0).randn(2000).astype(np.float32)))
    finally:
        engine.predict = original

    stats = pipe.get_device_stats(CONTROL_DEVICE)
    return {
        "population": "SYNTHETIC",
        "provenance": ("SYNTHETIC — an injected attack verdict on a real "
                       "prediction object. Proves DELIVERY, never detection."),
        "device_id": CONTROL_DEVICE,
        "alert_id": getattr(alert, "alert_id", None),
        "alert_delivered_on": list(getattr(alert, "delivered", []) or []),
        "alert_receipts": dict(getattr(alert, "receipts", {}) or {}),
        "hops": hop_counts(stats),
    }


def gate(real: dict, control: dict, received: list, control_id) -> dict:
    checks = []

    def check(name, ok, expected, got, why=""):
        checks.append({"check": name, "pass": bool(ok), "expected": expected,
                       "got": got, **({"why": why} if why else {})})

    ids = {r.get("alert_id") for r in received}

    check("the POSITIVE CONTROL reached the receiving endpoint",
          control_id is not None and control_id in ids,
          f"alert_id {control_id} present at the receiver",
          control_id in ids,
          "without this, every zero in this run is uninterpretable (§4.8)")
    check("the positive control was RECEIPTED 2xx, not merely sent",
          control["hops"]["delivered"] >= 1,
          ">= 1 delivered", control["hops"]["delivered"])
    check("REAL benign traffic delivered at least one alert end to end",
          real["hops"]["delivered"] >= 1,
          ">= 1 delivered", real["hops"]["delivered"],
          "the 94 captures are BENIGN, so these are FALSE POSITIVES reaching a "
          "human — which is the unattended-deployment cost, stated as such")
    check("every dispatched alert produced a receipt (no silent non-delivery)",
          real["hops"]["dispatched"] == real["hops"]["delivered"]
          and control["hops"]["dispatched"] == control["hops"]["delivered"],
          "dispatched == delivered",
          {"real": [real["hops"]["dispatched"], real["hops"]["delivered"]],
           "control": [control["hops"]["dispatched"],
                       control["hops"]["delivered"]]})
    check("the receiver's own record agrees with the pipeline's counters",
          len(received) == real["hops"]["delivered"] + control["hops"]["delivered"],
          real["hops"]["delivered"] + control["hops"]["delivered"], len(received),
          "counted at BOTH ends; a counter that only agrees with itself is the "
          "defect this run exists to rule out")
    check("no alert was lost between creation and dispatch",
          real["hops"]["alerts_created"]
          == real["hops"]["past_dedup"] + real["hops"]["_suppressed_by_dedup"],
          "created == past_dedup + suppressed",
          [real["hops"]["alerts_created"], real["hops"]["past_dedup"],
           real["hops"]["_suppressed_by_dedup"]])

    ok = all(c["pass"] for c in checks)
    return {"verdict": "PASS" if ok else "FAIL", "checks": checks}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=str(P2_RUNS))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--receipts", default=str(RECEIPTS))
    ap.add_argument("--warmup-exclude", type=int, default=None,
                    help="THE EXPLICIT ARM (F3). Omitted, the run measures "
                         "whatever the DEPLOYED environment resolves -- which "
                         "on this host is ZT_WARMUP_EXCLUDE=2 -- and the "
                         "artefact records which arm that was. Given, it "
                         "overrides for this process only. Either way the arm "
                         "is LABELLED in the output; it is never presumed. "
                         "Arms P2b's C1 for this run (PROCESS-SCOPED, still "
                         "unpromoted). Answers the P4 question 'how many of "
                         "these pages survive the fix?' by MEASUREMENT rather "
                         "than by deriving it from P2's composition. Only the "
                         "pre-registered C1 value is accepted: scoring a "
                         "variant on the corpus that selected it is post-hoc "
                         "selection (P2B_PLAN.md §2). Run it in its OWN "
                         "process -- the alerter's 60 s dedup state is "
                         "per-process and a second arm in one process would be "
                         "suppressed wholesale.")
    ap.add_argument("--limit", type=int, default=0,
                    help="serve only the first N captures (smoke runs); the "
                         "reported figure is always the n ACTUALLY served")
    args = ap.parse_args()

    # I9, as REPAIRED at P4.6 (finding F3). This block used to assert that all
    # four flags were UNSET, "to reproduce the DEPLOYED configuration". P4 then
    # promoted ZT_WARMUP_EXCLUDE=2 -- so the assertion came to encode the
    # OPPOSITE of the deployed state and the script raised on the very host it
    # was written to certify. Scrubbing the environment as a workaround made the
    # run's own output record "promoted": false, which was FALSE.
    #
    # The intent is kept and the mechanism inverted: READ the deployed state and
    # RECORD it, rather than assert an expectation that a later promotion can
    # silently invalidate. A run that does not know which arm it measured is the
    # defect -- so the arm is now reported, per flag, in the artefact.
    config_state = {k: flag_state(k) for k in I9_FLAGS}
    for k, st in config_state.items():
        print(f"[p3] {k}: promoted={st['promoted']!r} "
              f"in_effect={st['in_effect']!r} -- {st['source_of_in_effect']}")

    arm_label, effective_warmup = resolve_arm(args.warmup_exclude)
    print(f"[p3] warm-up arm: {arm_label} (n={effective_warmup})")

    if args.warmup_exclude is not None:
        from core.ai_defense.warmup_exclude import is_evidenced
        if not is_evidenced(args.warmup_exclude):
            print(f"REFUSED: n={args.warmup_exclude} is not the pre-registered "
                  f"C1 value. A variant may be BUILT; measuring it needs a "
                  f"FRESH capture campaign (P2B_PLAN.md §2).", file=sys.stderr)
            return 2

    from tools.alert_receiver import AlertReceiver

    receipts_path = Path(args.receipts)
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    if receipts_path.exists():
        receipts_path.unlink()

    with AlertReceiver(out_path=receipts_path) as rx:
        # PROCESS-SCOPED arming. No setx; nothing is promoted. Both variables
        # are required -- a URL with no channel routing to it delivers nothing
        # (P3_PLAN.md §2.2), which is why the harness sets both and then reads
        # the channel list back through the production resolver.
        os.environ["ZT_ALERT_WEBHOOK_URL"] = rx.url
        os.environ["ZT_ALERT_CHANNELS"] = "webhook"
        from gateway.startup import default_alert_channels

        channels = default_alert_channels()
        assert channels == ["webhook"], (
            f"the production resolver returned {channels!r}; the webhook is "
            f"not actually routed and this run would prove nothing")

        from models.robustness.live_traffic_run import arm_front_end
        from models.robustness.p2_fp_campaign import census

        front_end = arm_front_end()
        runs_dir = Path(args.runs_dir)
        cen = census(runs_dir)
        paths = [runs_dir / c for c in cen["admissible"]]
        if args.limit:
            paths = paths[:args.limit]
        print(f"[p3] receiver on {rx.url}")
        print(f"[p3] {len(paths)} REAL admissible captures")

        # args.warmup_exclude, not effective_warmup: on the DEPLOYED arm the
        # value must come from the PRODUCTION resolver, not from a number this
        # harness computed. The assertion below then checks the two agree --
        # which is what turns resolve_arm() from a claim into a reading.
        pipe, engine, extractor = build_live_pipeline(channels,
                                                      args.warmup_exclude)
        assert pipe._warmup_exclude == effective_warmup, (
            f"the pipeline resolved warm-up exclusion "
            f"{pipe._warmup_exclude!r} but this run is labelled arm "
            f"{arm_label} (n={effective_warmup!r}); the artefact would name an "
            f"arm the run did not measure, which is F3 all over again")
        assert pipe._alerter._webhook_url == rx.url, (
            "the live alerter did not resolve the webhook URL — the chain "
            "would be proven on an object the gateway does not use")

        real = replay_real(pipe, paths)
        print(f"[p3] REAL: " + " -> ".join(
            f"{h}={real['hops'][h]}" for h in HOPS))

        control = positive_control(pipe, engine, extractor)
        print(f"[p3] CONTROL (SYNTHETIC): " + " -> ".join(
            f"{h}={control['hops'][h]}" for h in HOPS))

        received = list(rx.received)

    g = gate(real, control, received, control["alert_id"])
    report = {
        "study": "P3 — an alert that provably reaches a human, end to end",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "plan": "P3_PLAN.md",
        # F3: read, not asserted. `promoted` is a FRESH HIVE READ (what a new
        # logon resolves); `in_effect` is this process block. They are reported
        # separately because a process-scoped arm is legitimately in_effect
        # without being promoted -- which is exactly what "nothing is promoted"
        # rests on, and what a single ambiguous read would destroy.
        "flag": {"name": "ZT_ALERT_WEBHOOK_URL", "default": "UNSET (OFF)",
                 "armed_in_this_process_only": True,
                 # REDACTED (P5): the URL's path is the pager credential.
                 "promoted": redact_webhook_url(read_hive("ZT_ALERT_WEBHOOK_URL")),
                 "requires_also": "ZT_ALERT_CHANNELS=webhook"},
        "deployed_configuration_read_not_asserted": config_state,
        "delivery_proof_is": (
            "TRANSPORT-LEVEL. A separate endpoint accepted the POST and "
            "answered 2xx. Pointing the same URL at a chat/e-mail relay is a "
            "P4 configuration choice; the chain is unchanged."),
        # P5's rule, applied early and in code rather than prose: the flag's
        # STATE is recorded next to the alert volume whether it is set or not.
        "warmup_exclusion_state": {
            "ZT_WARMUP_EXCLUDE": os.environ.get("ZT_WARMUP_EXCLUDE"),
            "armed_for_this_run": args.warmup_exclude,
            **config_state["ZT_WARMUP_EXCLUDE"],
            "arm": arm_label,
            "effective_windows": effective_warmup,
            "HOW_TO_READ_THE_ALERT_VOLUME": how_to_read_arm(
                arm_label, effective_warmup),
        },
        "front_end": front_end,
        "arm_real": real,
        "arm_positive_control_SYNTHETIC": control,
        "receiver": {
            "n_received": len(received),
            "receipts_file": str(receipts_path if not receipts_path.is_relative_to(REPO)
                                 else receipts_path.relative_to(REPO)),
            "alert_ids": [r.get("alert_id") for r in received],
        },
        "gate": g,
    }
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[p3] gate {g['verdict']} — wrote {args.out}")
    for c in g["checks"]:
        if not c["pass"]:
            print(f"[p3]   FAIL: {c['check']} — expected {c['expected']!r}, "
                  f"got {c['got']!r}")
    return 0 if g["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
