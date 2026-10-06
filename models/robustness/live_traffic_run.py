"""STANDING GOAL — the real board against the live gateway, on live traffic.

THE CONSUMER HALF of the live loop. The producer half is
``vlsi/syn/vivado/v84_ila_livetraffic.tcl``, which runs CONCURRENTLY in a Vivado
batch process, asks the operator for a BTNU press per arm, and appends one row to
``vlsi/reports/live_traffic_runs/timing.csv`` per arm. This process tails that
log and serves each fresh capture through the DEPLOYED decision path as it lands.

WHAT "LIVE" HONESTLY MEANS HERE, AND WHAT IT DOES NOT
----------------------------------------------------
The board cannot stream. ``v84_fpga_top``'s campaign FSM ends in ``S_DONE: ;``
(``vlsi/rtl/top/v84_fpga_top.sv:317``) — a TERMINAL state with no exit. One BTNU
press buys exactly 2048 encryptions = 711.6 ms of AES traffic
(``QUEUE_VOLUME_RESULT.md`` §cadence: 8688 cycles/encryption at 25 MHz), and then
the design is inert until the fabric is reconfigured. So this is a repeated

    arm -> human press -> 711.6 ms campaign -> JTAG readback -> score

cycle, NOT a wire. Three consequences are stated rather than buried:

  * The cadence is bounded by the OPERATOR'S FINGER and the JTAG link. Inference
    is 1.80 ms/window (``SERVING_LATENCY``, committed) against a multi-second
    cycle, so the detector is nowhere near the bottleneck and no throughput
    number here is a property of the detector.
  * ``windows_per_second`` measured inside a capture is SERVING THROUGHPUT of an
    already-acquired buffer — the §4.8 L4 trap. It is NOT an acquisition cadence
    and is never reported as one.
  * end-to-end latency is measured from ILA-FULL (the instant the last of the
    2048 encryptions was captured, logged as an absolute epoch by the producer)
    to the verdict. Everything before ILA-full is arming plus a human; there is
    no per-encryption timestamp probe in this bitstream and adding one would need
    a re-synthesis, which is out of scope.

THE FRONT-END IS ARMED THROUGH THE REGISTRY, AND THAT IS THE POINT
------------------------------------------------------------------
§4.8 L3 applied the affine front-end IN-PROCESS to the traces before serving
them, which proved the deployable regime but bypassed the live path's own
front-end. Measured at the start of THIS session, the live path had it OFF:
``describe()`` reported ``raw_frontend_active: false`` with both
``ZT_RAW_FRONTEND`` and ``ZT_BOARD_SERIAL`` unset, so
``resolve_raw_frontend_path()`` returned ``(None, "none")``. Serving real RO edge
counts that way is the known-degenerate RAW regime: benign FP **1.0**, 183/183
UNKNOWN (``TRIAGE_BAND_LIVE_RESULT.md`` L2).

So this run arms ``ZT_BOARD_SERIAL`` instead, and lets
``FeatureExtractor.extract`` apply the calibration itself, exactly as a fielded
capture host would. RAW windows go in; the LIVE extractor transforms them. That
makes ``config/boards.yaml`` and the D6 resolution order part of what is under
test rather than something worked around.

FLAG SCOPE — NOTHING IS PROMOTED. ``ZT_BOARD_SERIAL`` is set in ``os.environ``
inside THIS process only, before any cached singleton exists. No ``setx`` is run,
so the rollback is "the process exited" and the deployment ledger is unchanged.
This is the §4.8 L3 precedent and it is NOT a promotion. The user authorised
exactly this scope for this run. ``ZT_RAW_FRONTEND`` is never set: the explicit
path would win over the registry and would take the *source* under test away.

THE BAND IS LIVE NOW, AND THAT CHANGES WHAT A ZERO MEANS (2026-09-10)
---------------------------------------------------------------------
This docstring used to say ``ZT_TRIAGE_BAND`` and ``ZT_TRIAGE_PERSIST`` "stay
UNSET, so nothing can ever quarantine". Both were PROMOTED in the P4.7/P4.8
batch and are live in the registry hive (band ``0.0:0.20``, persist ``1``), so
that paragraph described a configuration this run no longer has.

The consequence is not cosmetic. Previously a queue depth of 0 was true BY
CONSTRUCTION -- no producer existed, so the reading was vacuous (the §4.8 L4
shape: a zero that means "never armed", not "inert"). With the band carried
into the run the queue CAN enqueue, so a depth of 0 is now a REAL measurement
of real benign silicon, and it is the expected one: the band measured 0/183
offline and 0/123 live, with real benign margins pinned at the ceiling. An
empty queue is reported as a confirmation -- but now as an EARNED one.

LABELLING — every trace served here is REAL SILICON, benign (Nexys A7-50T,
xc7a50t-1csg324, ONE board, JTAG serial 210292B578F2A, on-chip
power_proxy_sensor SIM_MODE=0). NO attack cohort is served: this run measures
what real benign traffic does to the deployed path, live. Nothing here speaks to
an attacked board — no such capture exists (the design has only 3 inputs, so no
attack stimulus can enter without a re-synthesis).

Run the CONSUMER FIRST so no capture lands unwatched::

    python models/robustness/live_traffic_run.py --follow
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.config.settings import ALL_DEPLOYMENT_FLAGS  # noqa: E402

RUNS = REPO / "vlsi" / "reports" / "live_traffic_runs"
OUT = REPO / "models" / "robustness" / "reports" / "live_traffic_run.json"
JSONL = REPO / "models" / "robustness" / "reports" / "live_traffic_windows.jsonl"

#: The one board with real-silicon evidence behind it (config/boards.yaml). The
#: registry REFUSES to guess: an unlisted serial is a readiness failure, because
#: one board's affine calibration applied to another inverts the defect it fixes.
BOARD_SERIAL = "210292B578F2A"
#: The bitstream every capture in RUNS came from (v84_ila.bit). The registry is
#: keyed by (serial, bitstream) since the R1 close-out; config/capture_identity.yaml.
BITSTREAM_SHA256 = "f0e5d376bc0b0e2c4f207f7f15540b728ad4d3eef99d55907311ad015556e10e"
DEVICE_ID = "nexys_a7_50t_real"
PORT = 8933

#: Bridge geometry — IDENTICAL to vlsi/sca/v5rs_bridge.py. Not re-tuned here: a
#: second copy of the windowing would be a second chance to get it wrong, and
#: every committed real-silicon figure assumes exactly these.
WIN_LEN, WIN_STRIDE = 128, 64

#: COMMITTED offline numbers, CITED for comparison and NEVER recomputed here
#: (the gate: no committed number is recomputed). Sources in the values.
OFFLINE = {
    "benign_fp_raw_frontend_183": {
        "value": 2 / 183,
        "as_written": "181 allow / 2 block of 183",
        "source": "TRIAGE_BAND_LIVE_RESULT.md L2, raw_frontend regime "
                  "(the deployable column); matched the domain_matched ORACLE exactly",
    },
    "benign_fp_v6_raw_frontend_213": {
        "value": 0.0094,
        "as_written": "FP 0.0094, 211/213 NO_ATTACK",
        "source": "core/sidechannel/feature_extractor.py class docstring, from "
                  "vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json",
    },
    "benign_fp_raw_regime_no_frontend": {
        "value": 1.0,
        "as_written": "183/183 UNKNOWN, margin 1.0, all block",
        "source": "TRIAGE_BAND_LIVE_RESULT.md L2, raw regime — the degenerate "
                  "column this run exists to avoid",
    },
    "margin_median": {"value": 0.999999,
                      "source": "TRIAGE_BAND_LIVE_RESULT.md — real benign margins "
                                "pinned at the ceiling"},
    "margin_p05": {"value": 0.999987, "source": "TRIAGE_BAND_LIVE_RESULT.md"},
    "margin_min": {"value": 0.4395, "source": "TRIAGE_BAND_LIVE_RESULT.md"},
    "band_quarantines_offline": {"value": 0, "as_written": "0/183, CI95 [0, 0.0200]",
                                 "source": "TRIAGE_BAND_LIVE_RESULT.md L2"},
    "band_quarantines_live": {"value": 0, "as_written": "0/123 fresh windows",
                              "source": "TRIAGE_BAND_LIVE_RESULT.md L3"},
    "inference_ms_per_window": {"value": 1.80,
                                "source": "serving_latency §2.2 — the TFLite demo "
                                          "path; h5/tflite equivalence proven on "
                                          "4667 traces"},
    "campaign_ms": {"value": 711.6,
                    "source": "QUEUE_VOLUME_RESULT.md §cadence — 2048 strobes x "
                              "8688 cycles at 25 MHz, DERIVED from the committed RTL"},
    "windows_per_s_at_stride_64": {
        "value": 44.96,
        "source": "QUEUE_VOLUME_RESULT.md §cadence — HARNESS cadence (UART-"
                  "throttled), explicitly NOT a fielded rate",
    },
}


# --------------------------------------------------------------------------- #
# arming — must happen before ANY cached singleton is built
# --------------------------------------------------------------------------- #
def arm_front_end(serial: str = BOARD_SERIAL,
                  bitstream_sha256: str = BITSTREAM_SHA256) -> dict:
    """Arm the RAW front-end via the D6 registry, process-scoped, and PROVE it.

    THE TRAP THIS EXISTS TO AVOID, measured twice in this project. §4.8 L3's
    first draft armed a band after ``get_inference_engine`` (an
    ``@lru_cache(maxsize=1)``) had already resolved it, so the engine kept the
    band it was born with and the run reported a 0 that meant "never armed"
    rather than "inert". The SAME shape applies to the front-end and on a
    DIFFERENT singleton: ``get_feature_extractor`` is also
    ``@lru_cache(maxsize=1)`` (``gateway/api/dependencies.py:187``) and
    ``FeatureExtractor.__init__`` resolves ``default_raw_frontend()`` ONCE at
    construction. Setting the env after that point is a silent no-op.

    So: set the env, drop BOTH caches, and then assert the front-end is live
    with the calibration constants the registry promises. An assert, not a log
    line — a run that serves real RO counts with the front-end off measures the
    degenerate raw regime and its benign FP is 1.0 by construction.
    """
    assert not os.environ.get("ZT_RAW_FRONTEND"), (
        "ZT_RAW_FRONTEND must stay unset: an explicit path wins over the "
        "registry (D6 resolution order) and would remove the source under test")
    os.environ["ZT_BOARD_SERIAL"] = serial
    os.environ["ZT_BITSTREAM_SHA256"] = bitstream_sha256

    from core.sidechannel import feature_extractor as fx
    from core.model_registry import describe
    from gateway.api import dependencies as deps

    deps.get_feature_extractor.cache_clear()
    deps.get_inference_engine.cache_clear()

    status = fx.raw_frontend_status()
    assert status["raw_frontend_active"] is True, (
        f"the front-end did NOT arm through the registry: {status}. Serving raw "
        f"RO edge counts this way is the degenerate regime (benign FP 1.0).")
    assert status["raw_frontend_source"] == "registry", (
        f"expected source 'registry' (ZT_BOARD_SERIAL), got {status!r}")
    assert status["raw_frontend_serial"] == serial

    # The live extractor, not a fresh one: this is the object that will serve.
    extractor = deps.get_feature_extractor()
    assert extractor.raw_frontend is not None, (
        "raw_frontend_status() says armed but the LIVE extractor singleton has "
        "no front-end — the cache was not dropped before it was built")
    d = describe()
    assert d["raw_frontend_active"] is True, (
        f"describe() disagrees with the extractor: {d}")
    return {
        "status": status,
        "describe_raw_frontend_active": d["raw_frontend_active"],
        "model_version": d["model_version"],
        "model_path": d["model_path"],
        "feature_version": d["feature_version"],
        "gain": extractor.raw_frontend.gain,
        "mu_dev": extractor.raw_frontend.mu_dev,
        "sd_eff": extractor.raw_frontend.sd_eff,
        "scope": "PROCESS-SCOPED os.environ only; no setx; rollback = process exit",
    }


# --------------------------------------------------------------------------- #
# P4.5 / Q1 — the alert chain, armed for the DURATION OF THE RUN
# --------------------------------------------------------------------------- #
def _flag_shown(flag: str):
    """A flag's value as the run artefact records it.

    P5 (2026-09-10): ``ZT_ALERT_WEBHOOK_URL`` went into ``deployed_flags``
    VERBATIM, and a push-relay URL's path is its credential. The state is still
    recorded (armed or null) -- only the secret half is not.
    """
    from core.ai_defense.alert_webhook import redact_webhook_url

    value = os.environ.get(flag)
    return redact_webhook_url(value) if flag == "ZT_ALERT_WEBHOOK_URL" else value


def arm_alert_webhook(receipts_path: Path):
    """Arm the webhook pair PROCESS-SCOPED at a receiver that lives for the run.

    P4 held ``ZT_ALERT_WEBHOOK_URL`` for exactly one reason: no durable endpoint
    existed on this host, and an armed URL at a DEAD destination is worse than
    inert -- dispatch is synchronous and blocks the serving loop up to 3 s per
    detection while it times out. That reason is discharged HERE, for the run's
    duration only, by starting the endpoint in-process: it cannot be dead,
    because this process owns it. **No ``setx``. The rollback is the process
    exiting**, exactly the ZT_BOARD_SERIAL precedent above.

    Three mitigations, copied verbatim from P3 because each one caught a real
    silent failure:

    1. **BOTH variables or nothing.** The pipeline's default channel list is
       ``["websocket"]``, so an armed URL that no channel routes to delivers
       NOTHING while looking armed. The channel list is read back through the
       PRODUCTION resolver (``gateway.startup.default_alert_channels``) and
       asserted -- not assumed from the value just written.
    2. **The LIVE alerter is asserted to carry the URL**, not a harness-local
       copy. ``get_alerter()`` is memoised, and building it before the env is
       set is break A: an alerter with no destination that still logs a line
       reading exactly like success.
    3. **Counted at BOTH ends.** The pipeline's own hop counters and the
       receiver's independent record must agree; a counter that only agrees
       with itself is the defect this exists to rule out.

    MUST be called BEFORE ``serve_on_a_thread()`` and BEFORE ``build_pipeline()``
    -- both construct alerter state from the environment.
    """
    from tools.alert_receiver import AlertReceiver

    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    if receipts_path.exists():
        receipts_path.unlink()
    rx = AlertReceiver(out_path=receipts_path)
    rx.__enter__()

    os.environ["ZT_ALERT_WEBHOOK_URL"] = rx.url
    os.environ["ZT_ALERT_CHANNELS"] = "webhook"

    from gateway.startup import default_alert_channels

    channels = default_alert_channels()
    assert channels == ["webhook"], (
        f"the PRODUCTION resolver returned {channels!r}: the webhook is not "
        f"actually routed and this run would deliver nothing while looking "
        f"armed (P3 break A). Both variables or neither.")

    from gateway.api.dependencies import get_alerter

    if hasattr(get_alerter, "cache_clear"):
        get_alerter.cache_clear()
    alerter = get_alerter()
    armed_url = getattr(alerter, "_webhook_url", None) or getattr(
        getattr(alerter, "_webhook", None), "url", None)
    assert armed_url == rx.url, (
        f"the LIVE alerter carries {armed_url!r}, not {rx.url!r} — it was built "
        f"before the environment was armed (get_alerter is memoised). Arming "
        f"after construction is a silent no-op.")

    return rx, {
        "url": rx.url,
        "channels_via_production_resolver": channels,
        "live_alerter_carries_the_url": True,
        "receipts_file": str(receipts_path),
        "scope": "PROCESS-SCOPED os.environ only; NO setx; the endpoint is "
                 "in-process so it cannot be dead. Rollback = process exit.",
        "why_this_is_not_a_promotion": (
            "P4 HELD this pair for want of a durable endpoint (P4_RESULT.md §3). "
            "Arming it for the duration of one run at an endpoint this process "
            "owns answers the question P4 could not, without changing what the "
            "host resolves for any other process."),
    }


# --------------------------------------------------------------------------- #
# the live gateway
# --------------------------------------------------------------------------- #
def serve_on_a_thread():
    """uvicorn in THIS process.

    ``IdentityManager`` is an in-process ``lru_cache`` singleton holding an
    in-memory root CA, so a separate client process could never mint a valid
    token (§4.8 L3). A real uvicorn server on a thread of this process is the
    proven topology, not a shortcut.
    """
    import uvicorn
    from gateway.api.main import app

    cfg = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(300):
        if getattr(server, "started", False):
            break
        time.sleep(0.1)
    if not getattr(server, "started", False):
        raise SystemExit("uvicorn did not start on a thread of this process")
    return server


def mint_token() -> tuple[str, float]:
    """A real token through the real auth route. Returns (token, expires_in)."""
    import httpx
    from gateway.api.dependencies import get_identity_manager

    cert_pem, _ = get_identity_manager().issue_device_cert(DEVICE_ID)
    r = httpx.post(f"http://127.0.0.1:{PORT}/api/v1/auth/device", json={
        "device_id": DEVICE_ID, "cert_pem": cert_pem.decode(),
        "puf_response": "01" * 32}, timeout=30)
    r.raise_for_status()
    body = r.json()
    return body["access_token"], float(body["expires_in"])


def refresh_token(token: str) -> tuple[str, float]:
    """Exchange a STILL-VALID token for a fresh one, through the real route.

    Raises on 401 — which is what happens if the caller waited for expiry
    instead of refreshing ahead of it.
    """
    import httpx

    r = httpx.post(f"http://127.0.0.1:{PORT}/api/v1/auth/refresh", json={
        "token": token}, timeout=30)
    r.raise_for_status()
    body = r.json()
    return body["access_token"], float(body["expires_in"])


class TokenCarrier:
    """One token, CARRIED across the whole run and refreshed before it expires.

    The bug this exists to kill: the run used to mint a bearer once and freeze
    it into a header dict. The dashboard probe runs at the very END of the run,
    and the last live run was 2116 s long against a 900 s token TTL, so every
    dashboard payload came back 401 — the operator view was never actually
    observed. Headers are therefore fetched PER REQUEST, not frozen.

    Refresh happens ``margin`` seconds AHEAD of expiry, because
    ``/api/v1/auth/refresh`` requires a still-valid token: waiting for the 401
    is already too late. The TTL is read from the auth response (``expires_in``)
    and never restated here — ``auth_engine.TOKEN_TTL_SECONDS`` is the one
    source of that number, and this class does not change it.

    A full re-mint survives only as a LIVENESS fallback, for a stall longer than
    an entire TTL. It is counted, and a non-zero count is an ANOMALY to report:
    the property being demonstrated is that a token can be *carried*, and a
    re-mint is precisely the thing that would paper over its failure.
    """

    def __init__(self, mint=mint_token, refresh=refresh_token,
                 clock=time.time, margin: float = 120.0):
        self._mint, self._refresh, self._clock = mint, refresh, clock
        self.margin = float(margin)
        self.mints = 0          # 1 is the expected value: the initial mint
        self.refreshes = 0
        self.remints = 0        # ANOMALY if > 0 — the carry failed
        self._token = ""
        self._expires_at = 0.0
        self._renew(initial=True)

    def _renew(self, initial: bool = False) -> None:
        now = self._clock()
        if initial:
            self._token, ttl = self._mint()
            self.mints += 1
        else:
            try:
                self._token, ttl = self._refresh(self._token)
                self.refreshes += 1
            except Exception:  # noqa: BLE001 — carried token already dead
                self._token, ttl = self._mint()
                self.remints += 1
        self._expires_at = now + float(ttl)

    def headers(self) -> dict:
        """Live headers. Refreshes first if the token is inside its margin."""
        self.keepalive()
        return {"Authorization": f"Bearer {self._token}",
                "X-Device-ID": DEVICE_ID}

    def keepalive(self) -> None:
        """Refresh if inside the margin. Call this on the run's own cadence.

        Refreshing only at the moment a header is needed is not enough on its
        own: this run's only authenticated request is the dashboard probe at the
        very end, so the token would be long dead by the time anything asked for
        it and the fallback re-mint would fire. Ticking this once per served
        capture (roughly every 85 s in the last live run, against a 900 s TTL)
        is what makes the carry real rather than nominal.
        """
        if self._clock() >= self._expires_at - self.margin:
            self._renew()

    def stats(self) -> dict:
        return {"mints": self.mints, "refreshes": self.refreshes,
                "remints": self.remints,
                "carried": self.remints == 0,
                "note": ("the one token was CARRIED across the run and refreshed "
                         "ahead of expiry" if self.remints == 0 else
                         f"ANOMALY: {self.remints} full re-mint(s) — the carried "
                         "token expired outright, so this run does NOT "
                         "demonstrate a carried token")}


def build_pipeline():
    """The LIVE objects, wired as ``gateway/startup.py`` wires them.

    P4.5/Q1 -- THIS DOCSTRING WAS FALSE FOR THE ALERT PATH, and the run that
    caught it is the reason the alert chain is now counted here at all.
    ``gateway/startup.py:368`` passes FOUR arguments:

        MonitoringPipeline(inference_engine=..., feature_extractor=...,
                           alerter=get_alerter_or_none(),
                           alert_channels=default_alert_channels())

    This function passed the first two. The consequence is the exact shape this
    project keeps finding: ``MonitoringPipeline`` falls back to
    ``self._channels = ["websocket"]`` and builds its OWN ``SecurityAlerter``.
    That self-built alerter DOES pick the webhook URL up from the environment,
    so it looks armed -- but ``send_alert(alert, ["websocket"])`` never routes
    to the webhook branch, and the run reported **dispatched 1, delivered 0,
    delivery_failed 0**: an alert that went nowhere with nothing recording a
    failure. The unroutable warning at ``monitoring_pipeline.py:61`` could not
    save it either, because that warning only fires for an INJECTED alerter and
    this one was self-built.

    So both are passed now, through the PRODUCTION resolvers, and the harness
    measures the product rather than a harness-shaped variant of it.
    """
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from gateway.api.dependencies import get_feature_extractor, get_inference_engine
    from gateway.startup import default_alert_channels, get_alerter_or_none

    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()
    extractor = get_feature_extractor()
    pipe = MonitoringPipeline(inference_engine=engine, feature_extractor=extractor,
                              alerter=get_alerter_or_none(),
                              alert_channels=default_alert_channels())
    return pipe, engine, extractor


def tap_predictions(engine, sink: list):
    """Pass-through recorder on the LIVE engine's predict().

    ``MonitoringPipeline.process_trace`` returns an ``Optional[Alert]``, not the
    prediction, but the margin distribution is one of the things this run has to
    report. Re-running inference to get it would report a SECOND inference, not
    the one that was served. So the served prediction is observed in place: the
    wrapper records and returns the identical object, changes no value, and adds
    no inference. Behaviour is untouched; only visibility changes.
    """
    original = engine.predict

    def recording_predict(features, *args, **kwargs):
        # *args/**kwargs are forwarded verbatim: P2b's `adjudicate=False` is a
        # keyword on the real predict(), and a tap that silently dropped it
        # would make a withheld window look adjudicated in the evidence file.
        p = original(features, *args, **kwargs)
        sink.append(p)
        return p

    engine.predict = recording_predict
    return original


# --------------------------------------------------------------------------- #
# captures -> windows
# --------------------------------------------------------------------------- #
def windows_from_capture(path: Path) -> np.ndarray:
    """One admissible capture CSV -> (B, 2000) RAW windows, front-end NOT applied.

    The front-end is deliberately left to the LIVE extractor (that is the whole
    point of arming ``ZT_BOARD_SERIAL``), so what leaves here is raw RO edge
    counts, DC ~2860.

    ORDER NOTE, since the offline bridge does it the other way round:
    ``v5rs_bridge`` transforms and then resamples; here the resample happens
    first and the extractor transforms second. Both operations are linear and
    the affine map is elementwise, so they COMMUTE exactly -- resample(affine(x))
    == affine(resample(x)) up to float rounding. The regime is the same one L2
    validated; only who applies it moved.

    Windowing is imported geometry (WIN_LEN 128 / WIN_STRIDE 64) and the
    ``dbg_strobe == "1"`` filter is the same one every consumer uses, so the
    trigger-position null can never reach a feature vector.
    """
    from models.robustness import real_trace_ood as rto

    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") == "1"]
    samp = np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)
    out = [samp[s:s + WIN_LEN]
           for s in range(0, len(samp) - WIN_LEN + 1, WIN_STRIDE)]
    if not out:
        return np.empty((0, rto.TRACE_LEN), dtype=np.float64)
    return rto.resample_to(np.stack(out).astype(np.float64), rto.TRACE_LEN)


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact binomial CI. ``0/n`` and ``n/n`` are handled at the boundaries."""
    from scipy.stats import beta

    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


