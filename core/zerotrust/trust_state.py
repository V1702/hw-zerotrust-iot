"""Per-device trust-state machine (R1) — Section K of the provisional, exactly.

    TRUSTED -> DEGRADED -> QUARANTINED -> REVOKED      (+ QUARANTINED_PENDING)

The table, its scope notes and the legal-transition matrix live in
``docs/trust_states.md``; every number lives in ``config/r1_consensus.yaml``,
which is frozen. This module holds STATE only. The effects of a transition
(JWT blacklist, nftables isolation, CRL, key destruction) are executed by
``core.ai_defense.response_engine.ResponseEngine``; the effects that are a
*consequence of reading the state* (credential lifetime, policy denial) are
pulled from here by ``AuthEngine`` and ``PolicyEngine``, so they take effect
the instant the state changes rather than when someone remembers to push them.

QUARANTINED_PENDING is an R1 addition, NOT a Section K state (labelled in the
doc): the fail-closed state for "isolation ordered, rule not applied".

Risk score (R1)
---------------
``risk_score(base, sc) = min(1, max(0, base + w * sc))`` where

* ``base`` is the policy engine's pre-R1 heuristic (trust level, denied action,
  time window, unregistered device), in [0, 1];
* ``sc`` is the device's **side-channel term** in [0, 1]:
  ``sc = min(1, max(n_short / T_short, n_long / T_long))`` — how far the device
  is toward each consensus rung (n = attack-voting windows currently in the
  rung, T = its threshold), so sc reaches 1 exactly when a rung alerts;
* ``w`` = ``risk.side_channel_weight`` in the frozen YAML (0.5).

It is monotonic non-decreasing in ``sc`` for ``w >= 0`` (unit-tested).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import yaml
from loguru import logger

R1_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "r1_consensus.yaml"


class TrustState(str, Enum):
    TRUSTED = "TRUSTED"
    DEGRADED = "DEGRADED"
    QUARANTINED = "QUARANTINED"
    QUARANTINED_PENDING = "QUARANTINED_PENDING"   # R1 addition (fail-closed)
    REVOKED = "REVOKED"


#: States in which EVERY action is denied and every credential is dead.
DENY_ALL = frozenset({TrustState.QUARANTINED, TrustState.QUARANTINED_PENDING,
                      TrustState.REVOKED})

T = TrustState
#: docs/trust_states.md "Legal transitions". Same-state is handled separately
#: (idempotent no-op) and is deliberately absent here.
LEGAL: dict[TrustState, frozenset[TrustState]] = {
    T.TRUSTED: frozenset({T.DEGRADED, T.QUARANTINED, T.QUARANTINED_PENDING, T.REVOKED}),
    T.DEGRADED: frozenset({T.TRUSTED, T.QUARANTINED, T.QUARANTINED_PENDING, T.REVOKED}),
    T.QUARANTINED: frozenset({T.TRUSTED, T.REVOKED}),
    T.QUARANTINED_PENDING: frozenset({T.QUARANTINED, T.REVOKED}),
    T.REVOKED: frozenset(),
}

#: Transitions that are legal only through a named guard, never through
#: ``transition()`` directly.
GUARDED = {
    (T.DEGRADED, T.TRUSTED): "maybe_restore_degraded (hold time elapsed)",
    (T.QUARANTINED, T.TRUSTED): "operator_restore (operator + fresh valid record)",
}


class IllegalTransition(Exception):
    """A transition docs/trust_states.md forbids (e.g. REVOKED -> TRUSTED)."""


class UnknownDevice(KeyError):
    """The device has no trust record (never enrolled)."""


@dataclass(frozen=True)
class R1Config:
    short_size: int
    short_threshold: int
    long_size: int
    long_threshold: int
    fault_class: str
    fault_min_windows: int
    fault_of_last: int
    repeated_quarantine_limit: int
    warmup_alert: bool
    qband_size: int
    qband_threshold: int
    drift_size: int
    drift_threshold: int
    degraded_hold_s: float
    credential_lifetime_s: dict
    sensitive_actions: tuple
    side_channel_weight: float
    sla_severity: dict
    source_path: str = ""


def load_r1_config(path: str | Path | None = None) -> R1Config:
    """Parse the frozen YAML. Any missing key raises — no defaults are invented."""
    p = Path(path) if path else R1_CONFIG_PATH
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    c, r, di = d["consensus"], d["revoked"], d["degraded_inputs"]
    return R1Config(
        short_size=int(c["short_rung"]["size"]),
        short_threshold=int(c["short_rung"]["threshold"]),
        long_size=int(c["long_rung"]["size"]),
        long_threshold=int(c["long_rung"]["threshold"]),
        fault_class=str(r["fault_confirm"]["class"]),
        fault_min_windows=int(r["fault_confirm"]["min_windows"]),
        fault_of_last=int(r["fault_confirm"]["of_last"]),
        repeated_quarantine_limit=int(r["repeated_quarantine_limit"]),
        warmup_alert=bool(di["warmup_alert"]),
        qband_size=int(di["quarantine_band_rate"]["size"]),
        qband_threshold=int(di["quarantine_band_rate"]["threshold"]),
        drift_size=int(di["calibration_drift"]["size"]),
        drift_threshold=int(di["calibration_drift"]["threshold"]),
        degraded_hold_s=float(d["degraded_hold_s"]),
        credential_lifetime_s={k: int(v) for k, v in d["credential_lifetime_s"].items()},
        sensitive_actions=tuple(d["sensitive_actions"]),
        side_channel_weight=float(d["risk"]["side_channel_weight"]),
        sla_severity=dict(d["sla_severity"]),
        source_path=str(p),
    )


def risk_score(base: float, side_channel_term: float, weight: float) -> float:
    """``min(1, max(0, base + weight * sc))`` — see the module docstring."""
    sc = min(1.0, max(0.0, float(side_channel_term)))
    return round(min(1.0, max(0.0, float(base) + float(weight) * sc)), 3)


@dataclass
class TrustRecord:
    device_id: str
    state: TrustState
    cert_serial: int | None
    since: float = field(default_factory=time.time)
    quarantine_count: int = 0
    hold_started: float | None = None        # CAPTURE time (s); set while DEGRADED
    side_channel_term: float = 0.0
    risk_score: float = 0.0
    reason: str = "enrolled"
    history: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"device_id": self.device_id, "state": self.state.value,
                "cert_serial": str(self.cert_serial) if self.cert_serial else None,
                "since": self.since, "quarantine_count": self.quarantine_count,
                "side_channel_term": self.side_channel_term,
                "risk_score": self.risk_score, "reason": self.reason,
                "history": list(self.history)}


class TrustStateMachine:
    """Thread-safe store of one ``TrustRecord`` per enrolled device."""

    def __init__(self, config: R1Config | None = None, clock=time.time):
        # The DEGRADED hold counts CAPTURE time: every hold call takes ``at`` =
        # the capture timestamp of the window that caused it. ``clock`` is only
        # the fallback for a caller with no window (a direct API call); it is
        # time.time so the fallback shares the capture timestamps' epoch.
        self.config = config or load_r1_config()
        self._clock = clock
        self._records: dict[str, TrustRecord] = {}
        self._lock = threading.RLock()
        self.audit: list[dict] = []

    # ------------------------------------------------------------ records
    def enroll(self, device_id: str, cert_serial: int | None) -> TrustRecord:
        """Create the record for a newly enrolled device (TRUSTED).

        Refuses to overwrite a live record: a device leaves REVOKED only via
        ``reenroll`` (new certificate), and leaves QUARANTINED only via
        ``operator_restore``.
        """
        with self._lock:
            if device_id in self._records:
                raise IllegalTransition(
                    f"{device_id} is already enrolled "
                    f"({self._records[device_id].state.value}); use reenroll() "
                    f"after REVOKED or operator_restore() after QUARANTINED")
            rec = TrustRecord(device_id, TrustState.TRUSTED, cert_serial)
            self._records[device_id] = rec
            self._log(device_id, None, TrustState.TRUSTED, "enrolled")
            return rec

    def reenroll(self, device_id: str, new_cert_serial: int, operator: str) -> TrustRecord:
        """Section K: "Return from REVOKED requires re-enrolment with a new
        certificate". Not a transition — a new record replaces the dead one."""
        with self._lock:
            old = self._get(device_id)
            if old.state is not TrustState.REVOKED:
                raise IllegalTransition(
                    f"reenroll is only for REVOKED devices; {device_id} is "
                    f"{old.state.value}")
            if new_cert_serial == old.cert_serial:
                raise IllegalTransition("re-enrolment requires a NEW certificate")
            rec = TrustRecord(device_id, TrustState.TRUSTED, new_cert_serial,
                              reason=f"re-enrolled by {operator}")
            self._records[device_id] = rec
            self._log(device_id, TrustState.REVOKED, TrustState.TRUSTED,
                      f"re-enrolment by {operator}, new cert {new_cert_serial}")
            return rec

    def get(self, device_id: str) -> TrustRecord:
        with self._lock:
            return self._get(device_id)

    def state(self, device_id: str) -> TrustState | None:
        """The device's state, or None if it was never enrolled."""
        with self._lock:
            rec = self._records.get(device_id)
            return rec.state if rec else None

    def known(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._records

    def all_records(self) -> dict[str, dict]:
        with self._lock:
            return {k: v.to_dict() for k, v in self._records.items()}

    # -------------------------------------------------------- transitions
    def transition(self, device_id: str, to: TrustState, reason: str,
                   at: float | None = None) -> bool:
        """Move ``device_id`` to ``to``. Returns True iff the state changed.

        Same-state is an idempotent no-op (False). A forbidden move raises
        ``IllegalTransition``; so does a GUARDED one (DEGRADED->TRUSTED,
        QUARANTINED->TRUSTED), which has its own entry point.
        """
        to = TrustState(to)
        with self._lock:
            rec = self._get(device_id)
            frm = rec.state
            if frm is to:
                if to is TrustState.DEGRADED:
                    self.note_alert(device_id, at)
                return False
            if (frm, to) in GUARDED:
                raise IllegalTransition(
                    f"{frm.value} -> {to.value} is only reachable via "
                    f"{GUARDED[(frm, to)]}")
            if to not in LEGAL[frm]:
                raise IllegalTransition(f"{frm.value} -> {to.value} is forbidden "
                                        f"(docs/trust_states.md)")
            self._apply(rec, to, reason, at)
            return True

    def _now(self, at: float | None) -> float:
        return self._clock() if at is None else float(at)

    def note_alert(self, device_id: str, at: float | None = None) -> None:
        """An alert arrived at capture time ``at``: restart the DEGRADED hold
        (Section K [0055])."""
        with self._lock:
            rec = self._get(device_id)
            if rec.state is TrustState.DEGRADED:
                rec.hold_started = self._now(at)

    def maybe_restore_degraded(self, device_id: str, at: float | None = None) -> bool:
        """DEGRADED -> TRUSTED iff the hold elapsed with no alert, measured in
        CAPTURE time: ``at`` is the capture timestamp of the alert-free window
        being processed. Replay speed and wall-clock gaps do not count."""
        with self._lock:
            rec = self._get(device_id)
            if rec.state is not TrustState.DEGRADED or rec.hold_started is None:
                return False
            if self._now(at) - rec.hold_started < self.config.degraded_hold_s:
                return False
            self._apply(rec, TrustState.TRUSTED,
                        f"hold {self.config.degraded_hold_s:g}s elapsed with no alert",
                        at)
            return True

    def operator_restore(self, device_id: str, operator: str,
                         fresh_record_valid: bool) -> TrustRecord:
        """QUARANTINED -> TRUSTED: "operator approval and a fresh valid record".

        The caller (ResponseEngine.restore_device) re-issues the credentials;
        this only checks the guard and moves the state. No automatic path calls
        it.
        """
        with self._lock:
            rec = self._get(device_id)
            if rec.state is not TrustState.QUARANTINED:
                raise IllegalTransition(
                    f"operator_restore needs QUARANTINED; {device_id} is "
                    f"{rec.state.value}")
            if not operator:
                raise IllegalTransition("operator_restore requires an operator id")
            if not fresh_record_valid:
                raise IllegalTransition(
                    "operator_restore requires a fresh valid record")
            self._apply(rec, TrustState.TRUSTED, f"operator restore by {operator}")
            return rec

    # ----------------------------------------------------- side effects in
    def set_side_channel_term(self, device_id: str, sc: float, base: float) -> float:
        with self._lock:
            rec = self._get(device_id)
            rec.side_channel_term = min(1.0, max(0.0, float(sc)))
            rec.risk_score = risk_score(base, rec.side_channel_term,
                                        self.config.side_channel_weight)
            return rec.risk_score

    def side_channel_term(self, device_id: str) -> float:
        with self._lock:
            rec = self._records.get(device_id)
            return rec.side_channel_term if rec else 0.0

    def credential_lifetime_s(self, device_id: str) -> int:
        """Max token age for the device's state; 0 for never-enrolled."""
        st = self.state(device_id)
        if st is None:
            return 0
        return int(self.config.credential_lifetime_s[st.value])

    # ------------------------------------------------------------ internals
    def _get(self, device_id: str) -> TrustRecord:
        rec = self._records.get(device_id)
        if rec is None:
            raise UnknownDevice(device_id)
        return rec

    def _apply(self, rec: TrustRecord, to: TrustState, reason: str,
               at: float | None = None) -> None:
        frm = rec.state
        rec.state = to
        rec.since = time.time()
        rec.reason = reason
        rec.hold_started = self._now(at) if to is TrustState.DEGRADED else None
        if to is TrustState.QUARANTINED:
            rec.quarantine_count += 1
        self._log(rec.device_id, frm, to, reason)

    def _log(self, device_id: str, frm, to, reason: str) -> None:
        entry = {"ts": time.time(), "device_id": device_id,
                 "from": frm.value if frm else None, "to": to.value,
                 "reason": reason}
        self.audit.append(entry)
        rec = self._records.get(device_id)
        if rec is not None:
            rec.history.append(entry)
        logger.warning(f"TRUST {device_id}: {entry['from']} -> {to.value} ({reason})")
