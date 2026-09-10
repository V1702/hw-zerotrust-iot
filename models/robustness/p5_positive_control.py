"""P5 Gate 4 — the positive control for the live run, through the REAL pager.

WHY THIS EXISTS
===============
P5's cohort is benign-only (the design has three inputs; no attack stimulus can
enter without a re-synthesis), so the expected page count is zero. A zero with
no positive control beside it cannot tell a quiet detector from a dead alert
chain -- the §4.8 mistake this project has made twice. So, BEFORE the benign
campaign, one page is forced through the identical deployed chain and must
reach the host's promoted pager.

WHAT IS FORCED, AND WHY IT IS ``window_alert``
----------------------------------------------
``ZT_ALERT_POLICY=consensus`` is promoted, and under it dispatch keys on
``window_alert`` ALONE; an ``is_attack``-forced control is INERT on this host
(E1 measured 1 detection, 0 alerts). So exactly one field is forged --
``window_alert=True`` -- on ONE real prediction of ONE real benign window. The
prediction object, the class, the confidence and ``is_attack`` stay whatever
the deployed engine said. ``is_attack`` is never forced.

The forced window is the first ADJUDICATED one of a signalled capture: windows
below ``ZT_WARMUP_EXCLUDE`` are served unforged first, so the page travels the
production shape (capture boundary -> warm-up -> adjudicated window) rather
than a blinded window no real campaign could page from.

A BENIGN CONTROL FOR THE VECTOR
-------------------------------
The same capture, every window, with ``window_alert`` and ``long_window_alert``
forced FALSE, on a second device. Expected delivery ZERO. Without it the one
delivered page cannot be attributed to the forged field.

WHAT IS AND IS NOT PROVEN
-------------------------
The deployed chain (process_trace -> policy -> create_alert -> dedup ->
send_alert -> POST) delivered one page to the host's promoted external webhook
and counted a 2xx. ONE END: the destination is third-party, so the only
independent confirmation is the phone in the operator's hand. The page is
SYNTHETIC -- device ``SYNTHETIC_P5_positive_control`` -- and is not a detection.
Its windows are on their own devices in their own process and never enter the
P5 benign denominator.

THE TOPIC IS A SECRET. It is read from the hive, compared, and never printed or
recorded; every log line is passed through a redacting sink.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.config.hive import read_hive                         # noqa: E402
from core.config.settings import ALL_DEPLOYMENT_FLAGS          # noqa: E402

OUT = REPO / "models" / "robustness" / "reports" / "p5_positive_control.json"
AUGUST = REPO / "vlsi" / "reports" / "live_traffic_runs"
POSITIVE_DEVICE = "SYNTHETIC_P5_positive_control"
NEGATIVE_DEVICE = "SYNTHETIC_P5_negative_control"
REDACTED = "<redacted>"


def seed_from_hive() -> str:
    """Every deployment flag FROM THE HIVE, never the inherited block.

    A process spawned from a shell that predates a ``setx`` carries a stale
    environment and reports the pager unset. Returns the URL for comparison
    only; the caller must never print it.
    """
    for f in ALL_DEPLOYMENT_FLAGS:
        v = read_hive(f)
        if v:
            os.environ[f] = v
        else:
            os.environ.pop(f, None)
    url = os.environ.get("ZT_ALERT_WEBHOOK_URL") or ""
    assert url, "ZT_ALERT_WEBHOOK_URL is not promoted in the hive; no pager"
    return url


def redact_logs(url: str) -> None:
    """Route loguru through a sink that strips the topic before it is written.

    ``alerter.py`` logs ``[webhook-><url>] DELIVERED`` on every page.
    """
    from loguru import logger

    logger.remove()
    logger.add(lambda m: sys.stderr.write(str(m).replace(url, REDACTED)),
               level="INFO", format="{time:HH:mm:ss} {level} {message}")


def pick_capture():
    """The first ADMISSIBLE committed August capture, by the unrelaxed bar."""
    from models.robustness.live_traffic_run import admissible

    for p in sorted(AUGUST.glob("run*.csv")):
        cen = admissible(p)
        if cen.get("admissible"):
            return p, cen
    raise SystemExit(f"no admissible capture under {AUGUST}")


def forge(engine, fields: dict, only_call: int | None = None):
    """Overwrite verdict fields on REAL predictions. Returns a restorer.

    ``only_call`` limits the forgery to the n-th call (0-based); every other
    call is returned untouched.
    """
    original = engine.predict
    calls = {"n": 0}

    def forged(features, *args, **kwargs):
        p = original(features, *args, **kwargs)
        i = calls["n"]
        calls["n"] += 1
        if only_call is None or i == only_call:
            p = dict(p)
            p.update(fields)
        return p

    engine.predict = forged
    return lambda: setattr(engine, "predict", original)


def main() -> int:
    url = seed_from_hive()
    redact_logs(url)

    from gateway.startup import default_alert_channels
    from models.robustness.alert_chain_run import build_live_pipeline, hop_counts
    from models.robustness.live_traffic_run import arm_front_end, windows_from_capture

    channels = default_alert_channels()
    assert channels == ["webhook"], (
        f"production resolver returned {channels!r}; the pager is not routed")
    assert os.environ.get("ZT_ALERT_POLICY") == "consensus"
    assert os.environ.get("ZT_WINDOW_ALERT") == "10:3"

    front_end = arm_front_end()
    pipe, engine, _ = build_live_pipeline(channels, None)
    armed = getattr(pipe._alerter, "_webhook_url", None) == url
    assert armed, "the LIVE alerter does not carry the hive's pager URL"
    warm = int(pipe._warmup_exclude or 0)

    path, cen = pick_capture()
    traces = windows_from_capture(path)

    # ---- POSITIVE: one real window, window_alert forged, nothing else ------ #
    pipe.begin_capture(POSITIVE_DEVICE)
    for row in traces[:warm]:                       # warm-up, unforged
        pipe.process_trace(SimpleNamespace(
            device_id=POSITIVE_DEVICE, samples=np.asarray(row, np.float32)))
    sink: list = []
    original = engine.predict

    def tapped(features, *a, **k):
        p = original(features, *a, **k)
        sink.append(dict(p))
        return p

    engine.predict = tapped
    restore = forge(engine, {"window_alert": True})
    t0 = time.perf_counter()
    try:
        alert = pipe.process_trace(SimpleNamespace(
            device_id=POSITIVE_DEVICE,
            samples=np.asarray(traces[warm], np.float32)))
    finally:
        restore()
        engine.predict = original
    page_ms = (time.perf_counter() - t0) * 1000.0
    real = sink[-1] if sink else {}
    pos_stats = pipe.get_device_stats(POSITIVE_DEVICE)
    pos = {
        "device_id": POSITIVE_DEVICE,
        "windows_served": warm + 1,
        "forced_window_index": warm,
        "forced_fields": {"window_alert": True},
        "is_attack_forced": False,
        "the_real_prediction_under_the_forgery": {
            k: real.get(k) for k in ("class_name", "confidence", "is_attack",
                                     "decision", "margin", "window_alert")},
        "warmup_blinded": int(pos_stats.get("warmup_blinded", 0)),
        "alert_id": getattr(alert, "alert_id", None),
        "delivered_on": list(getattr(alert, "delivered", []) or []),
        "process_trace_ms_for_the_paged_window": round(page_ms, 1),
        "hops": hop_counts(pos_stats),
    }

    # ---- NEGATIVE: the same capture, verdict forged to "no campaign" ------- #
    pipe.begin_capture(NEGATIVE_DEVICE)
    restore = forge(engine, {"window_alert": False, "long_window_alert": False})
    t0 = time.perf_counter()
    try:
        for row in traces:
            pipe.process_trace(SimpleNamespace(
                device_id=NEGATIVE_DEVICE, samples=np.asarray(row, np.float32)))
    finally:
        restore()
    neg_stats = pipe.get_device_stats(NEGATIVE_DEVICE)
    neg = {
        "device_id": NEGATIVE_DEVICE,
        "windows_served": int(traces.shape[0]),
        "forced_fields": {"window_alert": False, "long_window_alert": False},
        "is_attack_forced": False,
        "warmup_blinded": int(neg_stats.get("warmup_blinded", 0)),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "hops": hop_counts(neg_stats),
    }

    checks = [
        ("the positive control was ADJUDICATED, not a blinded window",
         pos["warmup_blinded"] == warm),
        ("the positive control dispatched exactly one page",
         pos["hops"]["dispatched"] == 1),
        ("the positive control was receipted 2xx (one end)",
         pos["hops"]["delivered"] == 1 and pos["hops"]["_delivery_failed"] == 0),
        ("the benign control for this vector dispatched NOTHING",
         neg["hops"]["dispatched"] == 0 and neg["hops"]["delivered"] == 0),
    ]
    verdict = "PASS" if all(ok for _, ok in checks) else "FAIL"
    report = {
        "study": "P5 Gate 4 — positive control through the REAL promoted pager",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "plan": "P5_LIVE_RUN_PLAN.md §B Gate 4",
        "what_reached_the_phone": (
            "ONE SYNTHETIC page from device SYNTHETIC_P5_positive_control. It is "
            "the positive control, NOT a detection: window_alert was forged on "
            "a real benign window. The benign campaign is a separate process "
            "and these windows are never in its denominator."),
        "counting": ("ONE END — `delivered` is the pipeline's own count of 2xx "
                     "receipts from a third-party endpoint. The independent "
                     "confirmation is the operator's phone."),
        "deployed_flags": {f: (("<redacted: armed>" if os.environ.get(f) else None)
                               if f == "ZT_ALERT_WEBHOOK_URL" else os.environ.get(f))
                           for f in ALL_DEPLOYMENT_FLAGS},
        "deployed_flags_source": "read from the HKCU hive, not the inherited block; "
                                 "ZT_BOARD_SERIAL is then set in-process by "
                                 "arm_front_end() by design",
        "live_alerter_carries_the_hive_url": armed,
        "url_recorded": "NO — the topic is a secret",
        "front_end": {k: front_end[k] for k in ("model_version", "model_path",
                                                "feature_version", "gain")},
        "source_capture": {"file": path.name, "census": cen,
                           "provenance": "committed August real-silicon capture, "
                                         "benign, read-only"},
        "arm_positive_control_SYNTHETIC": pos,
        "arm_benign_control_same_vector_SYNTHETIC": neg,
        "gate": {"verdict": verdict,
                 "checks": [{"check": c, "pass": bool(ok)} for c, ok in checks]},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(f"[p5-control] capture {path.name}; warm-up windows {warm}")
    print(f"[p5-control] POSITIVE hops {pos['hops']}  page cost "
          f"{pos['process_trace_ms_for_the_paged_window']} ms  "
          f"real verdict {pos['the_real_prediction_under_the_forgery']}")
    print(f"[p5-control] NEGATIVE hops {neg['hops']}")
    for c, ok in checks:
        print(f"[p5-control]   {'PASS' if ok else 'FAIL'}  {c}")
    print(f"[p5-control] gate {verdict} — wrote {OUT.relative_to(REPO)}")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
