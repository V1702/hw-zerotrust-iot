"""Async monitoring pipeline: Acquire -> Extract -> Infer -> Alert -> Store (Task 7.2).

Continuously samples a device's side channels, extracts features, runs the
real-time detector, raises alerts on attacks and persists predictions to a
time-series store (InfluxDB).  Designed to run one asyncio task per device so
many devices can be monitored concurrently from the gateway.
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from types import SimpleNamespace
from typing import Callable, Optional

import numpy as np
from loguru import logger

from core.ai_defense.alert_policy import (AlertPolicyError, POLICY_CONSENSUS,
                                          default_alert_policy, should_dispatch)
from core.ai_defense.alert_webhook import unroutable_warning
from core.ai_defense.alerter import Alert, SecurityAlerter
from core.ai_defense.triage_persist import default_triage_persist
from core.ai_defense.warmup_exclude import (blind_ms, default_warmup_alert,
                                            default_warmup_exclude,
                                            is_evidenced, unevidenced_warning)
from core.ai_defense.window_alert import (default_window_alert,
                                          default_window_alert_long)


class MonitoringPipeline:
    """Live monitoring loop.

    SLIDING-WINDOW ALERTING (Workstream C2.1, opt-in via ``ZT_WINDOW_ALERT``)
    ------------------------------------------------------------------------
    This is the only place the deployed stack arms campaign-level consensus.
    Unset (the default) leaves the engine in single-trace mode exactly as
    before; ``ZT_WINDOW_ALERT="10:3"`` reproduces the offline campaign harnesses
    (``evaluate_robustness.py``, ``evaluate_ood.py``) in the live path. See
    ``core/ai_defense/window_alert.py`` for why that gap mattered.
    """

    def __init__(self, inference_engine, feature_extractor,
                 power_monitor=None, timing_monitor=None, em_monitor=None,
                 alert_callback: Optional[Callable] = None,
                 influx_client=None, alerter: SecurityAlerter | None = None,
                 alert_channels: list[str] | None = None,
                 window_alert=None, triage_persist=None, alert_policy=None,
                 warmup_exclude=None, response_engine=None, consensus=None):
        self._engine = inference_engine
        # R1 closed loop: a per-device consensus verdict drives
        # ResponseEngine.handle_attack (trust state + enforcement). Both or
        # neither: an engine without a tracker could never be called, and a
        # tracker without an engine would compute verdicts nobody enforces.
        if (response_engine is None) != (consensus is None):
            raise ValueError("response_engine and consensus must be passed together")
        self._response = response_engine
        self._consensus = consensus
        self._last_response: dict[str, object] = {}
        self._warmup_edge_sent: set[str] = set()
        self._fe = feature_extractor
        self._power = power_monitor
        self._timing = timing_monitor
        self._em = em_monitor
        self._alert_cb = alert_callback
        self._influx = influx_client
        self._channels = alert_channels or ["websocket"]
        # Channels are resolved FIRST so a self-built alerter can see the
        # routing it will be asked for, and warn when a destination is armed
        # that no channel routes to (P3: armed-with-no-producer).
        self._alerter = alerter or SecurityAlerter(channels=self._channels)
        # An INJECTED alerter (the gateway's shared singleton) was built without
        # knowing the channel list, so the check is repeated here for it.
        if (alerter is not None and getattr(self._alerter, "_webhook_url", None)
                and "webhook" not in self._channels):
            logger.warning(unroutable_warning(self._alerter._webhook_url,
                                              self._channels))

        self._tasks: dict[str, asyncio.Task] = {}
        self._stats: dict[str, dict] = defaultdict(
            lambda: {"processed": 0, "attacks": 0, "alerts": 0,
                     "last_class": None, "last_confidence": 0.0,
                     "last_ts": 0.0,
                     # campaign-level consensus (C2.1); stays 0/False when
                     # ZT_WINDOW_ALERT is unset, i.e. single-trace mode
                     "window_alerts": 0, "last_window_alert": False,
                     # NV-5: pages that only the long rung would have raised.
                     "long_window_alerts": 0,
                     # §4.8 L1; stays 0 unless ZT_TRIAGE_BAND routes a trace to
                     # quarantine. Counts DECISIONS, not successful writes — the
                     # queue depth is the queue's own number, not ours.
                     "quarantined": 0,
                     # §7 route A: detections NOT paged because the dispatch
                     # policy withheld them. Stays 0 on the default policy.
                     "alerts_withheld": 0,
                     # P3: THE CHAIN, COUNTED AT EVERY HOP. The live run could
                     # report detections -> alert objects -> past dedup and then
                     # stopped, because nothing counted the last two -- so
                     # "0 delivered to a human" had to be reconstructed from the
                     # source afterwards. The five hops are now:
                     #   attacks -> alerts_created -> alerts -> alerts_dispatched
                     #   -> alerts_delivered
                     # `alerts_dispatched` counts alerts every channel accepted
                     # (send_alert's return, previously DISCARDED);
                     # `alerts_delivered` counts only alerts with a RECEIPT from
                     # a destination. All stay 0 with no channel armed.
                     "alerts_created": 0,
                     "alerts_dispatched": 0,
                     "alerts_delivered": 0,
                     "alerts_delivery_failed": 0,
                     # P2b: the warm-up blind window, made VISIBLE. All three
                     # stay 0 while ZT_WARMUP_EXCLUDE is unset. `captures_seen`
                     # is the Trap-B tell: armed but 0 means NOBODY IS
                     # SIGNALLING CAPTURE BOUNDARIES, so the guardrail is inert.
                     "warmup_blinded": 0,
                     "warmup_suppressed_detections": 0,
                     # NV-4: has the swallowed-detection page already fired?
                     # A blind spot is a standing condition, paged once.
                     "warmup_alert_tripped": False,
                     "warmup_captures_seen": 0,
                     # R1: consensus verdicts that reached ResponseEngine, the
                     # ones whose enforcement FAILED (device left fail-closed),
                     # and windows from a device with no trust record.
                     "consensus_verdicts": 0,
                     "enforcement_failures": 0,
                     "unenrolled_windows": 0})
        self._recent_predictions: dict[str, deque] = defaultdict(
            lambda: deque(maxlen=256))
        self._stored: list[dict] = []           # in-memory fallback for InfluxDB

        # None -> resolve from ZT_WINDOW_ALERT; False -> explicit opt-out even
        # when the env is set; (size, threshold) -> use it as given. Mirrors the
        # raw_frontend contract in FeatureExtractor.
        self._window_alert = (default_window_alert() if window_alert is None
                              else (tuple(window_alert) if window_alert else None))
        if self._window_alert is not None:
            self._arm_sliding_window(*self._window_alert)
        # NV-5 long-horizon companion rung. Independent of ZT_WINDOW_ALERT: it
        # can be armed alone, and unset is byte-identical to before.
        self._window_alert_long = default_window_alert_long()
        if self._window_alert_long is not None:
            self._arm_long_window(*self._window_alert_long)

        # §4.8 L1: persist quarantined predictions for adjudication. None ->
        # resolve from ZT_TRIAGE_PERSIST; anything else is used as given, so a
        # caller can opt in or out explicitly. Off (the default) leaves the
        # queue with no producer, exactly as before this flag existed.
        self._triage_persist = (default_triage_persist() if triage_persist is None
                                else bool(triage_persist))
        if self._triage_persist:
            logger.info("Quarantine persistence armed: decision=='quarantine' "
                        "-> quarantine_queue")

        # §7 route A: alert DISPATCH policy. None -> resolve from
        # ZT_ALERT_POLICY; a string is used as given. Unset/"any" reproduces
        # `is_attack or win` exactly, so the default path is unchanged.
        # `consensus` withholds the page until the sliding window agrees, which
        # is only meaningful if a window rung is armed -- arming the policy
        # without one would silence alerting outright, so it RAISES.
        self._alert_policy = (default_alert_policy() if alert_policy is None
                              else alert_policy)
        if self._alert_policy == POLICY_CONSENSUS:
            if self._window_alert is None:
                raise AlertPolicyError(
                    "ZT_ALERT_POLICY=consensus requires ZT_WINDOW_ALERT to be "
                    "armed; without a window rung no alert could ever be "
                    "dispatched")
            logger.warning(
                f"Alert dispatch policy CONSENSUS: a lone attack window is NOT "
                f"paged; alerts require >= {self._window_alert[1]} of "
                f"{self._window_alert[0]}")

        # P2b: warm-up exclusion. None -> resolve from ZT_WARMUP_EXCLUDE;
        # False/0 -> explicit opt-out even when the env is set; an int is used as
        # given. Same contract as the three flags above. Unset leaves every
        # window adjudicated exactly as before this flag existed.
        #
        # It is keyed on capture boundaries and does NOTHING until one is
        # signalled (see begin_capture) -- armed-but-unwired is inert rather
        # than wrong. `_capture_window_index` is None for a device whose stream
        # has no boundary, which is what makes that inertness mechanical.
        self._warmup_exclude = (default_warmup_exclude() if warmup_exclude is None
                                else (int(warmup_exclude) or None
                                      if warmup_exclude else None))
        self._capture_window_index: dict[str, int] = {}
        # NV-4: the blind spot becomes a page rather than only a counter.
        self._warmup_alert = default_warmup_alert()
        if self._warmup_exclude:
            n = self._warmup_exclude
            logger.warning(
                f"Warm-up exclusion ARMED: the first {n} window(s) of every "
                f"capture are INFERRED but NOT ADJUDICATED "
                f"(~{blind_ms(n)} ms/capture blind). INERT until capture "
                f"boundaries are signalled via begin_capture() -- "
                f"warmup_captures_seen == 0 in the stats means nobody is.")
            if not is_evidenced(n):
                logger.warning(unevidenced_warning(n))

    def begin_capture(self, device_id: str) -> None:
        """Signal a capture boundary: the next window is window 0 (P2b).

        One BTNU press = one power-up transient = one capture, so this is the
        only thing the warm-up exclusion can honestly key on. Calling it is
        harmless when the flag is unset -- it just resets a counter nothing
        reads -- so a feeder can signal boundaries unconditionally.
        """
        self._capture_window_index[device_id] = 0
        if self._warmup_exclude:
            self._stats[device_id]["warmup_captures_seen"] += 1
            logger.info(
                f"Capture boundary: device={device_id}; withholding "
                f"adjudication of the next {self._warmup_exclude} window(s)")

    def _should_adjudicate(self, device_id: str) -> bool:
        """False iff this window falls inside a signalled capture's warm-up.

        Returns True whenever the flag is unset OR no boundary has ever been
        signalled for the device, which is what keeps an armed-but-unwired flag
        inert instead of silently blinding the head of an unrelated stream.
        """
        if not self._warmup_exclude:
            return True
        idx = self._capture_window_index.get(device_id)
        if idx is None:
            return True
        return idx >= self._warmup_exclude

    def _arm_sliding_window(self, size: int, threshold: int) -> None:
        """Arm campaign-level consensus on the engine. Never fatal to monitoring."""
        enable = getattr(self._engine, "enable_sliding_window", None)
        if enable is None:
            logger.error(
                f"ZT_WINDOW_ALERT={size}:{threshold} requested but "
                f"{type(self._engine).__name__} has no enable_sliding_window(); "
                f"monitoring stays SINGLE-TRACE")
            self._window_alert = None
            return
        enable(size, threshold)
        logger.info(f"Sliding-window alerting armed in the live path: "
                    f">= {threshold} attacks / {size} inferences")

    def _arm_long_window(self, size: int, threshold: int) -> None:
        """Arm the long-horizon rung on the engine. Never fatal to monitoring."""
        enable = getattr(self._engine, "enable_long_window", None)
        if enable is None:
            logger.error(
                f"ZT_WINDOW_ALERT_LONG={size}:{threshold} requested but "
                f"{type(self._engine).__name__} has no enable_long_window(); "
                f"the slow-campaign rung is NOT armed")
            self._window_alert_long = None
            return
        enable(size, threshold)
        logger.info(f"Long-horizon alerting armed in the live path: "
                    f">= {threshold} attacks / {size} inferences")

    # ------------------------------ control -------------------------------- #
    def start(self, device_id: str, interval_s: float = 0.05) -> asyncio.Task:
        """Start the async monitoring loop for a device; returns its Task."""
        if device_id in self._tasks and not self._tasks[device_id].done():
            return self._tasks[device_id]
        task = asyncio.ensure_future(self._run_loop(device_id, interval_s))
        self._tasks[device_id] = task
        logger.info(f"Monitoring started: device={device_id}")
        return task

    def stop(self, device_id: str) -> None:
        task = self._tasks.pop(device_id, None)
        if task and not task.done():
            task.cancel()
        logger.info(f"Monitoring stopped: device={device_id}")

    async def _run_loop(self, device_id: str, interval_s: float) -> None:
        try:
            while True:
                trace = self._acquire(device_id)
                self.process_trace(trace)
                await asyncio.sleep(interval_s)
        except asyncio.CancelledError:  # graceful stop
            logger.debug(f"Monitoring loop cancelled: {device_id}")
            raise

    # ---------------------------- acquisition ------------------------------ #
    def _acquire(self, device_id: str):
        """Acquire a power trace (the primary channel for the detector)."""
        if self._power is not None:
            return self._power.simulate_normal_operation(device_id, duration_ms=2.0)
        # fallback: synthetic flat trace
        from types import SimpleNamespace
        return SimpleNamespace(device_id=device_id,
                               samples=np.random.randn(2000).astype(np.float32))

    # ------------------------------ pipeline ------------------------------- #
    def process_trace(self, trace) -> Optional[Alert]:
        """Run the full Acquire->Extract->Infer->Alert->Store pipeline on a trace."""
        device_id = getattr(trace, "device_id", "unknown")
        features = self._fe.extract(trace, "power")

        # P2b: the warm-up decision is taken HERE, before inference, but it
        # suppresses the VERDICT rather than the inference -- the window is
        # still inferred (1.8 ms, free at this cadence) so its raw verdict
        # survives for the operator. `adjudicate` is passed down because only
        # the engine can keep the window out of the consensus deque; see
        # core/ai_defense/warmup_exclude.py.
        adjudicate = self._should_adjudicate(device_id)
        prediction = (self._engine.predict(features) if adjudicate
                      else self._engine.predict(features, adjudicate=False))
        if device_id in self._capture_window_index:
            self._capture_window_index[device_id] += 1

        st = self._stats[device_id]
        if not adjudicate:
            st["warmup_blinded"] += 1
            if prediction.get("withheld_is_attack"):
                st["warmup_suppressed_detections"] += 1
                # The page that did not happen. Unattended, a silent blind
                # window is worse than a false positive, so this is a WARNING
                # naming the class and confidence -- not a debug line.
                logger.warning(
                    f"WARM-UP BLIND WINDOW: a detection was WITHHELD, not "
                    f"cleared -- device={device_id} "
                    f"class={prediction['class_name']} "
                    f"confidence={prediction['confidence']:.3f}. It did not "
                    f"page and it did not count toward consensus.")
        st["processed"] += 1
        st["last_class"] = prediction["class_name"]
        st["last_confidence"] = float(prediction["confidence"])
        st["last_ts"] = prediction["timestamp"]
        win_short = bool(prediction.get("window_alert"))
        win_long = bool(prediction.get("long_window_alert"))
        # OR, not replace: a slow campaign and a burst are both campaigns.
        # `last_window_alert` keeps its exact pre-NV-5 meaning (the 10:3
        # verdict); `window_alerts` counts campaign PAGES, so it takes the OR --
        # and it can only move at all once ZT_WINDOW_ALERT_LONG is armed.
        win = win_short or win_long
        st["last_window_alert"] = win_short
        if win_long:
            st["long_window_alerts"] += 1
        st["window_alerts"] += int(win)
        self._recent_predictions[device_id].append(prediction["class_id"])

        self._store_prediction(device_id, prediction, features)

        # §4.8 L1: the uncertain band's producer. `decision` is "quarantine"
        # only when ZT_TRIAGE_BAND is armed AND the trace is not already a
        # block, so this is inert on both flags' defaults. Quarantine is
        # observe + log + flag WHILE STILL SERVING — nothing below is allowed
        # to change what the device is served.
        if prediction.get("decision") == "quarantine":
            st["quarantined"] += 1
            if self._triage_persist:
                self._persist_quarantine(
                    device_id, prediction, features,
                    window_id=f"{device_id}:{st['processed']}")

        # DETECTION and DISPATCH are separated here (§7 route A). The attack
        # counter keeps its original meaning -- what the detector saw -- so no
        # committed statistic changes under any policy; only whether that
        # detection is PAGED is policy-dependent. `alerts_withheld` exists so a
        # suppressed page is visible in the stats rather than silent, which is
        # the whole risk of an unattended deployment.
        detected = bool(prediction["is_attack"]) or win
        if detected:
            st["attacks"] += 1
        dispatch = should_dispatch(self._alert_policy, prediction["is_attack"], win)
        # NV-4: a warm-up window that has now swallowed `k` real detections is a
        # standing blind spot, and under ZT_ALERT_POLICY=consensus it could
        # never page on its own. OR it into dispatch so it travels the ordinary
        # alerter path (create -> dedup -> send -> callback) exactly once.
        if (self._warmup_alert is not None
                and not st["warmup_alert_tripped"]
                and st["warmup_suppressed_detections"] >= self._warmup_alert):
            st["warmup_alert_tripped"] = True
            logger.error(
                f"WARM-UP BLIND SPOT: {st['warmup_suppressed_detections']} "
                f"detection(s) have been withheld unadjudicated on "
                f"device={device_id} (ZT_WARMUP_EXCLUDE={self._warmup_exclude}); "
                f"paging once. The blind fraction is 2/windows-per-capture -- "
                f"a shortened capture cadence widens it.")
            dispatch = True
        if detected and not dispatch:
            st["alerts_withheld"] += 1

        # R1: enforcement BEFORE paging -- the page reports a state that has
        # already been applied, never one that is about to be.
        # The DEGRADED hold counts CAPTURE time: a trace carries the capture
        # timestamp of its window (`capture_ts`, seconds); a replay at any
        # speed then ages the hold exactly as the board did. A live trace
        # without one is stamped now, which IS its capture time.
        if self._response is not None:
            capture_ts = getattr(trace, "capture_ts", None)
            self._enforce(device_id, prediction, adjudicate, st,
                          time.time() if capture_ts is None else float(capture_ts))

        alert: Optional[Alert] = None
        if dispatch:
            alert = self._alerter.create_alert(device_id, prediction)
            st["alerts_created"] += 1
            if not self._alerter.deduplicate(alert):
                st["alerts"] += 1
                # P3: the return value is CONSUMED now. Discarding it is where
                # the live run lost "dispatched" and "received"; a page that
                # failed to leave the process looked exactly like one that
                # arrived. Delivery is counted from the alert's own receipts,
                # so only a destination's acknowledgement can raise it.
                if self._alerter.send_alert(alert, self._channels):
                    st["alerts_dispatched"] += 1
                else:
                    st["alerts_delivery_failed"] += 1
                if alert.delivered:
                    st["alerts_delivered"] += 1
                if self._alert_cb is not None:
                    try:
                        self._alert_cb(alert)
                    except Exception as exc:  # noqa: BLE001
                        logger.error(f"alert_callback failed: {exc}")
            else:
                alert = None  # suppressed duplicate
        return alert

    # ---------------------------- R1 closed loop ---------------------------- #
    def _enforce(self, device_id: str, prediction, adjudicate: bool, st: dict,
                 capture_ts: float | None = None) -> None:
        """Feed the per-device consensus; on a verdict, call handle_attack.

        ``EnforcementError`` is the ONLY exception handled here: it means the
        ResponseEngine already left the device fail-closed (QUARANTINED_PENDING,
        all access denied, SLA marked failed), and the monitoring loop must keep
        serving the other devices. It is logged at ERROR and counted. Anything
        else -- a missing method, a bad argument -- propagates.
        """
        from core.ai_defense.response_engine import EnforcementError

        warm_edge = (st["warmup_alert_tripped"]
                     and device_id not in self._warmup_edge_sent)
        if warm_edge:
            self._warmup_edge_sent.add(device_id)
        verdict = self._consensus.observe(
            device_id, adjudicated=adjudicate,
            is_attack=bool(prediction["is_attack"]),
            class_name=prediction["class_name"],
            decision=prediction.get("decision", "allow"),
            drift=bool(getattr(self._fe, "last_drift", False)),
            warmup_alert=warm_edge)
        t_consensus_ns = time.perf_counter_ns()
        trust = self._response.trust_states
        if not trust.known(device_id):
            st["unenrolled_windows"] += 1
            if st["unenrolled_windows"] == 1:
                logger.warning(f"traces from {device_id}, which has no trust "
                               f"record: consensus is NOT enforced for it")
            return
        if not verdict.is_alert:
            trust.maybe_restore_degraded(device_id, at=capture_ts)
            return
        st["consensus_verdicts"] += 1
        classification = SimpleNamespace(attack_type=prediction["class_name"],
                                         risk_level=prediction["risk_level"])
        try:
            self._last_response[device_id] = self._response.handle_attack(
                device_id, classification,
                {"consensus": verdict, "t_consensus_ns": t_consensus_ns,
                 "capture_ts": capture_ts})
        except EnforcementError as exc:
            st["enforcement_failures"] += 1
            self._last_response[device_id] = exc
            logger.error(f"consensus enforcement FAILED (fail closed): {exc}")

    def last_response(self, device_id: str):
        """The last ResponseResult (or EnforcementError) for the device."""
        return self._last_response.get(device_id)

    # ---------------------------- quarantine ------------------------------- #
    def _persist_quarantine(self, device_id: str, prediction,
                            features: np.ndarray, window_id: str) -> None:
        """Write one quarantined prediction to the adjudication queue.

        NEVER fatal to monitoring. The queue is an AUDIT path, not the decision
        path: the device has already been served by the time this runs, so a
        database failure must cost us the row, not the serving loop. Same
        contract as ``alert_callback`` above.

        The decision is NOT re-derived here — ``quarantine_queue.enqueue()``
        documents that the band logic lives in exactly one place
        (``core/ai_defense/triage_band.py``), and a second copy of it is how the
        queue and the served decision drift apart.

        ``features`` is passed because persisting them is the whole point of
        §4.4: decision only makes an audit log, decision + the 88 dims +
        a human verdict makes a labelled real-silicon data source. Width is
        whatever the extractor produced — never hardcoded (invariant I9).
        """
        try:
            from gateway.db import quarantine_queue

            quarantine_queue.enqueue(prediction, device_id=device_id,
                                     features=features, window_id=window_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"quarantine enqueue failed for {device_id} "
                         f"({window_id}): {exc}")

    # ------------------------------- store --------------------------------- #
    def _store_prediction(self, device_id: str, prediction, features: np.ndarray) -> None:
        point = {
            "measurement": "sca_prediction",
            "tags": {"device_id": device_id, "class": prediction["class_name"],
                     "risk": prediction["risk_level"]},
            "fields": {"confidence": float(prediction["confidence"]),
                       "class_id": int(prediction["class_id"]),
                       "inference_ms": float(prediction["inference_time_ms"])},
            "time": int(prediction["timestamp"] * 1e9),
        }
        # P2b: a withheld window is stored with its RAW class (DPA at w0, say),
        # so without this tag it would be indistinguishable in the time-series
        # store from a detection that was actually adjudicated. The tag is added
        # ONLY on a withheld window, so the default path is byte-identical.
        if prediction.get("adjudicated") is False:
            point["tags"]["adjudicated"] = "false"
        if self._influx is not None:
            try:
                self._influx.write(point)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"InfluxDB write failed: {exc}")
        else:
            self._stored.append(point)        # dev fallback (bounded)
            if len(self._stored) > 10_000:
                self._stored = self._stored[-5_000:]

    # ------------------------------- stats --------------------------------- #
    def get_device_stats(self, device_id: str) -> dict:
        st = dict(self._stats[device_id])
        recent = self._recent_predictions[device_id]
        st["recent_attack_rate"] = (
            sum(1 for c in recent if c != 0) / len(recent) if recent else 0.0)
        st["monitoring_active"] = (device_id in self._tasks
                                   and not self._tasks[device_id].done())
        # P2b: the blind window is reported as CONFIGURATION next to its
        # counters, so an operator reading one device's stats can tell armed-
        # and-working from armed-and-inert without consulting a document.
        st["warmup_exclude_windows"] = self._warmup_exclude
        st["warmup_blind_ms_per_capture"] = (
            blind_ms(self._warmup_exclude) if self._warmup_exclude else 0.0)
        if self._warmup_exclude and st["warmup_captures_seen"] == 0:
            st["warmup_warning"] = (
                "ARMED BUT NO CAPTURE BOUNDARY HAS BEEN SIGNALLED for this "
                "device -- the exclusion is inert. The feeder must call "
                "begin_capture().")
        return st

    def get_system_stats(self) -> dict:
        total_processed = sum(s["processed"] for s in self._stats.values())
        total_attacks = sum(s["attacks"] for s in self._stats.values())
        return {
            "devices_monitored": len([t for t in self._tasks.values() if not t.done()]),
            "devices_seen": len(self._stats),
            "total_processed": total_processed,
            "total_attacks": total_attacks,
            "stored_points": len(self._stored),
            "throughput": self._engine.get_throughput_stats(),
        }
