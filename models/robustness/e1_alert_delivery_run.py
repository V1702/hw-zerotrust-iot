"""E1 — alert delivery to an EXTERNAL destination, receipted across a process
boundary, with a negative control and a priced dead endpoint.

WHAT THIS ADDS OVER P3 (``alert_chain_run.py``), WHICH ALREADY PASSED
====================================================================
P3 proved the chain with an :class:`~tools.alert_receiver.AlertReceiver`
constructed **inside the same interpreter** as the pipeline. That is a real
socket and a real 2xx, and it closed break C. But it leaves two things unproven
that a deployment turns on:

1. **The destination is a separate PROCESS.** In P3 the receiver's thread shares
   the pipeline's address space, so nothing rules out an accidental in-process
   coupling -- the same class of doubt that "in-process is necessary but not
   sufficient" named for the auth probes. Here the receiver is spawned with
   ``subprocess``, listens on a port this process never binds, and the count is
   read back **off its file on disk**, written by the other process.
2. **A benign NEGATIVE control.** P3's benign population is the 94 REAL
   captures, which *do* page (they are false positives, and that is the
   finding). So P3 has no arm in which delivery is expected to be **zero**.
   Without one, "2 delivered" cannot distinguish a working chain from a
   receiver that receipts anything at all, and the count at the far end is
   unfalsifiable.

THE THIRD ARM PRICES THE TRAP RATHER THAN RESTATING IT
------------------------------------------------------
``PRODUCTION_ENABLEMENT_PLAN.md`` §2 warns that "an armed URL at a *dead*
endpoint is worse than inert". That has always been prose. This run **measures**
it, in a subprocess whose ``ZT_ALERT_WEBHOOK_URL`` points at a closed port, and
reports two numbers: the wall-clock the serving loop pays per detection, and
whether ``readiness_report()`` still discloses ``alert delivery``. On Windows a
*refused* connection is not free -- the SYN is retried -- so the cost is
seconds, not microseconds.

WHAT IS PROVEN AND WHAT IS NOT
------------------------------
**TRANSPORT-LEVEL, and claimed as nothing more** -- exactly as P3 said. The
endpoint is a local receiver, so no human is paged. What is established is that
a detection in ``MonitoringPipeline.process_trace`` causes an HTTP POST that
leaves this process, is accepted and persisted by a different process, and is
counted as delivered only on a 2xx. Pointing the same variable at a chat relay
is a configuration change and nothing in the chain moves.

**NOTHING IS PROMOTED.** ``ZT_ALERT_WEBHOOK_URL`` and ``ZT_ALERT_CHANNELS`` are
set in this process (and in the arms' subprocesses) only; no ``setx`` is issued
by this file, and the localhost URL it uses must never be promoted -- see the
dead-endpoint arm for why.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.config.hive import flag_state, read_hive            # noqa: E402
from core.ai_defense.alert_webhook import redact_webhook_url   # noqa: E402
from models.robustness.alert_chain_run import (                # noqa: E402
    HOPS, I9_FLAGS, build_live_pipeline, hop_counts, replay_real, resolve_arm,
)

P2_RUNS = REPO / "vlsi" / "reports" / "p2_fp_runs"
OUT = REPO / "models" / "robustness" / "reports" / "e1_alert_delivery.json"
RECEIPTS = REPO / "logs" / "alert_receipts_e1.jsonl"

#: Distinct devices per arm. Dedup keys on ``(device_id, attack_type)`` with a
#: 60 s window, and every arm here runs inside one such window, so a shared
#: device would let one arm silently suppress another's alert and turn each
#: control into a coincidence.
CONTROL_DEVICE = "SYNTHETIC_positive_control_E1"
NEGATIVE_DEVICE = "SYNTHETIC_negative_control_E1"
DEAD_DEVICE = "SYNTHETIC_dead_endpoint_E1"
#: The CONTROL FOR THE NEGATIVE CONTROL: the same traces, the same path, no
#: forcing at all. Without it, the negative arm's zero is ambiguous between
#: "the verdict withheld the page" and "the input was inert" -- and the input
#: is NOT inert: these OOD noise windows page on their own (measured below).
UNFORCED_DEVICE = "SYNTHETIC_unforced_same_traces_E1"

#: A port nothing listens on. 1 is privileged and unbindable, so this cannot
#: accidentally find a real service on a developer's host.
DEAD_URL = "http://127.0.0.1:1/alert"

#: THE FORCED FIELD THAT ACTUALLY MATTERS IS ``window_alert``, NOT
#: ``is_attack``, AND THAT IS A FINDING ABOUT THE DEPLOYED HOST.
#: ``ZT_ALERT_POLICY=consensus`` is PROMOTED, and under it
#: ``alert_policy.should_dispatch`` returns ``bool(window_alert)`` --
#: ``is_attack`` is ignored for dispatch entirely. So P3's positive control,
#: which forces ``is_attack`` and leaves ``window_alert`` to the engine, is
#: **INERT on the deployed configuration**: it was written before
#: ZT_ALERT_POLICY was promoted, and it now measures a page that cannot happen.
#: Measured in this run's first smoke pass: 1 detection, 0 alerts created.
#: Forcing ``window_alert`` is therefore not a stronger forgery than P3's, it
#: is the *same* forgery aimed at the field the deployed policy reads.
ATTACK_VERDICT = {"class_name": "FAULT", "class_id": 7, "confidence": 0.99,
                  "risk_level": "CRITICAL", "is_attack": True,
                  "decision": "block", "window_alert": True}
BENIGN_VERDICT = {"class_name": "NO_ATTACK", "class_id": 0, "confidence": 0.99,
                  "risk_level": "LOW", "is_attack": False, "decision": "allow",
                  "window_alert": False, "long_window_alert": False}


def _force_verdict(engine, **fields):
    """Override the verdict fields of REAL predictions. Returns the original.

    The prediction object stays real and only the verdict is forged, so the
    alert traverses the identical ``process_trace`` -> create_alert -> dedup ->
    policy -> send_alert -> POST route. A synthesised dict would prove the
    harness instead of the chain (P3's reasoning, kept).
    """
    original = engine.predict

    def forced(features, *args, **kwargs):
        p = dict(original(features, *args, **kwargs))
        p.update(fields)
        return p

    engine.predict = forced
    return original


def synthetic_arm(pipe, engine, device, fields, n=1, seed=0):
    """Fire ``n`` windows with a forced verdict through the whole chain."""
    original = _force_verdict(engine, **fields)
    alerts = []
    t0 = time.perf_counter()
    try:
        pipe.begin_capture(device)
        rs = np.random.RandomState(seed)
        for _ in range(n):
            alerts.append(pipe.process_trace(SimpleNamespace(
                device_id=device,
                samples=rs.randn(2000).astype(np.float32))))
    finally:
        engine.predict = original
    elapsed_ms = (time.perf_counter() - t0) * 1000
    stats = pipe.get_device_stats(device)
    return {
        "device_id": device,
        "n_windows": n,
        "forced_verdict": fields,
        "process_trace_total_ms": round(elapsed_ms, 2),
        "process_trace_ms_per_window": round(elapsed_ms / max(n, 1), 2),
        "alert_ids": [getattr(a, "alert_id", None) for a in alerts],
        "delivered_on": [list(getattr(a, "delivered", []) or []) for a in alerts],
        "hops": hop_counts(stats),
    }


def unforced_arm(pipe, engine, device, n=25, seed=1):
    """The same traces as the negative arm, with NOTHING forced.

    This is the control for the control, and it is the arm that makes the
    negative arm mean anything. §4.8 measured 0/183 and 0/123 and looked like a
    pass, because a zero with no positive control beside it cannot distinguish
    a working guardrail from an absent one. The negative arm's zero has exactly
    that shape -- so the identical trace sequence is served here unforged, and
    if it pages, the negative arm's zero is attributable to the VERDICT rather
    than to a quiet input.
    """
    return synthetic_arm(pipe, engine, device, {}, n=n, seed=seed)


# --------------------------------------------------------------------------- #
# ARM 3 — the dead endpoint, run in its OWN process
# --------------------------------------------------------------------------- #
def run_dead_arm() -> dict:
    """Price an armed URL at a closed port. Invoked as ``--arm dead``.

    Its own process on purpose: the alerter is a memoised singleton that
    resolves ``ZT_ALERT_WEBHOOK_URL`` **at construction**, so reaching into a
    live alerter to swap the URL would measure an object the gateway never
    builds. A subprocess arms the environment the way a logon would and lets the
    production resolution path do the resolving.
    """
    os.environ["ZT_ALERT_WEBHOOK_URL"] = DEAD_URL
    os.environ["ZT_ALERT_CHANNELS"] = "webhook"

    from core.ai_defense.alert_webhook import WEBHOOK_TIMEOUT_S
    from gateway.startup import default_alert_channels, readiness_report

    channels = default_alert_channels()
    pipe, engine, _ = build_live_pipeline(channels, None)
    assert pipe._alerter._webhook_url == DEAD_URL, (
        "the live alerter did not resolve the dead URL; this arm would price "
        "an object the gateway does not use")

    arm = synthetic_arm(pipe, engine, DEAD_DEVICE, ATTACK_VERDICT, n=1)

    # THE PART THAT MATTERS MORE THAN THE LATENCY. ``alert_webhook_armed`` is
    # computed from the URL alone, so a syntactically-valid dead URL takes the
    # 'alert delivery' entry OUT of the degraded list while delivery still
    # reaches nobody -- F12/F15's rule violated by a value, not by code.
    rep = readiness_report()
    entries = [d for d in rep["degraded"] if d["capability"] == "alert delivery"]
    return {
        "arm": "DEAD ENDPOINT — an armed URL at a closed port",
        "url": DEAD_URL,
        "why_this_arm_exists": (
            "the plan calls a dead armed endpoint 'worse than inert'. This "
            "measures both halves of that claim: the serving-loop cost per "
            "detection, and whether readiness still says the pager is dead."),
        "serving_loop_cost_ms_per_detection": arm["process_trace_ms_per_window"],
        "webhook_timeout_s": WEBHOOK_TIMEOUT_S,
        "hops": arm["hops"],
        "readiness_still_discloses_alert_delivery": bool(entries),
        "readiness_alert_delivery_entries": entries,
        "n_degraded_entries": len(rep["degraded"]),
        "degraded_capabilities": [d["capability"] for d in rep["degraded"]],
        "ready": rep["ready"],
    }


# --------------------------------------------------------------------------- #
# ARMS 1+2 — the external receiver
# --------------------------------------------------------------------------- #
def start_external_receiver(port: int, receipts: Path) -> subprocess.Popen:
    """Spawn ``tools/alert_receiver.py`` as a SEPARATE OS PROCESS.

    Returns the handle; the caller must terminate it.
    """
    receipts.parent.mkdir(parents=True, exist_ok=True)
    if receipts.exists():
        receipts.unlink()
    return subprocess.Popen(
        [sys.executable, str(REPO / "tools" / "alert_receiver.py"),
         "--port", str(port), "--out", str(receipts)],
        cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True)


def wait_for_receipt(url: str, deadline_s: float = 20.0) -> dict:
    """Probe until the external receiver receipts, or give up and say so.

    Waiting on a **receipt** rather than on a fixed sleep: a sleep that was
    slightly too short would produce a delivery failure indistinguishable from
    a real one, which is the flake class this project has already paid for.
    """
    from core.ai_defense.alert_webhook import probe_destination

    t0 = time.time()
    last: dict = {}
    while time.time() - t0 < deadline_s:
        last = probe_destination(url, timeout=2.0)
        if last["reachable"]:
            last["waited_s"] = round(time.time() - t0, 2)
            return last
        time.sleep(0.5)
    last["waited_s"] = round(time.time() - t0, 2)
    return last


def read_receipts(path: Path) -> list[dict]:
    """The far end's own record, read off disk, written by the other process.

    The probe rows are dropped: they are marked, they are not alerts, and
    counting them would inflate the far-end total the gate cross-checks.
    """
    from core.ai_defense.alert_webhook import PROBE_MARKER

    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if row.get(PROBE_MARKER):
            continue
        rows.append(row)
    return rows


def gate(probe, real, pos, neg, unforced, dead, receipts) -> dict:
    checks = []

    def check(name, ok, expected, got, why=""):
        checks.append({"check": name, "pass": bool(ok), "expected": expected,
                       "got": got, **({"why": why} if why else {})})

    ids = {r.get("alert_id") for r in receipts}
    pos_ids = [i for i in pos["alert_ids"] if i]

    check("the EXTERNAL destination receipted a marked probe before any alert "
          "was armed",
          probe.get("reachable"), "a 2xx receipt",
          {"status": probe.get("status"), "latency_ms": probe.get("latency_ms")},
          "reachability is not inferable from a URL string; this is the "
          "pre-promotion gate the plan asks for")
    check("the POSITIVE control was written to the OTHER PROCESS's file",
          bool(pos_ids) and all(i in ids for i in pos_ids),
          f"alert_ids {pos_ids} present in {RECEIPTS.name}",
          sorted(i for i in ids if i in set(pos_ids)),
          "counted at the far end, off disk, by a process that shares no "
          "address space with the pipeline")
    check("the POSITIVE control was receipted 2xx, not merely dispatched",
          pos["hops"]["delivered"] >= 1, ">= 1 delivered",
          pos["hops"]["delivered"])
    check("the NEGATIVE control delivered NOTHING",
          neg["hops"]["dispatched"] == 0 and neg["hops"]["delivered"] == 0,
          "0 dispatched and 0 delivered",
          {"dispatched": neg["hops"]["dispatched"],
           "delivered": neg["hops"]["delivered"]},
          "without a zero-expected arm the far-end count cannot be falsified: "
          "a receiver that receipted anything would look identical")
    check("the NEGATIVE control put nothing in the receipts file",
          not any(r.get("device_id") == NEGATIVE_DEVICE for r in receipts),
          f"no {NEGATIVE_DEVICE} row",
          [r.get("alert_id") for r in receipts
           if r.get("device_id") == NEGATIVE_DEVICE])
    check("the NEGATIVE control's zero is attributable to the VERDICT, not to "
          "an inert input — the SAME traces page when NOT forged",
          unforced["hops"]["dispatched"] >= 1,
          ">= 1 dispatched from the identical trace sequence, unforged",
          unforced["hops"]["dispatched"],
          "this is the control FOR the control. §4.8's 0/183 looked like a "
          "pass for want of exactly this arm.")
    check("every dispatched alert produced a receipt, on EVERY arm (no silent "
          "non-delivery)",
          all(a["hops"]["dispatched"] == a["hops"]["delivered"]
              for a in (real, pos, neg, unforced)),
          "dispatched == delivered on all four arms",
          {name: [a["hops"]["dispatched"], a["hops"]["delivered"]]
           for name, a in (("real", real), ("positive", pos),
                           ("negative", neg), ("unforced", unforced))},
          "the REAL arm's page COUNT is a measurement of the deployed policy "
          "and is deliberately NOT gated — it is legitimately zero if "
          "ZT_ALERT_POLICY=consensus withholds every benign misfire, which "
          "would be a good result. What is gated is that nothing dispatched "
          "went undelivered.")
    total = sum(a["hops"]["delivered"] for a in (real, pos, neg, unforced))
    check("both ends agree on the total",
          len(receipts) == total, total, len(receipts),
          "a counter that only agrees with itself is the defect this arm "
          "exists to rule out")
    check("no alert was lost between creation and dispatch",
          real["hops"]["alerts_created"]
          == real["hops"]["past_dedup"] + real["hops"]["_suppressed_by_dedup"],
          "created == past_dedup + suppressed",
          [real["hops"]["alerts_created"], real["hops"]["past_dedup"],
           real["hops"]["_suppressed_by_dedup"]])

    if dead:
        check("a DEAD armed endpoint delivers nothing",
              dead["hops"]["delivered"] == 0, "0 delivered",
              dead["hops"]["delivered"])
        check("a DEAD armed endpoint costs the SERVING LOOP real time per "
              "detection",
              dead["serving_loop_cost_ms_per_detection"] > 100,
              "> 100 ms (dispatch is synchronous)",
              dead["serving_loop_cost_ms_per_detection"],
              "this is the measurement behind 'worse than inert'; a refused "
              "connection is not free on Windows")
        check("a DEAD armed endpoint SILENCES readiness' alert-delivery "
              "disclosure — RECORDED AS A DEFECT, NOT A PASS",
              not dead["readiness_still_discloses_alert_delivery"],
              "this check is INVERTED on purpose: it passes when readiness "
              "goes quiet, which is the F12/F15 violation being documented",
              dead["readiness_still_discloses_alert_delivery"],
              "alert_webhook_armed is computed from the URL alone, so a "
              "syntactically valid dead URL removes the entry while delivery "
              "still reaches nobody. THIS IS WHY THE LOCALHOST URL IS NOT "
              "PROMOTED.")

    ok = all(c["pass"] for c in checks)
    return {"verdict": "PASS" if ok else "FAIL", "checks": checks}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", choices=("main", "dead"), default="main",
                    help="'dead' is the self-invoked subprocess arm; you do "
                         "not normally pass it")
    ap.add_argument("--port", type=int, default=8971)
    ap.add_argument("--runs-dir", default=str(P2_RUNS))
    ap.add_argument("--receipts", default=str(RECEIPTS))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--limit", type=int, default=0,
                    help="serve only the first N captures (smoke runs); the "
                         "figure reported is always the n ACTUALLY served")
    ap.add_argument("--no-dead-arm", action="store_true")
    args = ap.parse_args(argv)

    if args.arm == "dead":
        print(json.dumps(run_dead_arm()))
        return 0

    # Read the deployed configuration; never assert it (P4.6 / F3).
    config_state = {k: flag_state(k) for k in I9_FLAGS}
    for k, st in config_state.items():
        print(f"[e1] {k}: promoted={st['promoted']!r} "
              f"in_effect={st['in_effect']!r} — {st['source_of_in_effect']}")
    arm_label, effective_warmup = resolve_arm(None)
    print(f"[e1] warm-up arm: {arm_label} (n={effective_warmup})")

    receipts_path = Path(args.receipts)
    url = f"http://127.0.0.1:{args.port}/alert"

    dead = None
    if not args.no_dead_arm:
        print("[e1] pricing the DEAD-ENDPOINT arm in its own process ...")
        proc = subprocess.run(
            [sys.executable, __file__, "--arm", "dead"],
            cwd=str(REPO), capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stdout[-2000:] + proc.stderr[-2000:], file=sys.stderr)
            print("[e1] the dead-endpoint arm FAILED to run; reported as such",
                  file=sys.stderr)
        else:
            dead = json.loads(proc.stdout.strip().splitlines()[-1])
            print(f"[e1] DEAD: {dead['serving_loop_cost_ms_per_detection']} ms "
                  f"per detection, delivered={dead['hops']['delivered']}, "
                  f"readiness still discloses="
                  f"{dead['readiness_still_discloses_alert_delivery']}")

    rx = start_external_receiver(args.port, receipts_path)
    try:
        probe = wait_for_receipt(url)
        print(f"[e1] external receiver probe: reachable={probe['reachable']} "
              f"status={probe['status']} after {probe.get('waited_s')} s")
        if not probe["reachable"]:
            print(f"[e1] the external receiver never receipted: "
                  f"{probe.get('error')}", file=sys.stderr)
            return 2

        # PROCESS-SCOPED arming; no setx anywhere in this file.
        os.environ["ZT_ALERT_WEBHOOK_URL"] = url
        os.environ["ZT_ALERT_CHANNELS"] = "webhook"
        from gateway.startup import default_alert_channels, readiness_report

        channels = default_alert_channels()
        assert channels == ["webhook"], (
            f"the production resolver returned {channels!r}; the webhook is "
            f"not routed and this run would prove nothing")

        from models.robustness.live_traffic_run import arm_front_end
        from models.robustness.p2_fp_campaign import census

        front_end = arm_front_end()
        runs_dir = Path(args.runs_dir)
        cen = census(runs_dir)
        paths = [runs_dir / c for c in cen["admissible"]]
        if args.limit:
            paths = paths[:args.limit]
        print(f"[e1] {len(paths)} REAL admissible captures -> {url}")

        pipe, engine, _ = build_live_pipeline(channels, None)
        assert pipe._alerter._webhook_url == url, (
            "the live alerter did not resolve the external URL — the chain "
            "would be proven on an object the gateway does not use")
        assert pipe._warmup_exclude == effective_warmup, (
            f"the pipeline resolved warm-up exclusion {pipe._warmup_exclude!r} "
            f"but this run is labelled arm {arm_label} "
            f"(n={effective_warmup!r}) — that is F3 again")

        real = replay_real(pipe, paths)
        print("[e1] REAL: " + " -> ".join(
            f"{h}={real['hops'][h]}" for h in HOPS))

        pos = synthetic_arm(pipe, engine, CONTROL_DEVICE, ATTACK_VERDICT, n=1)
        print("[e1] POSITIVE control: " + " -> ".join(
            f"{h}={pos['hops'][h]}" for h in HOPS))

        neg = synthetic_arm(pipe, engine, NEGATIVE_DEVICE, BENIGN_VERDICT,
                            n=25, seed=1)
        print("[e1] NEGATIVE control: " + " -> ".join(
            f"{h}={neg['hops'][h]}" for h in HOPS))

        # Same n, same seed, same trace sequence, NOTHING forced.
        unforced = unforced_arm(pipe, engine, UNFORCED_DEVICE, n=25, seed=1)
        print("[e1] UNFORCED (control for the control): " + " -> ".join(
            f"{h}={unforced['hops'][h]}" for h in HOPS))

        # Every POST is synchronous, so a receipt already implies the far end's
        # write; this is belt-and-braces before reading the file.
        time.sleep(0.5)
        receipts = read_receipts(receipts_path)
        armed_readiness = readiness_report()
    finally:
        rx.terminate()
        try:
            rx.wait(timeout=10)
        except subprocess.TimeoutExpired:            # pragma: no cover
            rx.kill()

    g = gate(probe, real, pos, neg, unforced, dead, receipts)
    report = {
        "study": "E1 — alert delivery to an EXTERNAL destination, receipted "
                 "across a process boundary",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "plan": "PRODUCTION_ENABLEMENT_PLAN.md §2",
        "gate_0_answer": ("(a) a local receiver on this host. The user chose "
                          "this deliberately for THIS session and asked for a "
                          "real webhook URL next session."),
        "delivery_proof_is": (
            "TRANSPORT-LEVEL, and claimed as nothing more. NO HUMAN WAS "
            "PAGED. What is proven: a detection inside "
            "MonitoringPipeline.process_trace causes an HTTP POST that leaves "
            "THIS process, is accepted and persisted by a DIFFERENT process, "
            "and is counted delivered only on a 2xx read back off that "
            "process's file."),
        "flag": {"name": "ZT_ALERT_WEBHOOK_URL",
                 "default": "UNSET (OFF)",
                 "armed_in_this_process_only": True,
                 # REDACTED (P5): the URL's path is the pager credential.
                 "promoted": redact_webhook_url(read_hive("ZT_ALERT_WEBHOOK_URL")),
                 "requires_also": "ZT_ALERT_CHANNELS=webhook",
                 "PROMOTION_HELD_BECAUSE": (
                     "the destination is 127.0.0.1. Promoting it would arm a "
                     "URL that is dead whenever the receiver is not running — "
                     "see arm_dead_endpoint: it delivers nothing, costs the "
                     "serving loop real time per detection, and REMOVES the "
                     "'alert delivery' entry from readiness. Held for a real "
                     "destination.")},
        "deployed_configuration_read_not_asserted": config_state,
        "warmup_arm": {"arm": arm_label, "effective_windows": effective_warmup,
                       **config_state["ZT_WARMUP_EXCLUDE"]},
        "front_end": front_end,
        "receiver": {
            "kind": "SEPARATE OS PROCESS (subprocess), not an in-process thread",
            "url": url,
            "pid": rx.pid,
            "probe": probe,
            "n_received": len(receipts),
            "receipts_file": str(receipts_path.relative_to(REPO)
                                 if receipts_path.is_relative_to(REPO)
                                 else receipts_path),
            "alert_ids": [r.get("alert_id") for r in receipts],
            "devices": sorted({r.get("device_id") for r in receipts
                               if r.get("device_id")}),
        },
        "arm_real_BENIGN_REAL_SILICON": real,
        "arm_positive_control_SYNTHETIC": pos,
        "arm_negative_control_SYNTHETIC": {
            "why_this_arm_exists": (
                "the only arm whose expected delivery count is ZERO. It is "
                "what makes the far-end count falsifiable."),
            **neg},
        "arm_unforced_same_traces_SYNTHETIC": {
            "why_this_arm_exists": (
                "THE CONTROL FOR THE NEGATIVE CONTROL. Identical n, seed and "
                "trace sequence to the negative arm, with no verdict forced. "
                "If this pages and the negative arm does not, the negative "
                "arm's zero is caused by the VERDICT and not by an inert "
                "input — which is the arm §4.8 lacked when 0/183 looked like "
                "a pass."),
            **unforced},
        "arm_dead_endpoint": dead,
        "FINDING_the_deployed_policy_ignores_is_attack": (
            "ZT_ALERT_POLICY=consensus is PROMOTED, and "
            "alert_policy.should_dispatch returns bool(window_alert) under it: "
            "is_attack plays NO part in dispatch. P3's positive control "
            "(alert_chain_run.positive_control) forces is_attack and leaves "
            "window_alert to the engine, so ON THE DEPLOYED HOST it is INERT — "
            "measured here at 1 detection, 0 alerts created, before this run's "
            "arms were re-aimed at window_alert. P3 passed honestly; the flag "
            "was promoted after it. Recorded, NOT fixed in P3's harness: "
            "changing what a closed run measured is not this item's business."),
        "readiness_with_the_live_receiver_armed": {
            "ready": armed_readiness["ready"],
            "n_degraded": len(armed_readiness["degraded"]),
            "degraded_capabilities": [d["capability"]
                                      for d in armed_readiness["degraded"]],
            "alert_delivery_entries": [
                d for d in armed_readiness["degraded"]
                if d["capability"] == "alert delivery"],
            "HOW_TO_READ": (
                "process-scoped. This is what readiness WOULD say with a live "
                "destination armed; the hive is untouched, so a new shell "
                "still reports the pager as degraded."),
        },
        "gate": g,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[e1] gate {g['verdict']} — wrote {args.out}")
    for c in g["checks"]:
        if not c["pass"]:
            print(f"[e1]   FAIL: {c['check']} — expected {c['expected']!r}, "
                  f"got {c['got']!r}")
    return 0 if g["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
