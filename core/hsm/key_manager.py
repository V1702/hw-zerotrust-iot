"""Key lifecycle management — generation, rotation, revocation, audit."""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from loguru import logger


@dataclass
class KeyRecord:
    slot_id: int
    key_type: str
    label: str
    created_at: float = field(default_factory=time.time)
    rotated_at: float | None = None
    revoked: bool = False
    rotation_interval_s: float = 86400.0  # 24 h default


class KeyManager:
    def __init__(self, hsm):
        self._hsm = hsm
        self._registry: dict[int, KeyRecord] = {}

    def provision(self, slot_id: int, key_type: str, label: str,
                  rotation_interval_s: float = 86400.0) -> bool:
        ok = self._hsm.generate_key(slot_id, key_type, label)
        if ok:
            self._registry[slot_id] = KeyRecord(slot_id, key_type, label,
                                                 rotation_interval_s=rotation_interval_s)
            logger.info(f"Key provisioned: slot={slot_id} type={key_type} label={label}")
        return ok

    def rotate(self, slot_id: int) -> bool:
        rec = self._registry.get(slot_id)
        if not rec or rec.revoked:
            return False
        ok = self._hsm.generate_key(slot_id, rec.key_type, rec.label)
        if ok:
            rec.rotated_at = time.time()
            logger.info(f"Key rotated: slot={slot_id}")
        return ok

    def revoke(self, slot_id: int):
        rec = self._registry.get(slot_id)
        if rec:
            rec.revoked = True
            logger.warning(f"Key revoked: slot={slot_id}")

    def needs_rotation(self, slot_id: int) -> bool:
        rec = self._registry.get(slot_id)
        if not rec or rec.revoked:
            return False
        last = rec.rotated_at or rec.created_at
        return (time.time() - last) >= rec.rotation_interval_s

    def audit(self) -> list[dict]:
        return [
            {"slot": r.slot_id, "label": r.label, "type": r.key_type,
             "age_s": time.time() - r.created_at,
             "needs_rotation": self.needs_rotation(r.slot_id),
             "revoked": r.revoked}
            for r in self._registry.values()
        ]
