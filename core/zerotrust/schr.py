"""Side-Channel Health Record (SCHR): codec, verifier and staleness monitor (R2).

Spec: ``docs/schr.md`` (FROZEN). Numbers: ``config/r2_schema.yaml``.

Three things live here and are kept apart on purpose:

* the CODEC (:func:`encode_body`, :func:`parse`) -- a pure function of bytes and
  the frozen schema. Parsing is bounded and happens BEFORE any key is touched.
* the VERIFIER (:class:`SchrVerifier`) -- the seven-step check, in the frozen
  order. Nothing it owns changes before step 3 (MAC) passes, and the nonce and
  the durable counter change only when the record is accepted, so a rejected
  record leaves the verifier exactly as it found it. It never raises on a bad
  record: it returns a :class:`SchrResult` whose ``reason`` goes to the AUDIT
  LOG ONLY. It fails closed if the HSM or the database is unavailable.
* the SERVICE (:class:`SchrService`) -- turns verifier outcomes and the passage
  of time into trust-state changes (DEGRADED after ``T_fresh``, QUARANTINED
  after ``T_stale``, QUARANTINED at once on an invalid record that arrived on an
  authenticated channel) through injected enforcement callables.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import math
import re
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from loguru import logger

from core.hsm.hsm_interface import HSMError
from core.zerotrust import key_hierarchy as kh
from core.zerotrust import schr_v2, schr_v3
from core.zerotrust.nonce_store import scoped
from core.zerotrust.puf_registry import NotEnrolled, PufRegistry
from core.zerotrust.r2_store import R2Store, StoreUnavailable
from core.zerotrust.trust_state import TrustState

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "config" / "r2_schema.yaml"

_NONCE_REASON = {"used": "nonce_reused", "expired": "nonce_expired"}

#: Reasons on which an authenticated channel gets QUARANTINED at once (docs/schr.md
#: section 6: bad MAC, rollback, replay, unknown digest, recompute mismatch).
QUARANTINE_REASONS = frozenset({"bad_mac", "counter_replay", "counter_rollback",
                                "config_unregistered", "feature_digest_mismatch",
                                # A-R3-1: a version the device is not pinned to
                                "version_not_allowed"})


# --------------------------------------------------------------------------- #
# frozen schema
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SchrConfig:
    version: int
    domain: bytes
    domain_fdig: bytes
    max_frame: int
    min_frame: int
    id_min: int
    id_max: int
    id_re: re.Pattern
    counter_max: int
    m_vectors: int
    k_stats: int
    detection_states: frozenset
    severities: frozenset
    controller_states: frozenset
    tamper_states: frozenset
    t_fresh_s: float
    t_stale_s: float
    nonce_ttl_s: float
    nonce_max_outstanding: int
    enrolment_grace_s: float
    sweep_interval_s: float
    verify_p99_ms: float
    stale_slack_s: float
    source_path: str = ""

    @property
    def stats_bytes(self) -> int:
        return self.m_vectors * self.k_stats * 4


def load_config(path: str | Path | None = None) -> SchrConfig:
    """Parse the frozen YAML. A missing key raises: no default is invented."""
    p = Path(path) if path else SCHEMA_PATH
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    w, ss, en, t, tg = d["wire"], d["sensor_stats"], d["enums"], d["timing"], d["targets"]
    return SchrConfig(
        version=int(w["version"]), domain=w["domain"].encode("ascii"),
        domain_fdig=ss["domain_fdig"].encode("ascii"),
        max_frame=int(w["max_frame_bytes"]), min_frame=int(w["min_frame_bytes"]),
        id_min=int(w["device_id"]["min_len"]), id_max=int(w["device_id"]["max_len"]),
        id_re=re.compile(r"[A-Za-z0-9._-]+"), counter_max=int(w["counter_max"]),
        m_vectors=int(ss["m_vectors"]), k_stats=int(ss["k_stats"]),
        detection_states=frozenset(en["detection_state"].values()),
        severities=frozenset(en["severity"].values()),
        controller_states=frozenset(en["controller_state"].values()),
        tamper_states=frozenset(en["tamper_status"].values()),
        t_fresh_s=float(t["t_fresh_s"]), t_stale_s=float(t["t_stale_s"]),
        nonce_ttl_s=float(t["nonce_ttl_s"]),
        nonce_max_outstanding=int(t["nonce_max_outstanding_per_device"]),
        enrolment_grace_s=float(t["enrolment_grace_s"]),
        sweep_interval_s=float(t["sweep_interval_s"]),
        verify_p99_ms=float(tg["schr_verify_p99_ms"]),
        stale_slack_s=float(tg["stale_to_quarantined_slack_s"]),
        source_path=str(p))


# --------------------------------------------------------------------------- #
# codec
# --------------------------------------------------------------------------- #
class SchrParseError(ValueError):
    """The frame is malformed. ``reason`` is the audit-log code."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SchrRecord:
    device_id: str
    counter: int
    nonce: bytes
    config_digest: bytes
    window_seq: int
    stats_raw: bytes
    feature_digest: bytes
    detection_state: int
    severity: int
    controller_state: int
    tamper_status: int
    failed_unlock_count: int
    mac: bytes
    signed_body: bytes                 # frame[:-16], what the MAC covers (with the domain)
    version: int = 1                   # A-R3-1: 2 = on-chip record (stats_raw = int32 bins)
    ciphertext: bytes = b""            # A-R3-2: v3 encrypted block; the 4 fields above it are
                                       # filled by the verifier only after the MAC verifies