# --------------------------------------------------------------------------- #
# the loop
# --------------------------------------------------------------------------- #
def score_capture(pipe, extractor, sink: list, path: Path,
                  t_full_epoch_ms: float) -> dict:
    """Serve every window of one capture through the deployed path, timed.

    Per-window latency is measured around ``process_trace``, which is
    extract (front-end + 88 features) -> predict -> decide -> alert. The
    end-to-end figure adds the acquisition tail in front of it: from ILA-FULL,
    through the JTAG readback and the CSV write and this process noticing, to the
    verdict. That is the number an operator waits for.
    """
    traces = windows_from_capture(path)
    n = int(traces.shape[0])
    before = len(sink)

    # P2b: signal the capture boundary. UNCONDITIONAL and harmless when
    # ZT_WARMUP_EXCLUDE is unset (it resets a counter nothing reads), because
    # the alternative -- signalling only when the flag is armed -- is how a
    # guardrail ends up armed in production with no producer, which is exactly
    # the §4.8 enqueue() defect. This is the PRODUCTION feeder: one CSV is one
    # BTNU press is one capture, so this is where the boundary genuinely is.
    pipe.begin_capture(DEVICE_ID)
    per_window_ms, e2e_ms, drift = [], [], 0

    t_start = time.perf_counter()
    for row in traces:
        t0 = time.perf_counter()
        pipe.process_trace(SimpleNamespace(
            device_id=DEVICE_ID, samples=np.asarray(row, dtype=np.float32)))
        t1 = time.perf_counter()
        per_window_ms.append((t1 - t0) * 1000.0)
        # ILA-full -> this verdict. Wall-clock epoch on both ends, so the two
        # processes need no shared monotonic clock.
        e2e_ms.append(time.time() * 1000.0 - t_full_epoch_ms)
        drift += int(bool(extractor.last_drift))
    elapsed = time.perf_counter() - t_start

    preds = sink[before:]
    margins = [float(p["margin"]) for p in preds]
    classes = Counter(p["class_name"] for p in preds)
    attacks = sum(1 for p in preds if p["is_attack"])
    decisions = Counter(p["decision"] for p in preds)
    win_alerts = sum(1 for p in preds if p["window_alert"])
    infer_ms = [float(p["inference_time_ms"]) for p in preds]

    return {
        "capture": path.name,
        "n_windows": n,
        "classes": dict(classes),
        "decisions": dict(decisions),
        "attacks": attacks,
        "window_alerts": win_alerts,
        "calib_drift_windows": drift,
        "margin_min": round(min(margins), 6) if margins else None,
        "margin_median": round(float(np.median(margins)), 6) if margins else None,
        "serving_elapsed_s": round(elapsed, 3),
        "per_window_ms_mean": round(float(np.mean(per_window_ms)), 3) if per_window_ms else None,
        "inference_ms_mean": round(float(np.mean(infer_ms)), 3) if infer_ms else None,
        "e2e_ms_first_window": round(e2e_ms[0], 1) if e2e_ms else None,
        "e2e_ms_last_window": round(e2e_ms[-1], 1) if e2e_ms else None,
        "_margins": margins,
        "_per_window_ms": per_window_ms,
        "_e2e_ms": e2e_ms,
        "_infer_ms": infer_ms,
    }


