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

from core.ai_defense.alerter import Alert, SecurityAlerter


class MonitoringPipeline:
    def __init__(self, inference_engine, feature_extractor,
                 power_monitor=None, timing_monitor=None, em_monitor=None,
                 alert_callback: Optional[Callable] = None,
                 influx_client=None, alerter: SecurityAlerter | None = None,
                 alert_channels: list[str] | None = None):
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
                     "last_ts": 0.0})
        self._recent_predictions: dict[str, deque] = defaultdict(
            lambda: deque(maxlen=256))
        self._stored: list[dict] = []           # in-memory fallback for InfluxDB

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
        self._recent_predictions[device_id].append(prediction["class_id"])

        self._store_prediction(device_id, prediction, features)

        alert: Optional[Alert] = None
        if prediction["is_attack"] or prediction.get("window_alert"):
            st["attacks"] += 1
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