def window_stats(window) -> np.ndarray:
    """The K=8 per-window statistics of one RAW capture window (float32)."""
    x = np.asarray(window, dtype=np.float64)
    m = float(x.mean())
    d = np.diff(x)
    return np.array([m, x.std(), x.min(), x.max(), np.median(x),
                     np.mean(np.abs(x - m)), np.mean(x * x),
                     np.mean(np.abs(d)) if d.size else 0.0], dtype=np.float32)


def stats_bytes(stats: np.ndarray) -> bytes:
    return np.ascontiguousarray(stats, dtype=">f4").tobytes()


def feature_digest(cfg: SchrConfig, stats_raw: bytes) -> bytes:
    return hashlib.sha256(cfg.domain_fdig + stats_raw).digest()


def mac_message(cfg: SchrConfig, signed_body: bytes) -> bytes:
    return cfg.domain + signed_body


def encode_body(cfg: SchrConfig, *, device_id: str, counter: int, nonce: bytes,
                config_digest: bytes, window_seq: int, stats: np.ndarray,
                detection_state: int = 0, severity: int = 0,
                controller_state: int = 0, tamper_status: int = 0,
                failed_unlock_count: int = 0, version: int | None = None,
                feature_digest_override: bytes | None = None,
                n_vec: int | None = None, n_stat: int | None = None,
                length_override: int | None = None) -> bytes:
    """The frame WITHOUT its MAC. The ``*_override`` / ``version`` arguments exist
    so tests can build exactly the malformed frames the negatives need."""
    raw_id = device_id.encode("ascii")
    sraw = stats_bytes(stats)
    fd = feature_digest_override if feature_digest_override is not None \
        else feature_digest(cfg, sraw)
    total = 2 + 1 + 1 + len(raw_id) + 8 + 16 + 32 + 8 + 1 + 1 + len(sraw) + 32 \
        + 1 + 1 + 1 + 1 + 2 + kh.TAG_LEN
    body = struct.pack(">HBB", total if length_override is None else length_override,
                       cfg.version if version is None else version, len(raw_id))
    body += raw_id
    body += struct.pack(">Q", counter) + nonce + config_digest
    body += struct.pack(">QBB", window_seq,
                        cfg.m_vectors if n_vec is None else n_vec,
                        cfg.k_stats if n_stat is None else n_stat)
    body += sraw + fd
    body += struct.pack(">BBBBH", detection_state, severity, controller_state,
                        tamper_status, failed_unlock_count)
    return body