def admissible(path: Path) -> dict:
    """The UNRELAXED census bar, IMPORTED — never restated here.

    2048 stored rows with ``dbg_phase`` splitting exactly 1024/1024, from
    ``attacked_capture_s3_phase_split.admissibility()``: the same function that
    censused the canonical six. A capture that fails it is served NOWHERE and
    reported anyway.
    """
    from models.robustness.attacked_capture_s3_phase_split import admissibility

    try:
        return admissibility(path)
    except Exception as exc:  # a corrupted CSV is a RESULT, not a crash
        return {"capture": path.name, "admissible": False, "parse_error": str(exc),
                "rows_total": -1, "strobes": -1, "phase0": -1, "phase1": -1}


def duplicate_run_numbers(rows: list[dict]) -> dict:
    """G3 — the duplicate-block-index hazard, detected instead of survived.

    The consumer's ``seen`` set is keyed on the run number and the producer
    writes ``run<NN>.csv`` by name, so two blocks that start at the same index
    can overwrite a capture and hide a window — silently, in both processes.
    The standing-goal run hit exactly this (40 rows over run numbers 1-20) and
    audited clean only by luck. The producer now advances past a used index
    (`v84_ila_livetraffic.tcl`); this is the consumer's half, because a log
    written by an older producer is still readable by a newer consumer.

    Returns the duplicated numbers and, for each, whether the duplicates
    disagree — two rows for one number that both reached a readback is a real
    collision; a failed arm re-using the number is not.
    """
    by_run: dict[str, list[dict]] = {}
    for r in rows:
        by_run.setdefault(r.get("run", ""), []).append(r)
    dups = {}
    for run, rs in by_run.items():
        if len(rs) > 1:
            captured = [r for r in rs if r.get("t_csv_epoch_ms", "-1") not in ("", "-1")]
            dups[run] = {"rows": len(rs), "rows_with_a_readback": len(captured),
                         "collision": len(captured) > 1}
    return {"duplicated_run_numbers": dups,
            "any_collision": any(d["collision"] for d in dups.values()),
            "meaning": "collision=True means two DIFFERENT captures were written "
                       "to the same run<NN>.csv — one of them is gone. "
                       "collision=False means a number was re-used by an arm "
                       "that never produced a CSV, which is harmless."}


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def dashboard_snapshot(carrier: "TokenCarrier") -> dict:
    """What an OPERATOR sees, read over HTTP from the live server (P3).

    Takes the CARRIER, not a frozen header dict: this probe runs at the end of
    a run that can outlast the token TTL several times over.
    """
    import httpx

    base = f"http://127.0.0.1:{PORT}/api/v1/dashboard"
    snap: dict = {}
    for name, url in (("system_health", f"{base}/system_health"),
                      ("triage_overview", f"{base}/triage"),
                      ("triage_queue", f"{base}/triage/queue"),
                      ("metrics", f"{base}/metrics")):
        try:
            r = httpx.get(url, headers=carrier.headers(), timeout=30)
            snap[name] = {"http": r.status_code, "body": r.json()}
        except Exception as exc:  # noqa: BLE001 — a probe must not kill the run
            snap[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return snap


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=str(RUNS))
    ap.add_argument("--follow", action="store_true",
                    help="tail the producer's timing.csv and score captures as "
                         "they land (the live mode)")
    ap.add_argument("--idle-timeout", type=float, default=900.0,
                    help="stop following after this many seconds with no new arm")
    ap.add_argument("--poll-s", type=float, default=1.0)
    ap.add_argument("--queue-db", default=str(REPO / "models" / "robustness" /
                                              "reports" / "live_traffic_queue.sqlite"),
                    help="throwaway queue DB; never the deployed dashboard's")
    ap.add_argument("--out", default=str(OUT))
    # P5 (2026-09-10). The per-window file had NO flag: it was hard-coded to
    # the COMMITTED August `live_traffic_windows.jsonl`, which
    # margin_window_pairing / p2_fp_campaign / alert_policy_replay all read, and
    # it is opened "w" -- so a fresh run truncated committed evidence the moment
    # the consumer came up, whatever --runs-dir said. Same default, so the
    # default path is byte-identical; a new run points it somewhere new.
    ap.add_argument("--jsonl", default=str(JSONL),
                    help="per-window JSONL; NEVER the committed default for a "
                         "new run")
    ap.add_argument("--alert-webhook", action="store_true",
                    help="P4.5/Q1: arm the webhook pair PROCESS-SCOPED at an "
                         "in-process receiver that lives for the run, so the "
                         "alert chain is counted end to end instead of ending "
                         "in a log line. DEFAULT OFF, and OFF is byte-identical "
                         "(no env set, no receiver started). Never a setx.")
    ap.add_argument("--alert-receipts",
                    default=str(REPO / "models" / "robustness" / "reports" /
                                "live_traffic_receipts.jsonl"),
                    help="where the in-process receiver records what it got")
    args = ap.parse_args()

    d = Path(args.runs_dir)
    d.mkdir(parents=True, exist_ok=True)

    # The PROMOTED flags must be the ones actually in effect.
    #
    # WHY THIS TABLE GREW (2026-09-10). It used to pin three flags SET and then
    # assert ``ZT_TRIAGE_BAND``/``ZT_TRIAGE_PERSIST`` were UNSET "(nothing
    # promoted)". That was true when it was written and is FALSE now: both were
    # promoted in the P4.7/P4.8 batch and are live in the registry hive. The
    # assertion therefore crashed this run before it served a single window.
    #
    # The pin is NOT relaxed -- it is RE-ANCHORED to the deployment as it now
    # stands. The intent of the message below never changed: refuse to run
    # against a RECONFIGURED path. Two flags moved from "must be absent" to
    # "must equal the promoted value", which is the same demand aimed at the
    # current ledger. If the host's band is ever retuned this still fails
    # loudly -- that is the point, and no threshold is being chosen here.
    for k, v in (("ZT_MODEL_VERSION", "v6"), ("ZT_WINDOW_ALERT", "10:3"),
                 ("ZT_TRIAGE_UI", "1"), ("ZT_TRIAGE_BAND", "0.0:0.20"),
                 ("ZT_TRIAGE_PERSIST", "1")):
        assert os.environ.get(k) == v, (
            f"{k}={os.environ.get(k)!r}, expected {v!r} — this run must exercise "
            f"the DEPLOYED decision path, not a reconfigured one")

    front_end = arm_front_end()

    # P4.5/Q1. ORDER IS THE WHOLE GAME: this must precede serve_on_a_thread()
    # and build_pipeline(), both of which construct alerter state from the
    # environment. get_alerter() is @lru_cache(maxsize=1), so arming after it
    # has been built is a silent no-op that still logs like success (P3 break A).
    # NOT "reaches NOBODY" any more. ``ZT_ALERT_WEBHOOK_URL`` was promoted on
    # 2026-09-10 and points at a REAL external pager, so with --alert-webhook
    # OFF this run pages a human for real. The URL is a SECRET (possession of
    # the topic IS the authorisation to publish to it) and is never recorded
    # here -- only WHETHER one is armed, and read back through the PRODUCTION
    # channel resolver rather than the raw env, because an armed URL that no
    # channel routes to delivers nothing while looking armed (P3 break A).
    from gateway.startup import default_alert_channels as _dac

    _live_url = bool(os.environ.get("ZT_ALERT_WEBHOOK_URL"))
    _live_routed = _dac() == ["webhook"]
    rx, alert_arm = None, {
        "armed": False,
        "harness_receiver": False,
        "host_webhook_armed": _live_url,
        "host_webhook_routed": _live_routed,
        "reaches": (
            "A REAL EXTERNAL PAGER promoted on this host. --alert-webhook was "
            "NOT passed, so the harness started no receiver and did not "
            "override the host's destination: every page below leaves this "
            "machine and reaches a person. The endpoint is third-party, so "
            "this process cannot observe it and there is NO both-ends check "
            "for this run -- delivery is counted at the pipeline end only."
            if (_live_url and _live_routed) else
            "NOBODY — no webhook is armed and routed on this host, so a page "
            "costs a log line. Pass --alert-webhook to count the chain end to "
            "end against an in-process receiver."),
        "url_recorded": ("NO — the topic URL is a secret and is deliberately "
                         "not written to this artefact."),
    }
    if args.alert_webhook:
        rx, arm = arm_alert_webhook(Path(args.alert_receipts))
        alert_arm = {"armed": True, **arm}

    # A dedicated DB so the deployed dashboard's queue is never contaminated.
    from gateway.db import migrate as migrate_mod
    Path(args.queue_db).parent.mkdir(parents=True, exist_ok=True)
    Path(args.queue_db).unlink(missing_ok=True)
    os.environ["ZT_QUEUE_DB"] = args.queue_db
    assert migrate_mod.apply_sqlite(args.queue_db) is True

    server = serve_on_a_thread()
    carrier = TokenCarrier()
    pipe, engine, extractor = build_pipeline()
    sink: list = []
    tap_predictions(engine, sink)

    report: dict = {
        "study": "STANDING GOAL — the real board served through the LIVE gateway, "
                 "live, in real time",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "provenance": {
            "substrate": "REAL SILICON — Nexys A7-50T (xc7a50t-1csg324), JTAG "
                         f"serial {BOARD_SERIAL}, on-chip power_proxy_sensor "
                         "SIM_MODE=0. ONE BOARD.",
            "cohort": "BENIGN ONLY. No attack traces are served — the design has "
                      "3 inputs, so no attack stimulus can enter without a "
                      "re-synthesis (ATTACKED_CAPTURE_RESULT.md).",
            "label": "REAL, not synthetic. The affine calibration is benign-only "
                     "and attack-blind.",
        },
        # P4.5/Q3: ALL EIGHTEEN states, set or unset -- the four live on this
        # host and the fourteen deliberately held. This used to record four,
        # which left the artefact unable to answer "what else was set?" without
        # trusting a note written somewhere else. An absent flag is a fact about
        # the run, not an absence of one.
        "deployed_flags": {
            **{f: _flag_shown(f) for f in ALL_DEPLOYMENT_FLAGS},
            # P2b. Kept EXPLICIT as well as covered by the inventory above --
            # same value, deliberate redundancy:
            # test_the_live_run_records_the_flag_STATE_either_way pins this
            # exact line, and this is the one flag P5 must never be ambiguous
            # about. The pin stays satisfied without being weakened.
            "ZT_WARMUP_EXCLUDE": os.environ.get("ZT_WARMUP_EXCLUDE"),
        },
        "deployed_flags_are": (
            f"ALL {len(ALL_DEPLOYMENT_FLAGS)} deployment flags, recorded whether "
            f"SET or UNSET (core.config.settings.ALL_DEPLOYMENT_FLAGS). null "
            f"means the flag was not set anywhere this process could see."),
        "front_end": front_end,
        "alert_arming": alert_arm,
        "band": (
            f"ZT_TRIAGE_BAND={os.environ.get('ZT_TRIAGE_BAND')!r} "
            f"ZT_TRIAGE_PERSIST={os.environ.get('ZT_TRIAGE_PERSIST')!r} — read "
            f"from the environment, NOT asserted from a note. Both are "
            f"PROMOTED on this host, so the band IS carried into this run and "
            f"the queue can genuinely enqueue. A depth of 0 is therefore a "
            f"REAL reading of real benign silicon (expected: 0/183 offline + "
            f"0/123 live, margins pinned at the ceiling), not the vacuous "
            f"zero of a band that was never armed."),
        "loop": {
            "shape": "arm -> HUMAN BTNU press -> 711.6 ms campaign -> JTAG "
                     "readback -> score. S_DONE is terminal, so one press = one "
                     "2048-encryption campaign and no more.",
            "bottleneck_expected": "JTAG readback + reprogram + the human press. "
                                   "Inference is 1.80 ms/window (committed).",
        },
        "offline_reference": OFFLINE,
        "captures": [],
        "inadmissible": [],
    }

    seen: set[str] = set()
    t_last = time.time()
    jsonl = open(args.jsonl, "w", encoding="utf-8")

    print("=== LIVE traffic run — consumer up ===")
    print(f"  front-end ARMED via registry: gain {front_end['gain']:.6f} "
          f"mu_dev {front_end['mu_dev']}")
    print(f"  model {front_end['model_path']}  feature_version "
          f"{front_end['feature_version']}")
    print(f"  gateway on http://127.0.0.1:{PORT}  dashboard "
          f"/api/v1/dashboard/triage")
    print(f"  watching {d}  (idle timeout {args.idle_timeout:.0f}s)")
    print("  START THE PRODUCER NOW, in another shell, from vlsi/:")
    print("    vivado -mode batch -log lt.log -journal lt.jou \\")
    print("      -source syn/vivado/v84_ila_livetraffic.tcl -tclargs 20 1 1 10 20")

    while True:
        # The token is CARRIED, and it is ticked on the POLL cadence -- not on
        # the served-capture cadence. ILA yield is ~31 %, so a streak of
        # inadmissible captures (or an operator stall between good ones) would
        # otherwise stop the tick, kill the token, and make the final dashboard
        # probe take the re-mint fallback. That would print an auth ANOMALY on a
        # run whose carry logic was fine -- a false negative against the exact
        # claim this carrier exists to support.
        carrier.keepalive()

        rows = [r for r in read_log(d / "timing.csv")
                if r.get("outcome") in ("CAPTURED", "RECOVERED")]
        fresh = [r for r in rows if r["run"] not in seen]

        for r in fresh:
            seen.add(r["run"])
            path = d / f"run{r['run']}.csv"
            if not path.exists():
                report["inadmissible"].append(
                    {"run": r["run"], "why": "log row present but no CSV on disk"})
                continue
            cen = admissible(path)
            if not cen.get("admissible"):
                cen["served"] = False
                cen["why_not_served"] = (
                    "failed the UNRELAXED 1024/1024 census bar; reported, never "
                    "served, and the bar is not relaxed for it")
                report["inadmissible"].append(cen)
                print(f"  [{r['run']}] INADMISSIBLE rows={cen.get('rows_total')} "
                      f"strobes={cen.get('strobes')} "
                      f"phase={cen.get('phase0')}/{cen.get('phase1')} — not served")
                t_last = time.time()
                continue

            t_full = float(r.get("t_full_epoch_ms") or -1)
            res = score_capture(pipe, extractor, sink, path, t_full)
            res["census"] = cen
            res["arm_log"] = r
            res["e2e_measurable"] = t_full > 0
            report["captures"].append(res)
            jsonl.write(json.dumps({k: v for k, v in res.items()
                                    if not k.startswith("_")}) + "\n")
            jsonl.flush()
            print(f"  [{r['run']}] SERVED {res['n_windows']} windows  "
                  f"classes={res['classes']}  attacks={res['attacks']}  "
                  f"win_alerts={res['window_alerts']}  "
                  f"margin_min={res['margin_min']}  "
                  f"e2e_first={res['e2e_ms_first_window']}ms  "
                  f"infer={res['inference_ms_mean']}ms/win")
            t_last = time.time()

        if not args.follow:
            break
        if time.time() - t_last > args.idle_timeout:
            print(f"\n  idle {args.idle_timeout:.0f}s with no new arm — stopping.")
            break
        time.sleep(args.poll_s)

    jsonl.close()

    # ---------------------------- aggregate -------------------------------- #
    served = report["captures"]
    n = sum(c["n_windows"] for c in served)
    margins = [m for c in served for m in c["_margins"]]
    per_win = [t for c in served for t in c["_per_window_ms"]]
    e2e = [t for c in served for t in c["_e2e_ms"] if c["e2e_measurable"]]
    infer = [t for c in served for t in c["_infer_ms"]]
    attacks = sum(c["attacks"] for c in served)
    win_alerts = sum(c["window_alerts"] for c in served)
    drift = sum(c["calib_drift_windows"] for c in served)
    classes: Counter = Counter()
    decisions: Counter = Counter()
    for c in served:
        classes.update(c["classes"])
        decisions.update(c["decisions"])

    def pct(xs, q):
        return round(float(np.percentile(xs, q)), 3) if xs else None

    # ---- P4.5/Q2: the FP rate is over ADJUDICATED windows, not served ------ #
    # THE DEFECT THIS FIXES (P45_RESULT.md F2): with ZT_WARMUP_EXCLUDE
    # promoted, `windows_blinded` windows were INFERRED but never adjudicated.
    # They cannot be false positives -- `is_attack` is forced False on a
    # withheld window (inference_engine.py:204) -- so leaving them in the
    # denominator understates the rate by construction, and made the headline
    # number comparable to no committed figure (2/2914 vs P2b's 2/2726).
    # Worse, HOW_TO_READ_THE_FP_RATE already CLAIMED the adjudicated
    # denominator, so the artefact contradicted itself.
    #
    # With the flag UNSET, blinded == 0 and adjudicated == served, so this is
    # BYTE-IDENTICAL on the default path -- pinned by test.
    stats_now = pipe.get_device_stats(DEVICE_ID)
    blinded = int(stats_now.get("warmup_blinded", 0))
    adjudicated = n - blinded
    fp_lo, fp_hi = clopper_pearson(attacks, adjudicated) if adjudicated else (None, None)
    report["aggregate"] = {
        "captures_served": len(served),
        "windows_served": n,
        # The denominator, made explicit so the rate is auditable from the
        # artefact alone rather than re-derived from two other blocks.
        "windows_adjudicated": adjudicated,
        "windows_blinded": blinded,
        "classes": dict(classes),
        "decisions": dict(decisions),
        "benign_false_positives": attacks,
        "benign_fp_rate": round(attacks / adjudicated, 6) if adjudicated else None,
        "benign_fp_ci95_clopper_pearson": [
            round(fp_lo, 6) if fp_lo is not None else None,
            round(fp_hi, 6) if fp_hi is not None else None],
        "benign_fp_denominator": "ADJUDICATED windows (served - blinded)",
        # Kept for continuity with the pre-P4.5 artefacts, which used this
        # denominator as the headline. Equal to `benign_fp_rate` whenever the
        # warm-up exclusion is unset.
        "benign_fp_rate_all_served": round(attacks / n, 6) if n else None,
        "fp_definition": "a benign window the DEPLOYED path called an attack "
                         "(is_attack, i.e. class != NO_ATTACK at the deployed "
                         "confidence threshold) — the same definition as the "
                         "v5rs specificity_no_attack column. The denominator is "
                         "ADJUDICATED windows: a window whose verdict was "
                         "WITHHELD was never judged and cannot be a false "
                         "positive, so counting it would understate the rate.",
        "window_alerts_10_3": win_alerts,
        # ---- P2b: the warm-up exclusion, reported EITHER WAY ---------------- #
        # The failure this block exists to prevent: P2b BUILT the warm-up
        # exclusion and proved it takes the REAL benign FP rate from 0.480 % to
        # 0.073 %, but it ships DEFAULT OFF and deployment is batched at P4. So
        # a live run made with the flag UNSET will show the window-0 DPA false
        # positives again — NOT because the fix failed, but because it was never
        # turned on. Recording the flag state next to the rate is what keeps
        # those two readings apart.
        "warmup_exclusion": {
            "flag": "ZT_WARMUP_EXCLUDE",
            "value": os.environ.get("ZT_WARMUP_EXCLUDE"),
            "active": bool(os.environ.get("ZT_WARMUP_EXCLUDE")),
            "windows_blinded": pipe.get_device_stats(DEVICE_ID).get(
                "warmup_blinded", 0),
            "withheld_detections": pipe.get_device_stats(DEVICE_ID).get(
                "warmup_suppressed_detections", 0),
            "capture_boundaries_signalled": pipe.get_device_stats(
                DEVICE_ID).get("warmup_captures_seen", 0),
            "HOW_TO_READ_THE_FP_RATE": (
                "UNSET: the rate above includes window-0 misfires that P2b's "
                "exclusion is built to remove. Do NOT read them as C1 failing "
                "or as an unfixed defect — read them as the fix being unpromoted "
                "(P2B_WARMUP_EXCLUSION_RESULT.md; adoption is a P4 decision). "
                "SET: `benign_fp_rate` is over ADJUDICATED windows only "
                "(`windows_adjudicated` = `windows_served` - `windows_blinded`); "
                "`windows_blinded` were inferred but not judged, and "
                "`withheld_detections` is what those blinded windows would have "
                "said. `benign_fp_rate_all_served` divides by every served "
                "window instead and is kept only for continuity with artefacts "
                "written before P4.5 — it UNDERSTATES the rate whenever the flag "
                "is armed. A capture-boundary count of 0 while the flag is set "
                "means the feeder never signalled and the exclusion was INERT."),
        },
        "quarantine_decisions": decisions.get("quarantine", 0),
        "calib_drift_windows": drift,
        "margin": {"min": round(min(margins), 6) if margins else None,
                   "p05": pct(margins, 5), "median": pct(margins, 50),
                   "max": round(max(margins), 6) if margins else None},
        "latency_per_window_ms": {"mean": round(float(np.mean(per_win)), 3) if per_win else None,
                                  "p50": pct(per_win, 50), "p95": pct(per_win, 95),
                                  "max": round(max(per_win), 3) if per_win else None},
        "inference_ms": {"mean": round(float(np.mean(infer)), 3) if infer else None,
                         "p50": pct(infer, 50), "p95": pct(infer, 95)},
        "e2e_capture_to_verdict_ms": {
            "n": len(e2e),
            "min": round(min(e2e), 1) if e2e else None,
            "p50": pct(e2e, 50), "p95": pct(e2e, 95),
            "max": round(max(e2e), 1) if e2e else None,
            "definition": "ILA-FULL (last of 2048 encryptions captured, absolute "
                          "epoch from the producer) -> this window's verdict. "
                          "Includes the JTAG readback, the CSV write, this "
                          "process noticing, and every window queued ahead of it.",
        },
    }
    # ---- P1: where the time actually goes, from the producer's own log ----- #
    # Every figure here is MEASURED this session. The 711.6 ms campaign is the
    # one DERIVED number and is cited, not recomputed.
    full_log = read_log(d / "timing.csv")
    # G3: audited, not assumed. The standing-goal run's clean audit was luck.
    report["arm_log_audit"] = duplicate_run_numbers(full_log)
    arm_rows = [r for r in full_log if r.get("outcome") in ("CAPTURED", "RECOVERED")]

    def nums(rows, key):
        out = []
        for r in rows:
            try:
                v = float(r.get(key, -1))
            except (TypeError, ValueError):
                continue
            if v >= 0:
                out.append(v)
        return out

    readback_ms = [float(r["t_csv_epoch_ms"]) - float(r["t_full_epoch_ms"])
                   for r in arm_rows
                   if float(r.get("t_full_epoch_ms") or -1) > 0
                   and float(r.get("t_csv_epoch_ms") or -1) > 0]
    fulls = sorted(float(r["t_full_epoch_ms"]) for r in arm_rows
                   if float(r.get("t_full_epoch_ms") or -1) > 0)
    cycle_s = [(b - a) / 1000.0 for a, b in zip(fulls, fulls[1:])]
    outcomes = Counter(r["outcome"] for r in full_log)
    presses = sum(outcomes.get(o, 0) for o in ("CAPTURED", "CORRUPTED", "RECOVERED"))

    report["timing_breakdown"] = {
        "arms_attempted": len(full_log),
        "outcomes": dict(outcomes),
        "presses_spent": presses,
        "arms_skipped_before_a_press": len(full_log) - presses,
        "admissible_captures": len(served),
        "yield_per_press": round(len(served) / presses, 4) if presses else None,
        "arm_to_trig_ms": {"note": "arming -> first strobe: this is the HUMAN "
                                   "reaction time, not the machine",
                           "p50": pct(nums(arm_rows, "arm_to_trig_ms"), 50),
                           "min": min(nums(arm_rows, "arm_to_trig_ms"), default=None),
                           "max": max(nums(arm_rows, "arm_to_trig_ms"), default=None)},
        "trig_to_full_ms": {"note": "first strobe -> ILA full. This is the CAMPAIGN "
                                    "itself and should land near the DERIVED 711.6 "
                                    "ms; a large excess means the poll, not the FSM.",
                            "p50": pct(nums(arm_rows, "trig_to_full_ms"), 50),
                            "min": min(nums(arm_rows, "trig_to_full_ms"), default=None),
                            "max": max(nums(arm_rows, "trig_to_full_ms"), default=None),
                            "derived_reference_ms": OFFLINE["campaign_ms"]["value"]},
        "jtag_readback_ms": {"note": "ILA full -> CSV closed on disk: the JTAG "
                                     "upload of 2048 samples x 5 probes at 1 MHz. "
                                     "Expected to DOMINATE the machine side.",
                             "p50": pct(readback_ms, 50),
                             "min": round(min(readback_ms), 1) if readback_ms else None,
                             "max": round(max(readback_ms), 1) if readback_ms else None},
        "scoring_ms_per_capture": {
            "note": "all 31 windows of one capture through the deployed path",
            "p50": pct([c["serving_elapsed_s"] * 1000 for c in served], 50)},
        "cycle_s_full_to_full": {
            "note": "ILA-full to the NEXT ILA-full: the true end-to-end loop "
                    "period, including reprogram, arming, the 5 s settle and the "
                    "operator. This is the only number that deserves the word "
                    "cadence, and it is HUMAN-PACED.",
            "n": len(cycle_s),
            "p50": pct(cycle_s, 50),
            "min": round(min(cycle_s), 1) if cycle_s else None,
            "max": round(max(cycle_s), 1) if cycle_s else None},
        "reading": "Inference is ~1.8 ms of a multi-second cycle. The detector is "
                   "not the bottleneck and no throughput number here is a "
                   "property of the detector.",
    }
    report["dashboard_live"] = dashboard_snapshot(carrier)
    report["auth_carry"] = carrier.stats()

    # ---- P4.5/Q1: the alert chain, counted at BOTH ends -------------------- #
    # The live run could report three hops and stopped, because nothing counted
    # the last two. A counter that only agrees with itself is the defect this
    # exists to rule out, so the receiver's INDEPENDENT record is compared to
    # the pipeline's.
    st = pipe.get_device_stats(DEVICE_ID)
    hops = {
        "detections": int(st.get("attacks", 0)),
        "alert_objects_created": int(st.get("alerts_created", 0)),
        "past_dedup": int(st.get("alerts", 0)),
        "dispatched": int(st.get("alerts_dispatched", 0)),
        "delivered_2xx_receipted": int(st.get("alerts_delivered", 0)),
        "delivery_failed": int(st.get("alerts_delivery_failed", 0)),
        "withheld_by_policy": int(st.get("alerts_withheld", 0)),
    }
    chain = {"hops": hops, "armed": bool(rx)}
    if rx is not None:
        chain["received_by_the_endpoint"] = len(rx.received)
        chain["counted_at_both_ends_agree"] = (
            len(rx.received) == hops["delivered_2xx_receipted"])
        chain["reached_a_human"] = (
            "TRANSPORT-LEVEL: a separate endpoint accepted the POST, answered "
            "2xx and persisted it. Whether that endpoint is a pager, a chat "
            "relay or an on-call router is a configuration choice not made "
            "here (P3_RESULT.md §7.1).")
        rx.stop()
    else:
        # No harness receiver. Either the host paged a real person, or nothing
        # was armed at all -- and those are OPPOSITE readings of the same zero,
        # so the artefact must not print one caption for both.
        chain["received_by_the_endpoint"] = None
        chain["both_ends_check"] = (
            "NOT AVAILABLE — the destination is external to this process. "
            "`delivered_2xx_receipted` is the PIPELINE's own count of 2xx "
            "responses: a transport receipt, not an independent record. It is "
            "ONE end, and it is labelled as one end.")
        if alert_arm.get("host_webhook_armed") and alert_arm.get(
                "host_webhook_routed"):
            chain["reached_a_human"] = (
                "YES, FOR REAL — the host's promoted webhook was live and "
                "routed for this run. Each page counted at "
                "`delivered_2xx_receipted` is a push notification that left "
                "this machine and arrived on a person's phone. What this does "
                "NOT establish: that the person read it, or acted on it. Key "
                "custody (software-emulated HSM) and the trust anchor "
                "(DEVELOPMENT root) were UNCHANGED by this run and remain "
                "degraded.")
        else:
            chain["reached_a_human"] = (
                "ZERO, BY DECISION — no webhook is armed and routed on this "
                "host, so every page above cost a log line and reached "
                "NOBODY. Not a delivery failure: delivery_failed is 0 because "
                "nothing was ever dispatched.")
    report["alert_chain"] = chain

    # strip the raw per-window arrays from the committed JSON; the JSONL has them
    for c in served:
        for k in ("_margins", "_per_window_ms", "_e2e_ms", "_infer_ms"):
            c.pop(k, None)

    server.should_exit = True
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")

    a = report["aggregate"]
    print("\n=== LIVE traffic run — aggregate ===")
    print(f"  captures served     : {a['captures_served']}")
    print(f"  windows served      : {a['windows_served']}")
    print(f"  classes             : {a['classes']}")
    print(f"  benign FP           : {a['benign_false_positives']}/"
          f"{a['windows_adjudicated']} adjudicated"
          f" = {a['benign_fp_rate']}  CI95 {a['benign_fp_ci95_clopper_pearson']}"
          f"   ({a['windows_blinded']} blinded of {a['windows_served']} served)")
    print(f"  window alerts 10:3  : {a['window_alerts_10_3']}")
    print(f"  quarantines         : {a['quarantine_decisions']} (band "
          f"{os.environ.get('ZT_TRIAGE_BAND')!r} read from the environment)")
    print(f"  margin              : {a['margin']}")
    print(f"  per-window ms       : {a['latency_per_window_ms']}")
    print(f"  inference ms        : {a['inference_ms']}")
    print(f"  e2e capture->verdict: {a['e2e_capture_to_verdict_ms']}")
    print(f"  CALIB_DRIFT windows : {a['calib_drift_windows']}")
    tb = report["timing_breakdown"]
    print("\n=== where the time goes (P1, measured) ===")
    print(f"  arms {tb['arms_attempted']}  presses {tb['presses_spent']}  "
          f"admissible {tb['admissible_captures']}  "
          f"yield/press {tb['yield_per_press']}")
    print(f"  outcomes            : {tb['outcomes']}")
    print(f"  human press (a->t)  : p50 {tb['arm_to_trig_ms']['p50']} ms")
    print(f"  campaign  (t->full) : p50 {tb['trig_to_full_ms']['p50']} ms "
          f"(derived {tb['trig_to_full_ms']['derived_reference_ms']} ms)")
    print(f"  JTAG readback       : p50 {tb['jtag_readback_ms']['p50']} ms")
    print(f"  scoring/capture     : p50 {tb['scoring_ms_per_capture']['p50']} ms")
    print(f"  LOOP PERIOD         : p50 {tb['cycle_s_full_to_full']['p50']} s "
          f"(n={tb['cycle_s_full_to_full']['n']})")
    ch = report["alert_chain"]
    print("\n=== the alert chain (P4.5/Q1) ===")
    print(f"  hops                : {ch['hops']}")
    print(f"  received by endpoint: {ch['received_by_the_endpoint']}"
          f"{'' if ch['armed'] else '  (webhook HELD — reached NOBODY)'}")
    print(f"\nwrote {args.out}")
    print("NOTHING PROMOTED. ZT_BOARD_SERIAL and the webhook pair were "
          "process-scoped; this process exits.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
