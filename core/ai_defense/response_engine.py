"""Automated defense response + countermeasure dispatch (Task 8.1).

Maps a classified side-channel attack to the correct countermeasure and applies
it in < 100 ms (CRITICAL path).  This closes the zero-trust loop:

    detector -> AttackClassifier -> ResponseEngine -> {key rotation / masking /
    shielding / key-wipe / micro-seg isolation / token revoke / operator alert}

Response policy per attack type:
    NO_ATTACK        -> monitor only
    TIMING / CACHE   -> add timing jitter (100-500us), log
    SPA / DPA        -> rotate session key + enable power masking
    EM               -> enable EM shielding mode + alert operator
    FAULT            -> emergency key wipe + device restart
    COMBINED         -> isolate device + key wipe + alert + escalate

The legacy ``respond(event)`` / ``Countermeasure`` API is retained for
backward compatibility with the AI-defense unit tests and the monitoring loop.

R1 — THE CLOSED LOOP. ``handle_attack(..., context={"consensus": verdict})`` is
what ``MonitoringPipeline`` calls on a per-device CONSENSUS verdict (never per
window). That path drives the Section K trust-state machine
(docs/trust_states.md) and executes each state's effects for real:

    DEGRADED     state change (credential lifetime + sensitive-action denial
                 are read from the state by AuthEngine / PolicyEngine)
    QUARANTINED  QUARANTINED_PENDING first (fail closed) -> every JWT jti
                 blacklisted -> nftables quarantine applied -> read back ->
                 SoftHSM session key rotated -> QUARANTINED
    REVOKED      REVOKED -> certificate revoked (ledger, durable) -> credentials
                 + isolation as above -> every SoftHSM key of the device
                 destroyed -> ack; CRL re-signed, published, broker SIGHUP
                 after the ack (R3: the refusal never waits on the CRL)

Nothing on this path swallows an exception or probes for a method with
``hasattr``/``getattr``: a collaborator that lacks a method raises. A network
or HSM failure leaves the device in QUARANTINED_PENDING (all access denied),
marks the SLA record failed and raises ``EnforcementError``.
"""
from __future__ import annotations

import datetime
import os
import secrets
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from enum import Enum

from cryptography import x509
from loguru import logger

from core.ai_defense.attack_classifier import AttackType
from core.ai_defense.countermeasures import Countermeasures
from core.hsm.hsm_interface import HSMError
from core.zerotrust import crl_stage
from core.zerotrust.crl_publisher import CRLPublishError
from core.zerotrust.net_enforcer import NetworkEnforcementError
from core.zerotrust.revocation_ledger import device_of
from core.zerotrust.trust_state import TrustState

#: R3: the CRL publish of a REVOKED device starts once its refusal is observed in
#: force (:meth:`ResponseEngine.refusal_in_force`) or, failing that, this long after
#: the ack -- so it never competes with the refusal for the CPU or the disk.
CRL_DEFER_MAX_S = 0.5
#: R3: the CRL worker thread runs at this nice level (Linux; per-thread)
CRL_WORKER_NICE = 10

#: Failures an enforcement step is ALLOWED to report as a failed enforcement.
#: Anything else (AttributeError from a missing method, TypeError, ...) is a
#: bug and propagates.
ENFORCEMENT_FAILURES = (NetworkEnforcementError, HSMError, CRLPublishError)


class EnforcementError(RuntimeError):
    """An effect could not be applied. The device is left fail-closed."""

    def __init__(self, device_id: str, stage: str, cause: Exception, result=None):
        super().__init__(f"{device_id}: enforcement failed at {stage}: "
                         f"{type(cause).__name__}: {cause}")
        self.device_id = device_id
        self.stage = stage
        self.cause = cause
        self.result = result


# --------------------------------------------------------------------------- #
# Legacy countermeasure enum / map (kept for back-compat)
# --------------------------------------------------------------------------- #
class Countermeasure(str, Enum):
    LOG_ONLY = "log_only"
    RATE_LIMIT = "rate_limit"
    REVOKE_SESSION = "revoke_session"
    ISOLATE_DEVICE = "isolate_device"
    ROTATE_KEYS = "rotate_keys"
    ALERT_OPERATOR = "alert_operator"
    FIRMWARE_ATTESTATION = "firmware_attestation"


