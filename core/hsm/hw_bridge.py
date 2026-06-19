"""Hardware bridge to the Anti Gravity / hw_sim simulation layer.

Provides power- and EM-trace capture, fault injection and device status for
the simulated ESP32 + ATECC608A targets. Trace profiles are seeded from the
JSON signal definitions under ``hw_sim/signals`` when present, and synthesised
deterministically per device otherwise.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from loguru import logger

# Power/EM defaults (mirror config/security.yaml side_channel section).
_DEFAULT_POWER_SAMPLING_HZ = 1_000_000
_DEFAULT_EM_SAMPLING_HZ = 2_000_000
KNOWN_FAULTS = {"voltage_glitch", "clock_glitch", "em_pulse",
                "laser", "row_hammer", "temperature"}


class HardwareBridge:
    def __init__(self, signals_dir: str = "hw_sim/signals",
                 device_config: str = "hw_sim/device_config.json"):
        self.signals_dir = Path(signals_dir)
        self.device_config_path = Path(device_config)
        self._profile = self._load_profile()
        self._faults: dict[str, list[str]] = {}

    def _load_profile(self) -> dict:
        path = self.signals_dir / "normal_operation.json"
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception as exc:                       # noqa: BLE001
                logger.warning(f"HardwareBridge: bad profile {path}: {exc}")
        return {"power_mw": {"idle": 20.0, "active_cpu": 160.0,
                             "crypto_op": 240.0, "noise_std_mv": 2.5},
                "em": {"amplitude_dbm": -45.0, "noise_floor_dbm": -90.0}}

    def _rng(self, device_id: str, salt: str) -> np.random.Generator:
        seed = int.from_bytes(
            (device_id + "::" + salt).encode(), "big") % (2 ** 32)
        return np.random.default_rng(seed)

    def read_power_trace(self, device_id: str, duration_ms: int) -> np.ndarray:
        """Capture a simulated power trace (mW) for ``duration_ms``."""
        n = max(1, int(self.power_samples(duration_ms)))
        pw = self._profile["power_mw"]
        rng = self._rng(device_id, "power")
        baseline = pw.get("active_cpu", 160.0)
        noise = pw.get("noise_std_mv", 2.5)
        trace = rng.normal(baseline, noise, n).astype(np.float32)
        # Crypto bursts overlaid as Hamming-weight correlated spikes.
        for idx in range(0, n, max(1, n // 16)):
            trace[idx:idx + 8] += rng.normal(pw.get("crypto_op", 240.0) - baseline,
                                             noise, min(8, n - idx))
        if "voltage_glitch" in self._faults.get(device_id, []):
            trace[n // 2] += 500.0
        logger.debug(f"power trace: device={device_id} n={n}")
        return trace

    def read_em_trace(self, device_id: str, duration_ms: int) -> np.ndarray:
        """Capture a simulated EM emanation trace (dBm) for ``duration_ms``."""
        n = max(1, int(self.em_samples(duration_ms)))
        em = self._profile.get("em", {})
        rng = self._rng(device_id, "em")
        floor = em.get("noise_floor_dbm", -90.0)
        amp = em.get("amplitude_dbm", -45.0)
        t = np.arange(n)
        carrier = amp + 5.0 * np.sin(2 * np.pi * t / max(1, n // 32))
        trace = (carrier + rng.normal(0, 2.0, n)).astype(np.float32)
        trace = np.maximum(trace, floor)
        return trace

    def inject_fault(self, device_id: str, fault_type: str) -> bool:
        """Record a fault injection request for the device."""
        if fault_type not in KNOWN_FAULTS:
            logger.warning(f"unknown fault type: {fault_type}")
            return False
        self._faults.setdefault(device_id, []).append(fault_type)
        logger.info(f"fault injected: device={device_id} type={fault_type}")
        return True

    def get_device_status(self, device_id: str) -> dict:
        """Return status/telemetry for a simulated device."""
        configured = False
        dev_type = "ESP32"
        if self.device_config_path.exists():
            try:
                cfg = json.loads(self.device_config_path.read_text())
                for dev in cfg.get("devices", []):
                    if dev.get("id") == device_id:
                        configured = True
                        dev_type = dev.get("type", dev_type)
                        break
            except Exception as exc:                       # noqa: BLE001
                logger.warning(f"device_config read failed: {exc}")
        return {
            "device_id": device_id,
            "type": dev_type,
            "configured": configured,
            "online": True,
            "faults_injected": self._faults.get(device_id, []),
            "hsm": "ATECC608A_SIM",
        }

    # ------------------------------------------------------------- helpers
    @staticmethod
    def power_samples(duration_ms: int) -> int:
        return int(_DEFAULT_POWER_SAMPLING_HZ * duration_ms / 1000)

    @staticmethod
    def em_samples(duration_ms: int) -> int:
        return int(_DEFAULT_EM_SAMPLING_HZ * duration_ms / 1000)
