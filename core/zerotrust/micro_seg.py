"""Network micro-segmentation (Task 4.2).

Devices are placed into network segments (VLAN/CIDR backed).  Each segment has
an allow-list of member devices; traffic between segments is denied by default.
Compromised devices are moved to the ``segment_quarantine`` isolation network
where only management traffic to the gateway segment is permitted.

The engine emits iptables/nftables-style firewall rules for each segment so the
policy can be pushed to a real enforcement point (gateway, switch, or eBPF).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from loguru import logger

MANAGEMENT_SEGMENT = "segment_gateway"
QUARANTINE_SEGMENT = "segment_quarantine"


@dataclass
class Segment:
    id: str
    cidr: str
    allowed_devices: list[str] = field(default_factory=list)
    isolated: bool = False
    created_at: float = field(default_factory=time.time)


class MicroSegmentation:
    """Per-device network segmentation and isolation."""

    DEFAULT_SEGMENTS = {
        "segment_sensor": "10.0.1.0/24",
        "segment_actuator": "10.0.2.0/24",
        "segment_gateway": "10.0.3.0/24",
        "segment_quarantine": "10.0.99.0/24",
    }

    def __init__(self) -> None:
        self._segments: dict[str, Segment] = {}
        self._device_segment: dict[str, str] = {}     # device_id -> segment_id
        self._pre_isolation: dict[str, str] = {}       # device_id -> prior segment
        self._rules: dict[str, list[str]] = {}         # device_id -> firewall rules
        self._isolation_reason: dict[str, str] = {}
        self._device_ip: dict[str, str] = {}           # device_id -> address (R1)
        for sid, cidr in self.DEFAULT_SEGMENTS.items():
            self._segments[sid] = Segment(id=sid, cidr=cidr)
        logger.info(f"MicroSegmentation initialised with {len(self._segments)} default segments")

    # ----------------------------- segments -------------------------------- #
    def create_segment(self, segment_id: str, cidr: str,
                       allowed_devices: list[str] | None = None) -> Segment:
        seg = Segment(id=segment_id, cidr=cidr,
                      allowed_devices=list(allowed_devices or []))
        self._segments[segment_id] = seg
        logger.info(f"Segment created: {segment_id} ({cidr})")
        return seg

    def assign_device(self, device_id: str, segment_id: str) -> bool:
        seg = self._segments.get(segment_id)
        if not seg:
            logger.warning(f"assign_device: unknown segment {segment_id}")
            return False
        # remove from any current segment first
        self.remove_device_from_segment(device_id)
        if device_id not in seg.allowed_devices:
            seg.allowed_devices.append(device_id)
        self._device_segment[device_id] = segment_id
        logger.info(f"Device assigned: {device_id} -> {segment_id}")
        return True

    def remove_device_from_segment(self, device_id: str) -> bool:
        sid = self._device_segment.pop(device_id, None)
        if sid is None:
            return False
        seg = self._segments.get(sid)
        if seg and device_id in seg.allowed_devices:
            seg.allowed_devices.remove(device_id)
        self._rules.pop(device_id, None)
        return True

    def set_device_ip(self, device_id: str, ip: str) -> None:
        """Record the device's address; the R1 nftables enforcer keys on it."""
        self._device_ip[device_id] = ip

    def get_device_ip(self, device_id: str) -> str | None:
        return self._device_ip.get(device_id)

    def get_device_segment(self, device_id: str) -> Segment | None:
        sid = self._device_segment.get(device_id)
        return self._segments.get(sid) if sid else None

    # --------------------------- enforcement ------------------------------- #
    def apply_segmentation_rules(self, device_id: str) -> bool:
        seg = self.get_device_segment(device_id)
        if not seg:
            logger.warning(f"apply_segmentation_rules: device {device_id} unsegmented")
            return False
        self._rules[device_id] = self._generate_firewall_rules(seg)
        logger.info(f"Applied {len(self._rules[device_id])} firewall rules for {device_id}")
        return True

    def isolate_device(self, device_id: str, reason: str) -> bool:
        """Move a device into the quarantine segment (management-only access)."""
        current = self._device_segment.get(device_id)
        if current and current != QUARANTINE_SEGMENT:
            self._pre_isolation[device_id] = current
        self.assign_device(device_id, QUARANTINE_SEGMENT)
        self._segments[QUARANTINE_SEGMENT].isolated = True
        self._isolation_reason[device_id] = reason
        self._rules[device_id] = self._generate_firewall_rules(
            self._segments[QUARANTINE_SEGMENT], isolated=True)
        logger.warning(f"Device isolated: {device_id} reason={reason}")
        return True

    def restore_device(self, device_id: str) -> bool:
        """Return a previously isolated device to its prior segment."""
        prior = self._pre_isolation.pop(device_id, None)
        if not prior:
            logger.warning(f"restore_device: no prior segment for {device_id}")
            return False
        self.assign_device(device_id, prior)
        self._isolation_reason.pop(device_id, None)
        self.apply_segmentation_rules(device_id)
        logger.info(f"Device restored: {device_id} -> {prior}")
        return True

    def get_segment_topology(self) -> dict:
        """Return a network map: segments, their CIDRs and member devices."""
        return {
            "segments": {
                sid: {
                    "cidr": seg.cidr,
                    "isolated": seg.isolated,
                    "devices": list(seg.allowed_devices),
                }
                for sid, seg in self._segments.items()
            },
            "device_assignments": dict(self._device_segment),
            "isolated_devices": list(self._isolation_reason.keys()),
        }

    # --------------------------- rule generation --------------------------- #
    def _generate_firewall_rules(self, segment: Segment,
                                 isolated: bool = False) -> list[str]:
        """Emit iptables rules implementing the segment's access policy."""
        rules: list[str] = [
            f"# segment {segment.id} ({segment.cidr})",
            f"iptables -N ZTIOT_{segment.id}",
        ]
        if isolated:
            mgmt = self._segments[MANAGEMENT_SEGMENT].cidr
            rules += [
                f"iptables -A OUTPUT -s {segment.cidr} -d {mgmt} -p tcp --dport 8443 -j ACCEPT",
                f"iptables -A INPUT -s {mgmt} -d {segment.cidr} -j ACCEPT",
                f"iptables -A INPUT -s {segment.cidr} -j DROP",
                f"iptables -A OUTPUT -s {segment.cidr} -j DROP",
            ]
            return rules
        # intra-segment traffic allowed; everything else denied by default
        rules += [
            f"iptables -A INPUT -s {segment.cidr} -d {segment.cidr} -j ACCEPT",
            f"iptables -A OUTPUT -s {segment.cidr} -d {self._segments[MANAGEMENT_SEGMENT].cidr} -j ACCEPT",
        ]
        for dest in self._segment_destinations(segment):
            rules.append(f"iptables -A OUTPUT -s {segment.cidr} -d {dest} -j ACCEPT")
        rules += [
            f"iptables -A INPUT -s {segment.cidr} -j DROP",
        ]
        return rules

    def get_device_rules(self, device_id: str) -> list[str]:
        return self._rules.get(device_id, [])

    @staticmethod
    def _segment_destinations(segment: Segment) -> list[str]:
        # Default-allowed destination for any non-isolated segment.
        return ["10.0.3.0/24"] if segment.id != MANAGEMENT_SEGMENT else []

    # --------------------- legacy aliases (back-compat) -------------------- #
    def isolate(self, device_id: str, reason: str = "automated countermeasure") -> bool:
        """Legacy alias used by the AI-defense response engine."""
        return self.isolate_device(device_id, reason)