ATTACK_RESPONSE_MAP: dict[str, list[Countermeasure]] = {
    "spa_attack": [Countermeasure.LOG_ONLY, Countermeasure.ALERT_OPERATOR],
    "dpa_attack": [Countermeasure.ROTATE_KEYS, Countermeasure.ALERT_OPERATOR],
    "timing_attack": [Countermeasure.RATE_LIMIT, Countermeasure.REVOKE_SESSION],
    "em_attack": [Countermeasure.ISOLATE_DEVICE, Countermeasure.FIRMWARE_ATTESTATION],
    "fault_injection": [Countermeasure.ISOLATE_DEVICE, Countermeasure.REVOKE_SESSION,
                        Countermeasure.ALERT_OPERATOR],
    "cache_timing": [Countermeasure.RATE_LIMIT, Countermeasure.ALERT_OPERATOR],
    "combined_attack": [Countermeasure.ISOLATE_DEVICE, Countermeasure.ROTATE_KEYS,
                        Countermeasure.REVOKE_SESSION, Countermeasure.ALERT_OPERATOR],
    "SPA": [Countermeasure.LOG_ONLY, Countermeasure.ALERT_OPERATOR],
    "DPA": [Countermeasure.ROTATE_KEYS, Countermeasure.ALERT_OPERATOR],
    "TIMING": [Countermeasure.RATE_LIMIT, Countermeasure.REVOKE_SESSION],
    "EM": [Countermeasure.ISOLATE_DEVICE, Countermeasure.FIRMWARE_ATTESTATION],
    "FAULT": [Countermeasure.ISOLATE_DEVICE, Countermeasure.REVOKE_SESSION,
              Countermeasure.ALERT_OPERATOR],
    "CACHE": [Countermeasure.RATE_LIMIT, Countermeasure.ALERT_OPERATOR],
    "COMBINED": [Countermeasure.ISOLATE_DEVICE, Countermeasure.ROTATE_KEYS,
                 Countermeasure.REVOKE_SESSION, Countermeasure.ALERT_OPERATOR],
}


# --------------------------------------------------------------------------- #
# Phase 8 result records
# --------------------------------------------------------------------------- #
@dataclass
class ResponseRecord:
    device_id: str
    attack_type: str
    severity: str
    actions: list
    response_time_ms: float
    success: bool
    timestamp: float = field(default_factory=time.time)


@dataclass
class ResponseResult:
    device_id: str
    attack_type: str
    severity: str
    actions_taken: list
    response_time_ms: float
    success: bool
    timestamp: float = field(default_factory=time.time)
    #: R1 consensus path only: trust state after the response, the verdict,
    #: and perf_counter_ns stamps per enforcement stage (``consensus`` first).
    trust_state: str | None = None
    verdict: dict | None = None
    stamps: dict = field(default_factory=dict)
    error: str | None = None

    def __getitem__(self, k):
        return getattr(self, k)

    def to_dict(self) -> dict:
        return {"device_id": self.device_id, "attack_type": self.attack_type,
                "severity": self.severity, "actions_taken": self.actions_taken,
                "response_time_ms": self.response_time_ms, "success": self.success,
                "timestamp": self.timestamp, "trust_state": self.trust_state,
                "verdict": self.verdict, "stamps": dict(self.stamps),
                "error": self.error}


def _lower_priority() -> None:
    if sys.platform == "linux":                 # nice is per-thread on Linux
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), CRL_WORKER_NICE)


