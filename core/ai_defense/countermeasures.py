"""Side-channel countermeasure library (Task 8.2).

These dispatch protective commands to a device (over MQTT when a client is
wired in, otherwise structured logging on the dev box) and track which
countermeasures are active per device.  Operations are non-blocking — e.g.
``add_timing_jitter`` *samples* a jitter value rather than sleeping, so it never
jeopardises the response-time SLA.
"""
from __future__ import annotations

import secrets
from collections import defaultdict

from loguru import logger


class Countermeasures:
    def __init__(self, mqtt_client=None):
        self._mqtt = mqtt_client
        self._active: dict[str, set] = defaultdict(set)
        self._last_jitter_us: int = 0

    # ------------------------------ dispatch ------------------------------- #
    def _send(self, device_id: str, command: str) -> None:
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/countermeasure", command)
        else:
            logger.info(f"[countermeasure->{device_id}] {command}")

    # ------------------------------ measures ------------------------------- #
    def add_timing_jitter(self, min_us: int = 100, max_us: int = 500) -> int:
        """Sample a random jitter in [min_us, max_us] microseconds (non-blocking).

        Returns the sampled value (the device adds this jitter to each operation
        to flatten timing/cache side channels).
        """
        if max_us < min_us:
            min_us, max_us = max_us, min_us
        jitter = min_us + secrets.randbelow(max(1, max_us - min_us + 1))
        self._last_jitter_us = jitter
        return jitter

    def enable_power_masking(self, device_id: str) -> bool:
        """Enable random dummy operations to mask power consumption (SPA/DPA)."""
        self._send(device_id, "enable_power_masking")
        self._active[device_id].add("power_masking")
        logger.info(f"Power masking enabled: {device_id}")
        return True

    def enable_em_shielding_mode(self, device_id: str) -> bool:
        """Switch the device into a reduced-emission / shielded operating mode."""
        self._send(device_id, "enable_em_shielding")
        self._active[device_id].add("em_shielding")
        logger.info(f"EM shielding mode enabled: {device_id}")
        return True

    def trigger_random_dummy_operations(self, device_id: str, n: int = 100) -> bool:
        """Instruct the device to interleave ``n`` random dummy crypto operations."""
        self._send(device_id, f"dummy_ops:{n}:{secrets.token_hex(4)}")
        self._active[device_id].add("dummy_ops")
        logger.debug(f"{n} random dummy operations triggered: {device_id}")
        return True

    def blind_intermediate_values(self, device_id: str) -> bool:
        """Enable algorithmic blinding of intermediate values (e.g. RSA blinding)."""
        self._send(device_id, "enable_blinding")
        self._active[device_id].add("blinding")
        logger.info(f"Intermediate-value blinding enabled: {device_id}")
        return True

    # ------------------------------ helpers -------------------------------- #
    def active_countermeasures(self, device_id: str) -> set:
        return set(self._active.get(device_id, set()))

    def clear(self, device_id: str) -> None:
        self._active.pop(device_id, None)