def parse(cfg: SchrConfig, frame: bytes) -> SchrRecord:
    """Step 1: parse with bounds. Raises :class:`SchrParseError`; touches no key."""
    if not isinstance(frame, (bytes, bytearray)):
        raise SchrParseError("not_bytes")
    n = len(frame)
    if n > cfg.max_frame:
        raise SchrParseError("oversized")
    if n < cfg.min_frame:
        raise SchrParseError("truncated")
    length, version, id_len = struct.unpack_from(">HBB", frame, 0)
    if length != n:
        raise SchrParseError("length_mismatch")
    if version != cfg.version:
        raise SchrParseError("unknown_version")
    if not cfg.id_min <= id_len <= cfg.id_max:
        raise SchrParseError("bad_id_length")
    off = 4
    fixed_after_id = 8 + 16 + 32 + 8 + 1 + 1
    expect = 4 + id_len + fixed_after_id + cfg.stats_bytes + 32 + 6 + kh.TAG_LEN
    if n != expect:
        raise SchrParseError("length_mismatch")
    try:
        device_id = bytes(frame[off:off + id_len]).decode("ascii")
    except UnicodeDecodeError as exc:
        raise SchrParseError("bad_id_charset") from exc
    if not cfg.id_re.fullmatch(device_id):
        raise SchrParseError("bad_id_charset")
    off += id_len
    (counter,) = struct.unpack_from(">Q", frame, off); off += 8
    if counter > cfg.counter_max:
        raise SchrParseError("counter_out_of_range")
    nonce = bytes(frame[off:off + 16]); off += 16
    config_digest = bytes(frame[off:off + 32]); off += 32
    window_seq, n_vec, n_stat = struct.unpack_from(">QBB", frame, off); off += 10
    if window_seq > cfg.counter_max:
        raise SchrParseError("window_seq_out_of_range")
    if n_vec != cfg.m_vectors or n_stat != cfg.k_stats:
        raise SchrParseError("bad_stats_shape")
    stats_raw = bytes(frame[off:off + cfg.stats_bytes]); off += cfg.stats_bytes
    for (v,) in struct.iter_unpack(">f", stats_raw):
        if not math.isfinite(v):
            raise SchrParseError("non_finite_stat")
    fdig = bytes(frame[off:off + 32]); off += 32
    det, sev, ctl, tmp, unlock = struct.unpack_from(">BBBBH", frame, off); off += 6
    if (det not in cfg.detection_states or sev not in cfg.severities
            or ctl not in cfg.controller_states or tmp not in cfg.tamper_states):
        raise SchrParseError("bad_enum")
    mac = bytes(frame[off:off + kh.TAG_LEN])
    return SchrRecord(device_id, counter, nonce, config_digest, window_seq, stats_raw,
                      fdig, det, sev, ctl, tmp, unlock, mac, bytes(frame[:n - kh.TAG_LEN]))


# --------------------------------------------------------------------------- #
# verifier
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AcceptedSchr:
    device_id: str
    counter: int
    window_seq: int
    config_digest: str            # hex
    detection_state: int
    severity: int
    controller_state: int
    tamper_status: int
    failed_unlock_count: int
    accepted_mono: float
    accepted_wall: float


@dataclass(frozen=True)
class SchrResult:
    accepted: bool
    reason: str                   # audit-log code; NEVER sent to a device
    device_id: str | None = None
    record: SchrRecord | None = None
    accepted_record: AcceptedSchr | None = None
    elapsed_ns: int = 0