class ResponseEngine:
    def __init__(self, policy_engine=None, micro_seg=None, key_manager=None,
                 mqtt_client=None, alerter=None, auth_engine=None,
                 countermeasures: Countermeasures | None = None, *,
                 trust_states=None, net_enforcer=None, identity_manager=None,
                 crl_publisher=None, sla_monitor=None, consensus=None):
        self._policy = policy_engine
        # R1 collaborators (all required by the consensus path; checked there)
        self.trust_states = trust_states
        self.net_enforcer = net_enforcer
        self.identity_manager = identity_manager
        self.crl_publisher = crl_publisher
        # R3: the signed CRL is published here, AFTER the refusal is in force; one
        # worker, so publishes are serial and each one lists every ledger revocation
        self._crl_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="crl",
                                              initializer=_lower_priority)
        self.crl_pending: Future | None = None
        # R3: CRL deferral. ON is the only production value; the R3 latency A/B harness
        # alone turns it off, on its own in-process engine (no env/config reaches it)
        self._crl_defer = True
        self._crl_gates: dict[str, threading.Event] = {}
        self.sla_monitor = sla_monitor
        self.consensus = consensus
        self._seg = micro_seg
        self._keys = key_manager
        self._mqtt = mqtt_client
        self._alerter = alerter
        self._auth = auth_engine
        self._cm = countermeasures or Countermeasures(mqtt_client=mqtt_client)
        self._history: list[ResponseRecord] = []
        self._response_log: list[dict] = []   # legacy

    # ===================================================================== #
    # Phase 8 — primary entry point
    # ===================================================================== #
    def handle_attack(self, device_id: str, classification, context: dict | None = None) -> ResponseResult:
        """Dispatch the correct countermeasure for a classified attack (< 100ms)."""
        context = context or {}
        if context.get("consensus") is not None:
            return self._handle_consensus(device_id, classification,
                                          context["consensus"],
                                          context.get("t_consensus_ns"),
                                          context.get("capture_ts"))
        t0 = time.perf_counter()
        atype = self._attack_type(classification)
        severity = self._severity(classification, atype)
        actions: list[str] = []
        success = True

        try:
            if atype == AttackType.NO_ATTACK:
                actions.append("monitor")
            elif atype in (AttackType.TIMING, AttackType.CACHE):
                self._apply_timing_jitter(device_id)
                actions += ["timing_jitter", "log_event"]
            elif atype in (AttackType.SPA, AttackType.DPA):
                self._rotate_session_key(device_id)
                self._cm.enable_power_masking(device_id)
                actions += ["rotate_session_key", "enable_power_masking"]
            elif atype == AttackType.EM:
                self._cm.enable_em_shielding_mode(device_id)
                self._alert_and_escalate(device_id, atype.name, severity)
                actions += ["em_shielding", "alert_operator"]
            elif atype == AttackType.FAULT:
                self._emergency_key_wipe(device_id)
                self._restart_device(device_id)
                actions += ["emergency_key_wipe", "device_restart"]
            elif atype == AttackType.COMBINED:
                self._isolate_device(device_id, "combined multi-vector attack")
                self._emergency_key_wipe(device_id)
                self._alert_and_escalate(device_id, atype.name, severity)
                actions += ["isolate_device", "emergency_key_wipe",
                            "alert_operator", "escalate"]
            elif atype == AttackType.UNKNOWN:
                # open-set anomaly (v4/v5 9th head): flag for human review.
                # ABSTAIN/escalate ONLY — explicitly NOT _emergency_key_wipe /
                # _isolate_device: a single UNKNOWN may be a benign-noise
                # false alarm and must stay operator-recoverable; attack
                # bursts escalate at CAMPAIGN level via the sliding window.
                self._alert_and_escalate(device_id, atype.name, severity)
                actions += ["alert_operator", "log_event", "monitor"]
        except ENFORCEMENT_FAILURES as exc:
            success = False
            logger.error(f"handle_attack failed for {device_id}: "
                         f"{type(exc).__name__}: {exc}")

        response_ms = (time.perf_counter() - t0) * 1000
        record = ResponseRecord(device_id, atype.name, severity, actions,
                                response_ms, success)
        self._history.append(record)
        logger.info(f"Response[{atype.name}] device={device_id} "
                    f"actions={actions} in {response_ms:.2f}ms")
        return ResponseResult(device_id, atype.name, severity, actions,
                              response_ms, success)

    # ===================================================================== #
    # R1 — consensus verdict -> trust state -> enforcement
    # ===================================================================== #
    def _require_r1(self) -> None:
        missing = [n for n, v in (("trust_states", self.trust_states),
                                  ("auth_engine", self._auth),
                                  ("policy_engine", self._policy),
                                  ("key_manager", self._keys),
                                  ("net_enforcer", self.net_enforcer),
                                  ("micro_seg", self._seg),
                                  ("identity_manager", self.identity_manager),
                                  ("crl_publisher", self.crl_publisher),
                                  ("sla_monitor", self.sla_monitor)) if v is None]
        if missing:
            raise RuntimeError(f"consensus enforcement needs {missing}; the "
                               f"gateway must inject real collaborators")

    def _handle_consensus(self, device_id: str, classification, verdict,
                          t_consensus_ns: int | None,
                          capture_ts: float | None = None) -> ResponseResult:
        """Drive the trust-state machine from one consensus verdict."""
        self._require_r1()
        stamps = {"consensus": t_consensus_ns or time.perf_counter_ns()}
        trust = self.trust_states
        atype = self._attack_type(classification)
        frm = trust.get(device_id).state          # raises UnknownDevice

        # risk WITH the side-channel term (the base excludes it: sc forced 0)
        base = self._policy.calculate_risk_score(
            device_id, "verdict:risk", {"trust_level": "hardware",
                                        "side_channel_term": 0.0})
        trust.set_side_channel_term(device_id, verdict.side_channel_term, base)

        target = verdict.level
        reason = ", ".join(verdict.conditions) or "consensus"
        if (target is TrustState.QUARANTINED
                and frm in (TrustState.TRUSTED, TrustState.DEGRADED)
                and trust.get(device_id).quarantine_count + 1
                >= trust.config.repeated_quarantine_limit):
            target, reason = TrustState.REVOKED, f"repeated quarantine ({reason})"

        actions: list[str] = []
        try:
            if frm is TrustState.REVOKED or target is None:
                actions.append(f"noop:{frm.value}")
            elif target is TrustState.REVOKED:
                self._enter_revoked(device_id, reason, stamps, actions)
            elif frm is TrustState.QUARANTINED:
                # No automatic path out of, or sideways from, QUARANTINED.
                actions.append("noop:QUARANTINED")
            elif target is TrustState.QUARANTINED:
                # also the retry path out of QUARANTINED_PENDING
                self._enter_quarantined(device_id, reason, stamps, actions)
            elif frm is TrustState.QUARANTINED_PENDING:
                actions.append("noop:QUARANTINED_PENDING")
            else:  # DEGRADED
                changed = trust.transition(device_id, TrustState.DEGRADED, reason,
                                           at=capture_ts)
                stamps["trust_change"] = time.perf_counter_ns()
                actions.append("degraded" if changed else "degraded_hold_reset")
        except ENFORCEMENT_FAILURES as exc:
            error = f"{type(exc).__name__}: {exc}"
            stage = list(stamps)[-1]
            result = self._consensus_result(device_id, atype, verdict, actions,
                                            stamps, success=False, error=error)
            logger.error(f"ENFORCEMENT FAILED for {device_id} after stage "
                         f"'{stage}': {error}; device is "
                         f"{trust.state(device_id).value} (fail closed)")
            raise EnforcementError(device_id, stage, exc, result) from exc
        return self._consensus_result(device_id, atype, verdict, actions, stamps,
                                      success=True, error=None)

    def enforce_schr(self, device_id: str, target: TrustState, reason: str) -> ResponseResult:
        """R2: drive the trust machine from the SCHR layer, not from a detection.

        ``target`` is DEGRADED (a missed ``T_fresh``) or QUARANTINED (stale past
        ``T_stale``, or an invalid record on an authenticated channel). The
        effects are R1's, unchanged: DEGRADED is a state change whose
        credential-lifetime and sensitive-action consequences are read from it;
        QUARANTINED runs ``_enter_quarantined`` (QUARANTINED_PENDING first, JWT
        blacklist, nft set element + readback, session key rotation). The same
        repeated-quarantine rule applies as for a consensus verdict.
        """
        self._require_r1()
        if target not in (TrustState.DEGRADED, TrustState.QUARANTINED):
            raise ValueError(f"SCHR enforcement is DEGRADED or QUARANTINED, not {target}")
        stamps = {"schr_verdict": time.perf_counter_ns()}
        trust = self.trust_states
        frm = trust.get(device_id).state          # raises UnknownDevice
        actions: list[str] = []
        error = None
        success = True
        try:
            if frm in (TrustState.REVOKED, TrustState.QUARANTINED,
                       TrustState.QUARANTINED_PENDING) and target is TrustState.DEGRADED:
                actions.append(f"noop:{frm.value}")
            elif target is TrustState.QUARANTINED:
                if frm is TrustState.REVOKED:
                    actions.append("noop:REVOKED")
                elif frm is TrustState.QUARANTINED:
                    actions.append("noop:QUARANTINED")
                elif (frm in (TrustState.TRUSTED, TrustState.DEGRADED)
                      and trust.get(device_id).quarantine_count + 1
                      >= trust.config.repeated_quarantine_limit):
                    self._enter_revoked(device_id, f"repeated quarantine ({reason})",
                                        stamps, actions)
                else:
                    self._enter_quarantined(device_id, reason, stamps, actions)
            else:
                changed = trust.transition(device_id, TrustState.DEGRADED, reason)
                stamps["trust_change"] = time.perf_counter_ns()
                actions.append("degraded" if changed else "degraded_hold_reset")
        except ENFORCEMENT_FAILURES as exc:
            success, error = False, f"{type(exc).__name__}: {exc}"
            logger.error(f"SCHR ENFORCEMENT FAILED for {device_id}: {error}; device is "
                         f"{trust.state(device_id).value} (fail closed)")
        state = trust.state(device_id)
        total_ms = (time.perf_counter_ns() - stamps["schr_verdict"]) / 1e6
        sev = trust.config.sla_severity.get(state.value, "MEDIUM")
        if success and not all(a.startswith("noop:") for a in actions) or not success:
            self.sla_monitor.record_response(
                f"{device_id}:{target.value}:{stamps['schr_verdict']}", total_ms, sev,
                success=success)
        self._history.append(ResponseRecord(device_id, "SCHR", sev, actions, total_ms,
                                            success))
        result = ResponseResult(device_id, "SCHR", sev, actions, total_ms, success,
                                trust_state=state.value,
                                verdict={"source": "schr", "reason": reason,
                                         "target": target.value},
                                stamps=dict(stamps), error=error)
        if not success:
            raise EnforcementError(device_id, list(stamps)[-1],
                                   RuntimeError(error), result)
        return result

    def _isolate_network(self, device_id: str, reason: str, stamps: dict,
                         actions: list) -> None:
        ip = self._seg.get_device_ip(device_id)
        if ip is None:
            raise NetworkEnforcementError(f"{device_id} has no known address")
        applied = self.net_enforcer.apply(device_id, ip)
        stamps["nft_applied"] = time.perf_counter_ns()
        self.net_enforcer.confirm(device_id)
        stamps["nft_readback"] = time.perf_counter_ns()
        self._seg.isolate_device(device_id, reason)
        actions.append("nft_quarantine_applied" if applied
                       else "nft_quarantine_present")

    def _enter_quarantined(self, device_id: str, reason: str, stamps: dict,
                           actions: list) -> None:
        trust = self.trust_states
        if trust.state(device_id) is not TrustState.QUARANTINED_PENDING:
            trust.transition(device_id, TrustState.QUARANTINED_PENDING, reason)
        stamps["trust_change"] = time.perf_counter_ns()
        jtis = self._auth.revoke_device(device_id)
        stamps["jwt_blacklisted"] = time.perf_counter_ns()
        actions.append(f"jwt_blacklisted:{len(jtis)}")
        self._isolate_network(device_id, reason, stamps, actions)
        self._keys.rotate_session_key(device_id)
        stamps["session_key_rotated"] = time.perf_counter_ns()
        actions.append("session_key_rotated")
        trust.transition(device_id, TrustState.QUARANTINED, reason)
        stamps["quarantined"] = time.perf_counter_ns()

    def _enter_revoked(self, device_id: str, reason: str, stamps: dict,
                       actions: list) -> None:
        """REVOKED, in an order neither a process kill nor a power loss can defeat.

        COMMIT POINT = the ledger write (``revoke_certificate(sync=True)``), taken
        FIRST and DURABLE when it returns (file fsync, rename, directory fsync):
        after it :meth:`recover_revocations` rolls every later step forward at the
        next start (the published CRL, the broker's copy, the broker reload, the key
        zeroisation, the trust state). Before it nothing durable has happened, so a
        crash there leaves no half-revocation and nothing was acknowledged. Only the
        in-memory trust move precedes the commit, so a failure of the commit leaves
        the device REVOKED, fail closed.

        R3: the REFUSAL does not wait on the CRL. From the trust move on, the broker's
        live check (go-auth -> ``/mqtt/user`` -> ``AuthEngine.validate_token``, which
        denies every DENY_ALL state) refuses the device; then its jtis are blacklisted,
        nftables isolates it and its keys are destroyed. The return of this method is
        the acknowledgement; the ledger is on stable storage before it. The signed CRL
        (build, PKCS#11 sign, durable write, broker copy, SIGHUP, crlnumber advance) is
        published by ``_crl_worker`` AFTER the ack; a kill before it lands is rolled
        forward by :meth:`recover_revocations` from the ledger. The publish itself is
        DEFERRED until :meth:`refusal_in_force` (at most ``CRL_DEFER_MAX_S``) and runs at
        a lower priority, so it never competes with the refusal."""
        trust = self.trust_states
        trust.transition(device_id, TrustState.REVOKED, reason)
        stamps["trust_change"] = time.perf_counter_ns()
        serial = trust.get(device_id).cert_serial
        if not self.identity_manager.revoke_certificate(device_id, reason, sync=True):
            raise CRLPublishError(f"revoke_certificate({device_id}) revoked nothing")
        stamps["cert_revoked"] = time.perf_counter_ns()
        jtis = self._auth.revoke_device(device_id)
        stamps["jwt_blacklisted"] = time.perf_counter_ns()
        actions.append(f"jwt_blacklisted:{len(jtis)}")
        self._isolate_network(device_id, reason, stamps, actions)
        wiped = self._keys.wipe_device_keys(device_id)
        # R2: the verifier-side PUF/SCHR/session keys in the token go too -- the
        # device must re-enrol (Section K: REVOKED needs re-enrolment)
        wiped += self.identity_manager.puf_registry.destroy(device_id)
        stamps["keys_zeroized"] = time.perf_counter_ns()
        self._crl_gates[device_id] = threading.Event()
        self.crl_pending = self._crl_worker.submit(self._publish_crl, device_id, serial,
                                                   stamps)
        actions += ["cert_revoked", f"keys_zeroized:{wiped}", "crl_publish_queued"]

    def _publish_crl(self, device_id: str, serial: int, stamps: dict) -> dict:
        """The CRL half of REVOKED, on ``_crl_worker``. Writes its stages into
        ``stamps`` (the caller's dict, already returned) and returns it.
        shortcut: a failed publish is logged and retried only by the next start-up
        reconciliation; the live check and nftables keep refusing the device meanwhile."""
        gate = self._crl_gates.get(device_id)
        if self._crl_defer and gate is not None:
            gate.wait(CRL_DEFER_MAX_S)
        self._crl_gates.pop(device_id, None)    # after the wait: a late release is harmless
        stamps["crl_start"] = time.perf_counter_ns()
        try:
            published = self.crl_publisher.publish(must_contain=serial, defer_crlnumber=True,
                                                   stamps=stamps)
            stamps["crl_published"] = time.perf_counter_ns()
            self.crl_publisher.reload_broker()
            stamps["broker_reload_sent"] = time.perf_counter_ns()
            self.identity_manager.flush_ledger_async(
                advance_crlnumber_to=published.get("ledger_crlnumber"), flush_ledger=False)
        except Exception as exc:
            logger.error(f"CRL publish for REVOKED {device_id} (serial {serial}) FAILED: "
                         f"{type(exc).__name__}: {exc}; refused by the live check, "
                         f"CRL re-published at the next start")
            raise
        return stamps

    def refusal_in_force(self, device_id: str) -> None:
        """The REVOKED device's refusal has been observed; its deferred CRL may start."""
        gate = self._crl_gates.get(device_id)
        if gate is not None:
            gate.set()

    def wait_crl(self, timeout: float | None = 30.0) -> dict | None:
        """Block until the last queued CRL publish has finished; re-raises its error."""
        return None if self.crl_pending is None else self.crl_pending.result(timeout)

    def _import_from_crls(self, listed: dict, report: dict) -> None:
        """RECONCILIATION (R2 FU1 item 2): the last published, signed CRL is itself a
        durable record. Every serial a CRL of OUR CA lists that the ledger lacks is
        re-entered as REVOKED (durably), before anything is re-signed from the ledger
        -- so a re-issue can never forget it. The certificate's real expiry is not in
        the CRL; the line gets a far expiry, so it never ages out of later lists."""
        ledger = self.identity_manager.ledger
        far = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3650)
        for label, serials in listed.items():
            for serial, when in sorted((serials or {}).items()):
                if not ledger.is_revoked(serial):
                    ledger.revoke(serial, f"/CN=recovered-from-{label}-crl", far,
                                  "unspecified", at=when, sync=True)
                    report["imported_from_crl"].append(serial)
                    logger.error(f"revocation recovery: serial {serial} was in the {label} "
                                 f"CRL but not in the ledger; written back")

    def recover_revocations(self) -> dict:
        """Roll every committed revocation forward. Run at gateway start-up
        (``gateway.startup.bootstrap``), BEFORE the gateway serves anything.

        The ledger (``index.txt``) is the authority; the published CRL, the broker's
        copy, the broker's loaded list, the PUF keys, the session keys and the trust
        state are all derived from it, and a kill can land between any two of them.
        So, idempotently:

        1. a revocation that a signed list carries but the ledger lost (power loss
           took the unsynced ledger rename, a list survived) is written back into the
           ledger -- a CRL of OUR CA is evidence, and a revocation is never undone;
        2. if the published CRL or the broker's copy lacks a ledger revocation, the
           CRL is re-signed from the ledger and re-staged;
        3. the broker is told to reload (a SIGHUP that was never sent is the gap);
        4. each revoked device: PUF/SCHR/session keys destroyed, tokens blacklisted,
           trust state REVOKED (a fresh process has no trust record at all).

        A CRL on disk that is not signed by our CA raises (fail closed): the
        gateway does not start over a list it cannot trust. Returns a report."""
        self._require_r1()
        ident, pub, trust = self.identity_manager, self.crl_publisher, self.trust_states
        ledger = ident.ledger
        ca = x509.load_pem_x509_certificate(ident.get_ca_cert_pem())
        report: dict = {"imported_from_crl": [], "republished": False,
                        "broker_reloaded": False, "devices": []}

        listed: dict[str, dict[int, datetime.datetime] | None] = {}
        foreign: list[str] = []
        for label, path in (("published", pub.crl_path), ("broker_copy", pub.broker_copy)):
            if path is None or not Path(path).exists():
                listed[label] = None
                continue
            crl = x509.load_pem_x509_crl(Path(path).read_bytes())
            if crl.issuer != ca.subject or not crl.is_signature_valid(ca.public_key()):
                # another CA's list: no evidence about OUR revocations. Harmless while
                # the ledger holds none; with revocations to enforce it is fatal below.
                foreign.append(str(path))
                listed[label] = None
                continue
            listed[label] = {r.serial_number: r.revocation_date_utc for r in crl}

        self._import_from_crls(listed, report)

        revoked = ledger.revoked()
        if foreign:
            report["foreign_crl"] = foreign
            if revoked:
                raise CRLPublishError(
                    f"{foreign} is not a CRL signed by the gateway CA but the ledger holds "
                    f"{len(revoked)} revocation(s) to enforce: refusing to start over a "
                    f"revocation list that cannot be trusted")
            logger.warning(f"revocation recovery: {foreign} is another CA's CRL; the ledger "
                           f"holds no revocations, so nothing to enforce yet")
        if revoked:
            have = {k: set(v or ()) for k, v in listed.items()}
            lacking = {s for s in revoked if s not in have["published"]
                       or (pub.broker_copy is not None and s not in have["broker_copy"])}
            if lacking:
                out = pub.publish(must_contain=max(lacking), defer_crlnumber=True)
                report["republished"] = True
                missing = set(revoked) - set(out["revoked_serials"])
                if missing:
                    raise CRLPublishError(f"re-published CRL still lacks {sorted(missing)}")
                ledger.advance_crlnumber(out["crl_number"])
            pub.reload_broker()
            report["broker_reloaded"] = True

        for serial, entry in sorted(revoked.items()):
            dev = device_of(entry)
            if dev is None:
                continue
            wiped = self._keys.wipe_device_keys(dev)
            # the key METADATA store is per process: a restarted gateway no longer
            # lists the keys a dead one created, so the token is asked by label too
            hsm = self._keys.hsm
            for label in (self._keys.session_label(dev), f"device-identity-{dev}"):
                handle = hsm.find_key(label)
                if handle is not None:
                    hsm.destroy_key(handle)
                    wiped += 1
            wiped += ident.puf_registry.destroy(dev)
            self._auth.revoke_device(dev)
            if not trust.known(dev):
                trust.enroll(dev, serial)
            if trust.state(dev) is not TrustState.REVOKED:
                trust.transition(dev, TrustState.REVOKED, "recovered from the revocation ledger")
            report["devices"].append({"device_id": dev, "serial": serial, "keys_wiped": wiped})
        # the openssl side numbers its next CRL from the ledger's crlnumber, which the
        # REVOKED path advances LAST: a kill before that leaves it at or below the CRL
        # already published, and a scheduled re-issue would number backwards
        for path in (pub.crl_path, pub.broker_copy):
            if path is not None and Path(path).exists():
                number = crl_stage.crl_number(Path(path).read_bytes())
                if number:
                    ledger.advance_crlnumber(number)
        ledger.flush()
        pub.flush()
        report["revoked"] = sorted(revoked)
        if report["imported_from_crl"] or report["republished"]:
            logger.warning(f"revocation recovery repaired state: {report}")
        return report

    def _consensus_result(self, device_id, atype, verdict, actions, stamps,
                          success: bool, error: str | None) -> ResponseResult:
        state = self.trust_states.state(device_id)
        sev = (self.trust_states.config.sla_severity.get(state.value, "MEDIUM")
               if verdict.level else "LOW")
        total_ms = (list(stamps.values())[-1] - stamps["consensus"]) / 1e6
        enforced = verdict.level is not None and not all(
            a.startswith("noop:") for a in actions)
        if enforced or not success:
            self.sla_monitor.record_response(
                f"{device_id}:{verdict.level.value}:{stamps['consensus']}",
                total_ms, sev, success=success)
        self._history.append(ResponseRecord(device_id, atype.name, sev, actions,
                                            total_ms, success))
        logger.info(f"Consensus response device={device_id} -> {state.value} "
                    f"actions={actions} in {total_ms:.2f}ms")
        return ResponseResult(device_id, atype.name, sev, actions, total_ms,
                              success, trust_state=state.value,
                              verdict=verdict.to_dict(), stamps=dict(stamps),
                              error=error)

    def restore_device(self, device_id: str, operator: str,
                       fresh_record_valid: bool) -> dict:
        """Operator restore, QUARANTINED -> TRUSTED (Section K [0055]).

        Never called automatically. Re-issues credentials (new certificate,
        new session key), releases the nftables quarantine, resets the device's
        consensus windows and logs who did it. Old JWTs stay blacklisted; the
        device must authenticate again.
        """
        self._require_r1()
        from core.zerotrust.trust_state import IllegalTransition
        trust = self.trust_states
        if trust.state(device_id) is not TrustState.QUARANTINED:
            raise IllegalTransition(f"restore needs QUARANTINED; {device_id} is "
                                    f"{trust.state(device_id).value}")
        if not operator:
            raise IllegalTransition("operator restore requires an operator id")
        if not fresh_record_valid:
            # BEFORE any effect: a refused restore must leave the quarantine
            # (nft rule, certificate, session key) exactly as it was
            raise IllegalTransition(
                "operator restore requires a fresh valid record (SCHR)")
        released = self.net_enforcer.release(device_id)
        self._seg.restore_device(device_id)
        cert = self.identity_manager.renew_certificate(device_id)
        handle = self._keys.rotate_session_key(device_id)[1]
        if self.consensus is not None:
            self.consensus.reset(device_id)
        rec = trust.operator_restore(device_id, operator, fresh_record_valid)
        rec.cert_serial = cert.serial
        logger.warning(f"OPERATOR RESTORE {device_id} by {operator}: "
                       f"{released} nft rules released, new cert {cert.serial}")
        return {"device_id": device_id, "operator": operator,
                "nft_rules_released": released, "new_cert_serial": cert.serial,
                "new_cert_pem": cert.cert_pem.decode(),
                "new_session_key_handle": handle, "state": rec.state.value}

    # ----------------------------- actions --------------------------------- #
    def _apply_timing_jitter(self, device_id: str, duration_ms: int = 300) -> None:
        """Enable random 100-500us timing jitter on the device (non-blocking)."""
        jitter_us = self._cm.add_timing_jitter(100, 500)
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd",
                               f"enable_jitter:{jitter_us}us:{duration_ms}ms")
        logger.debug(f"Timing jitter {jitter_us}us enabled on {device_id}")

    def _rotate_session_key(self, device_id: str) -> bool:
        """Rotate the device's AES-256 session key in the HSM and signal it.

        R1: this called ``self._keys.rotate(device_id)`` — a method KeyManager
        never had — inside ``except Exception: pass``, so no key was ever
        rotated and nothing said so. It now calls the real method and raises.
        """
        if self._keys is not None:
            self._keys.rotate_session_key(device_id)
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/key",
                               f"rotate:{secrets.token_hex(8)}")
        logger.warning(f"Session key rotated for {device_id}")
        return True

    def _isolate_device(self, device_id: str, reason: str) -> bool:
        """Quarantine the device, revoke its tokens and block MQTT."""
        if self._seg is not None:
            self._seg.isolate_device(device_id, reason)
            if self.net_enforcer is not None:
                ip = self._seg.get_device_ip(device_id)
                if ip is None:
                    raise NetworkEnforcementError(f"{device_id} has no known address")
                self.net_enforcer.isolate(device_id, ip)
        if self._auth is not None:
            self._auth.revoke_device(device_id)
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd", "block")
        logger.warning(f"Device isolated: {device_id} reason={reason}")
        return True

    def _emergency_key_wipe(self, device_id: str) -> bool:
        """Destroy every HSM key of the device.

        R1: this probed three method names with getattr and swallowed every
        exception, then tried ``policy.revoke_device`` — which PolicyEngine
        never had. Access denial now comes from the trust state; the wipe calls
        the one real method and raises.
        """
        if self._keys is not None:
            self._keys.wipe_device_keys(device_id)
        logger.critical(f"EMERGENCY KEY WIPE: {device_id}")
        return True

    def _restart_device(self, device_id: str) -> None:
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd", "restart")
        logger.warning(f"Device restart requested: {device_id}")

    def _alert_and_escalate(self, device_id: str, attack: str, severity: str) -> None:
        if self._alerter is None:
            logger.critical(f"[OPERATOR ALERT] {severity} {attack} on {device_id}")
            return
        alert = self._alerter.create_alert(
            device_id, {"class_name": attack, "risk_level": severity,
                        "confidence": 1.0})
        self._alerter.escalate_alert(alert.alert_id)

    # ------------------------------- stats --------------------------------- #
    def get_response_history(self, device_id: str, hours: int = 24) -> list[ResponseRecord]:
        cutoff = time.time() - hours * 3600
        return [r for r in self._history
                if r.device_id == device_id and r.timestamp >= cutoff]

    def get_response_stats(self) -> dict:
        if not self._history:
            return {"total_responses": 0, "avg_response_ms": 0.0,
                    "max_response_ms": 0.0, "by_attack": {}, "success_rate": 1.0}
        times = [r.response_time_ms for r in self._history]
        by_attack: dict[str, int] = {}
        for r in self._history:
            by_attack[r.attack_type] = by_attack.get(r.attack_type, 0) + 1
        return {
            "total_responses": len(self._history),
            "avg_response_ms": round(sum(times) / len(times), 3),
            "max_response_ms": round(max(times), 3),
            "by_attack": by_attack,
            "success_rate": sum(r.success for r in self._history) / len(self._history),
        }

    def get_dashboard_metrics(self, hours: int = 24) -> dict:
        """Aggregate response history for the system-health dashboard (Task 11.3).

        Returns attacks-detected count, per-class breakdown and avg/p95/p99
        response latencies over the last ``hours`` window.
        """
        cutoff = time.time() - hours * 3600
        recent = [r for r in self._history if r.timestamp >= cutoff]
        attacks = [r for r in recent if r.attack_type != "NO_ATTACK"]
        breakdown: dict[str, int] = {}
        for r in attacks:
            breakdown[r.attack_type] = breakdown.get(r.attack_type, 0) + 1
        times = sorted(r.response_time_ms for r in recent)
        if times:
            import numpy as np
            rt = {"avg": round(float(np.mean(times)), 3),
                  "p95": round(float(np.percentile(times, 95)), 3),
                  "p99": round(float(np.percentile(times, 99)), 3)}
        else:
            rt = {"avg": 0.0, "p95": 0.0, "p99": 0.0}
        return {"attacks_detected": len(attacks),
                "attack_breakdown": breakdown,
                "response_times": rt}

    # ------------------------------ helpers -------------------------------- #
    @staticmethod
    def _attack_type(classification) -> AttackType:
        at = getattr(classification, "attack_type", None)
        if isinstance(at, AttackType):
            return at
        if isinstance(at, str):
            try:
                return AttackType[at]
            except KeyError:
                pass
        if isinstance(at, int):
            try:
                return AttackType(at)
            except ValueError:
                # out-of-range index from a newer model head -> treat as an
                # unrecognised anomaly (non-destructive alert path), not a crash
                return AttackType.UNKNOWN
        return AttackType.NO_ATTACK

    @staticmethod
    def _severity(classification, atype: AttackType) -> str:
        sev = getattr(classification, "risk_level", None)
        if sev:
            return sev
        return {AttackType.NO_ATTACK: "LOW",
                AttackType.TIMING: "MEDIUM", AttackType.CACHE: "MEDIUM",
                AttackType.SPA: "HIGH", AttackType.DPA: "HIGH", AttackType.EM: "HIGH",
                AttackType.FAULT: "CRITICAL", AttackType.COMBINED: "CRITICAL"}.get(atype, "MEDIUM")

    # ===================================================================== #
    # Legacy API (back-compat with AI-defense tests + monitoring loop)
    # ===================================================================== #
    def respond(self, event) -> list[Countermeasure]:
        measures = ATTACK_RESPONSE_MAP.get(event.attack_class, [Countermeasure.LOG_ONLY])
        applied = []
        for cm in measures:
            try:
                self._apply_legacy(event.device_id, cm)
                applied.append(cm)
            except ENFORCEMENT_FAILURES as e:
                logger.error(f"Countermeasure {cm} failed for {event.device_id}: {e}")
        self._response_log.append({
            "ts": time.time(), "device": event.device_id,
            "attack": event.attack_class, "countermeasures": [c.value for c in applied]})
        return applied

    def _apply_legacy(self, device_id: str, cm: Countermeasure):
        if cm == Countermeasure.REVOKE_SESSION and self._auth:
            self._auth.revoke_device(device_id)
        elif cm == Countermeasure.ISOLATE_DEVICE and self._seg:
            self._seg.isolate_device(device_id, "legacy countermeasure")
        elif cm == Countermeasure.ROTATE_KEYS and self._keys:
            # R1: was ``self._keys.rotate(slot)`` for slots 0-3 -- no such method
            # on KeyManager, so this always raised and was logged-and-dropped.
            self._keys.rotate_session_key(device_id)
        elif cm == Countermeasure.ALERT_OPERATOR:
            logger.critical(f"[OPERATOR ALERT] Attack on {device_id}")
        elif cm == Countermeasure.FIRMWARE_ATTESTATION:
            logger.info(f"Firmware re-attestation requested: {device_id}")

    def get_log(self, limit: int = 100) -> list[dict]:
        return self._response_log[-limit:]
