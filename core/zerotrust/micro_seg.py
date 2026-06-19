"""Network micro-segmentation — per-device VLAN/flow rules and isolation."""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from loguru import logger


@dataclass
class SegmentRule:
    device_id: str
    vlan_id: int
    allowed_destinations: list[str]
    blocked_ports: list[int]
    created_at: float = field(default_factory=time.time)
    active: bool = True


class MicroSegmentation:
    DEFAULT_VLAN_BASE = 100

    def __init__(self):
        self._rules: dict[str, SegmentRule] = {}
        self._vlan_counter = self.DEFAULT_VLAN_BASE

    def assign_segment(self, device_id: str,
                       allowed_destinations: list[str] | None = None) -> SegmentRule:
        vlan = self._next_vlan()
        rule = SegmentRule(
            device_id=device_id,
            vlan_id=vlan,
            allowed_destinations=allowed_destinations or ["gateway.ztiot.local"],
            blocked_ports=[22, 23, 3389, 5900],
        )
        self._rules[device_id] = rule
        logger.info(f"Segment assigned: device={device_id} vlan={vlan}")
        return rule

    def isolate(self, device_id: str):
        rule = self._rules.get(device_id)
        if rule:
            rule.allowed_destinations = []
            rule.blocked_ports = list(range(1, 65536))
            logger.warning(f"Device isolated: {device_id}")

    def restore(self, device_id: str, allowed_destinations: list[str] | None = None):
        rule = self._rules.get(device_id)
        if rule:
            rule.allowed_destinations = allowed_destinations or ["gateway.ztiot.local"]
            rule.blocked_ports = [22, 23, 3389, 5900]
            logger.info(f"Device segment restored: {device_id}")

    def is_allowed(self, device_id: str, destination: str, port: int) -> bool:
        rule = self._rules.get(device_id)
        if not rule or not rule.active:
            return False
        if port in rule.blocked_ports:
            return False
        return destination in rule.allowed_destinations

    def get_rule(self, device_id: str) -> SegmentRule | None:
        return self._rules.get(device_id)

    def _next_vlan(self) -> int:
        v = self._vlan_counter
        self._vlan_counter += 1
        return v
