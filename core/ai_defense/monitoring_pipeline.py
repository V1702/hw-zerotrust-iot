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
from typing import Callable, Optional

import numpy as np
from loguru import logger

from core.ai_defense.alert_policy import (AlertPolicyError, POLICY_CONSENSUS,
                                          default_alert_policy, should_dispatch)
from core.ai_defense.alerter import Alert, SecurityAlerter
from core.ai_defense.triage_persist import default_triage_persist
from core.ai_defense.window_alert import default_window_alert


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
                 window_alert=None, triage_persist=None, alert_policy=None):
        self._engine = inference_engine
        self._fe = feature_extractor
        self._power = power_monitor
        self._timing = timing_monitor
        self._em = em_monitor
        self._alert_cb = alert_callback
        self._influx = influx_client
        self._alerter = alerter or SecurityAlerter()
        self._channels = alert_channels or ["websocket"]

        self._tasks: dict[str, asyncio.Task] = {}
        self._stats: dict[str, dict] = defaultdict(
            lambda: {"processed": 0, "attacks": 0, "alerts": 0,
                     "last_class": None, "last_confidence": 0.0,
                     "last_ts": 0.0,
                     # campaign-level consensus (C2.1); stays 0/False when
                     # ZT_WINDOW_ALERT is unset, i.e. single-trace mode
                     "window_alerts": 0, "last_window_alert": False,
                     # §4.8 L1; stays 0 unless ZT_TRIAGE_BAND routes a trace to
                     # quarantine. Counts DECISIONS, not successful writes — the
                     # queue depth is the queue's own number, not ours.
                     "quarantined": 0,
                     # §7 route A: detections NOT paged because the dispatch
                     # policy withheld them. Stays 0 on the default policy.
                     "alerts_withheld": 0})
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
        prediction = self._engine.predict(features)

        st = self._stats[device_id]
        st["processed"] += 1
        st["last_class"] = prediction["class_name"]
        st["last_confidence"] = float(prediction["confidence"])
        st["last_ts"] = prediction["timestamp"]
        win = bool(prediction.get("window_alert"))
        st["last_window_alert"] = win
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
        if detected and not dispatch:
            st["alerts_withheld"] += 1

        alert: Optional[Alert] = None
        if dispatch:
            alert = self._alerter.create_alert(device_id, prediction)
            if not self._alerter.deduplicate(alert):
                st["alerts"] += 1
                self._alerter.send_alert(alert, self._channels)
                if self._alert_cb is not None:
                    try:
                        self._alert_cb(alert)
                    except Exception as exc:  # noqa: BLE001
                        logger.error(f"alert_callback failed: {exc}")
            else:
                alert = None  # suppressed duplicate
        return alert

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