class SchrVerifier:
    """The seven-step verifier. One instance per gateway process."""

    def __init__(self, cfg: SchrConfig, registry: PufRegistry, store: R2Store,
                 clock=time.monotonic, wall=time.time, cfg_v2=None, cfg_v3=None):
        self.cfg = cfg
        self.cfg_v2 = cfg_v2 if cfg_v2 is not None else schr_v2.load_config_v2()
        self.cfg_v3 = cfg_v3 if cfg_v3 is not None else schr_v3.load_config_v3()
        self._reg = registry
        self._store = store
        self._clock = clock
        self._wall = wall
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._latest: dict[str, AcceptedSchr] = {}

    def latest(self, device_id: str) -> AcceptedSchr | None:
        return self._latest.get(device_id)

    def _lock_for(self, device_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(device_id, threading.Lock())

    def issue_nonce(self, device_id: str, source: str = "") -> bytes:
        """A challenge for the next record. Raises NotEnrolled for an unknown device.
        ``source`` empty = the pool of a channel authenticated as the device;
        non-empty = the pool private to that unauthenticated source."""
        return self._reg.challenge(device_id, scoped("schr", source))

    # ----------------------------------------------------------------------
    def verify(self, frame: bytes, source: str = "") -> SchrResult:
        t0 = time.perf_counter_ns()
        res = self._verify(frame, source)
        res = SchrResult(res.accepted, res.reason, res.device_id, res.record,
                         res.accepted_record, time.perf_counter_ns() - t0)
        try:
            self._store.audit(res.device_id, "schr",
                              "accepted" if res.accepted else "rejected", res.reason,
                              res.record.counter if res.record else None)
        except StoreUnavailable:
            logger.error("SCHR audit write failed: database unavailable")
        return res

    def _verify(self, frame: bytes, source: str = "") -> SchrResult:
        cfg = self.cfg
        purpose = scoped("schr", source)      # the nonce pool this CHANNEL may draw from
        # 1. parse with bounds -- no key, no state. A-R3-1: the first byte selects
        #    the codec (0x02 = v2; a v1 frame starts with its u16 length <= 284).
        try:
            if not isinstance(frame, (bytes, bytearray)):
                raise SchrParseError("not_bytes")
            if frame[:1] == bytes([self.cfg_v3.version]):
                rec = schr_v3.parse_v3(cfg, self.cfg_v3, frame)
            elif frame[:1] == bytes([self.cfg_v2.version]):
                rec = schr_v2.parse_v2(cfg, self.cfg_v2, frame)
            else:
                rec = parse(cfg, frame)
        except SchrParseError as exc:
            return SchrResult(False, exc.reason)
        dev = rec.device_id
        # 2. look up the device and its key -- and the SCHR version it is pinned to
        try:
            if not self._reg.is_enrolled(dev):
                return SchrResult(False, "unknown_device", dev, rec)
            if rec.version not in self._reg.schr_versions(dev):
                return SchrResult(False, "version_not_allowed", dev, rec)
        except NotEnrolled:                               # revoked/destroyed between the calls
            return SchrResult(False, "unknown_device", dev, rec)
        except StoreUnavailable:
            return SchrResult(False, "db_unavailable", dev, rec)
        # 3. verify the MAC, constant time -- the first thing that may be trusted
        try:
            if rec.version == schr_v3.VERSION:     # whole frame: header, ciphertext, trailer
                expected = self._reg.mac(dev, "schr_v3_mac", rec.signed_body)
            elif rec.version == schr_v2.VERSION:
                expected = self._reg.mac(dev, "schr_v2", rec.signed_body)
            else:
                expected = self._reg.mac(dev, "schr", mac_message(cfg, rec.signed_body))
        except NotEnrolled:
            return SchrResult(False, "unknown_device", dev, rec)
        except HSMError as exc:                           # token down: fail closed
            logger.error(f"SCHR verify: HSM unavailable ({type(exc).__name__}: {exc})")
            return SchrResult(False, "hsm_unavailable", dev, rec)
        if not hmac.compare_digest(expected, rec.mac):
            return SchrResult(False, "bad_mac", dev, rec)
        # ---- from here the record is AUTHENTIC; the rest decides if it is VALID
        # 4. nonce: issued to THIS device (purpose schr), unused, unexpired
        status = self._reg.nonces.check(dev, purpose, rec.nonce)
        if status != "ok":
            return SchrResult(False, _NONCE_REASON.get(status, "nonce_unknown"), dev, rec)
        # 5. the configuration digest must be registered for this serial
        try:
            if not self._store.config_registered(dev, rec.config_digest.hex()):
                return SchrResult(False, "config_unregistered", dev, rec)
        except StoreUnavailable:
            return SchrResult(False, "db_unavailable", dev, rec)
        # 5b. A-R3-2: DECRYPT -- only now, after the MAC, the nonce and the digest checks
        if rec.version == schr_v3.VERSION:
            try:
                ks = self._reg.keystream(dev, "schr_v3_enc",
                                         schr_v3.counter_blocks(rec.nonce, rec.counter))
            except NotEnrolled:
                return SchrResult(False, "unknown_device", dev, rec)
            except HSMError as exc:
                logger.error(f"SCHR v3 decrypt: HSM unavailable ({type(exc).__name__}: {exc})")
                return SchrResult(False, "hsm_unavailable", dev, rec)
            fraw, fd, det, sev = schr_v3.split_plaintext(self.cfg_v3, schr_v3.xor(rec.ciphertext, ks))
            if det not in cfg.detection_states or sev not in cfg.severities:
                return SchrResult(False, "bad_enum", dev, rec)
            rec = dataclasses.replace(rec, stats_raw=fraw, feature_digest=fd,
                                      detection_state=det, severity=sev)
        # 6. recompute the feature digest from the carried statistics
        recomputed = (schr_v2.feature_digest_v2(self.cfg_v2, rec.stats_raw)
                      if rec.version in (schr_v2.VERSION, schr_v3.VERSION)
                      else feature_digest(cfg, rec.stats_raw))
        if not hmac.compare_digest(recomputed, rec.feature_digest):
            return SchrResult(False, "feature_digest_mismatch", dev, rec)
        # 7. the counter must be strictly greater than the last accepted: ONE
        #    conditional UPDATE in the database. The per-device lock only keeps
        #    the nonce consumption and the CAS together; the database is what
        #    guarantees exactly one of two concurrent submissions wins.
        with self._lock_for(dev):
            status = self._reg.nonces.check(dev, purpose, rec.nonce)
            if status != "ok":                     # lost a race, or expired while we waited
                return SchrResult(False, _NONCE_REASON.get(status, "nonce_unknown"), dev, rec)
            try:
                won = self._store.cas_counter(dev, rec.counter, rec.window_seq,
                                              rec.config_digest.hex())
                if not won:
                    last = self._store.last_counter(dev)
                    reason = "counter_replay" if last == rec.counter else "counter_rollback"
                    return SchrResult(False, reason, dev, rec)
            except StoreUnavailable:
                return SchrResult(False, "db_unavailable", dev, rec)
            if not self._reg.nonces.consume(dev, purpose, rec.nonce):
                raise RuntimeError("nonce vanished between check and consume under the "
                                   "device lock")
            acc = AcceptedSchr(dev, rec.counter, rec.window_seq, rec.config_digest.hex(),
                               rec.detection_state, rec.severity, rec.controller_state,
                               rec.tamper_status, rec.failed_unlock_count,
                               self._clock(), self._wall())
            self._latest[dev] = acc
        return SchrResult(True, "accepted", dev, rec, acc)


# --------------------------------------------------------------------------- #
# service: verifier outcomes + time -> trust-state changes
# --------------------------------------------------------------------------- #
class SchrService:
    """``degrade`` and ``quarantine`` are ``callable(device_id, reason)``; the
    gateway injects the ResponseEngine's enforcement methods. They are called
    only for a device the trust machine knows, and only when its state allows
    the move (so a sweep never re-enforces)."""

    def __init__(self, cfg: SchrConfig, verifier: SchrVerifier, trust_states,
                 degrade, quarantine, clock=time.monotonic, wall=time.time):
        self.cfg = cfg
        self.verifier = verifier
        self._trust = trust_states
        self._degrade = degrade
        self._quarantine = quarantine
        self._clock = clock
        self._wall = wall
        self._ref: dict[str, float] = {}          # device -> first deadline base
        self._lock = threading.RLock()
        self.events: list[dict] = []

    # --------------------------------------------------------------- tracking
    def track(self, device_id: str) -> None:
        """Start the clock for a newly enrolled device: its first SCHR is due
        ``enrolment_grace_s`` after now."""
        with self._lock:
            self._ref[device_id] = self._clock() + self.cfg.enrolment_grace_s

    def untrack(self, device_id: str) -> None:
        with self._lock:
            self._ref.pop(device_id, None)

    def reference(self, device_id: str) -> float | None:
        return self._ref.get(device_id)

    # ----------------------------------------------------------------- submit
    def challenge(self, device_id: str, source: str = "") -> bytes:
        return self.verifier.issue_nonce(device_id, source)

    def submit(self, frame: bytes, authenticated_device: str | None = None,
               source: str = "") -> SchrResult:
        """Verify ``frame`` and act on the outcome. ``authenticated_device`` is the
        device identity the CHANNEL proved (a valid bearer JWT's ``sub``), or None."""
        res = self.verifier.verify(frame, source)
        if res.accepted:
            self._on_accept(res)
        elif (authenticated_device is not None and res.device_id == authenticated_device
              and res.reason in QUARANTINE_REASONS):
            self._enforce_quarantine(res.device_id, f"invalid SCHR ({res.reason})")
        return res

    def _on_accept(self, res: SchrResult) -> None:
        dev, acc = res.device_id, res.accepted_record
        with self._lock:
            self._ref[dev] = acc.accepted_mono
        if acc.tamper_status != 0:
            self._enforce_quarantine(dev, "SCHR tamper_status set")
            return
        if self._trust.known(dev) and self._trust.state(dev) is TrustState.DEGRADED:
            if self._trust.maybe_restore_degraded(dev, at=acc.accepted_wall):
                self._event(dev, "restored", "hold elapsed with valid SCHRs")

    def _enforce_quarantine(self, device_id: str, reason: str) -> None:
        if not self._trust.known(device_id):
            return
        if self._trust.state(device_id) in (TrustState.TRUSTED, TrustState.DEGRADED):
            self._quarantine(device_id, reason)
            self._event(device_id, "quarantined", reason)

    # ------------------------------------------------------------------ sweep
    def sweep(self, now: float | None = None) -> list[tuple[str, str]]:
        """One staleness pass. Returns ``[(device_id, "degraded"|"quarantined")]``."""
        now = self._clock() if now is None else now
        done = []
        with self._lock:
            refs = dict(self._ref)
        for dev, ref in refs.items():
            if not self._trust.known(dev):
                continue
            st = self._trust.state(dev)
            age = now - ref
            if age > self.cfg.t_stale_s and st in (TrustState.TRUSTED, TrustState.DEGRADED):
                self._quarantine(dev, f"no valid SCHR for {age:.1f}s (> T_stale "
                                      f"{self.cfg.t_stale_s:g}s)")
                self._event(dev, "quarantined", "stale", mono=now)
                done.append((dev, "quarantined"))
            elif age > self.cfg.t_fresh_s and st is TrustState.TRUSTED:
                self._degrade(dev, f"no valid SCHR for {age:.1f}s (> T_fresh "
                                   f"{self.cfg.t_fresh_s:g}s)")
                self._event(dev, "degraded", "missed T_fresh", mono=now)
                done.append((dev, "degraded"))
        return done

    # ---------------------------------------------------------------- queries
    def fresh(self, device_id: str, now: float | None = None) -> AcceptedSchr | None:
        """The device's latest accepted SCHR iff it is within ``T_fresh``."""
        acc = self.verifier.latest(device_id)
        if acc is None:
            return None
        now = self._clock() if now is None else now
        return acc if now - acc.accepted_mono <= self.cfg.t_fresh_s else None

    def fresh_record_valid(self, device_id: str) -> bool:
        """For operator restore: a valid SCHR accepted AFTER the device's current
        state began, and still fresh."""
        acc = self.fresh(device_id)
        if acc is None or not self._trust.known(device_id):
            return False
        return acc.accepted_wall > self._trust.get(device_id).since

    def newer_than(self, device_id: str, token_counter: int) -> bool:
        """Token refresh gate: a fresh valid SCHR newer than the token's."""
        acc = self.fresh(device_id)
        return acc is not None and acc.counter > token_counter

    def _event(self, device_id: str, kind: str, reason: str, mono: float | None = None) -> None:
        self.events.append({"t": self._clock() if mono is None else mono,
                            "device_id": device_id, "event": kind, "reason": reason})
        del self.events[:-1000]
