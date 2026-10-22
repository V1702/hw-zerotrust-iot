"""Verifier-side PUF enrolment and proof checking (R2).

What "the gateway verifies a PUF response against enrolment data" means here:

* ENROLMENT (once, over the trusted provisioning channel) hands the verifier the
  device's three HKDF-derived keys and its PUF fingerprint. The keys go straight
  into the HSM token as CMAC-only, non-extractable objects; the database keeps
  only the label of each and the PUBLIC commitment ``SHA-256(fingerprint ||
  device_id)``. The fingerprint is not stored.
* A PROOF is ``AES-256-CMAC(puf_auth_key, domain || id || cert_thumbprint ||
  nonce)`` over a 128-bit single-use nonce THIS verifier issued to THIS device.
  Anyone holding the nonce (an eavesdropper, the pre-R2 attacker) cannot make
  one: it needs the key, which exists only in the chip's PUF and in the token.
* Unknown device -> no key -> reject. Wrong tag -> reject. Empty tag -> reject.
  Nothing is accepted by default -- not "any non-empty bytes", not a fallback
  when the registry or the token is missing: an HSM failure PROPAGATES (``HSMError``)
  and the caller fails closed.
"""
from __future__ import annotations

import hmac
import threading
from dataclasses import dataclass

from loguru import logger

from core.hsm.hsm_interface import HSMInterface
from core.zerotrust import key_hierarchy as kh
from core.zerotrust.nonce_store import NonceStore, scoped
from core.zerotrust.r2_store import R2Store


class NotEnrolled(LookupError):
    """No active PUF enrolment for this device."""


class EnrolmentRefused(PermissionError):
    """Enrolment (or a certificate request) failed its proof."""


@dataclass(frozen=True)
class EnrolmentBundle:
    """What the provisioning channel carries. Never stored as-is."""

    device_id: str
    fingerprint: bytes
    keys: dict          # {"puf_auth": 32B, "schr": 32B, "session": 32B}


@dataclass(frozen=True)
class EnrolmentProof:
    """The device's answer to an ``enrol`` challenge for ONE public key: a CMAC
    over (domain, id, SHA-256(SPKI), nonce). Issuance verifies it."""

    nonce: bytes
    tag: bytes


#: A-R3-1: the verifier-side keys of an R3 silicon device (SCHR v2).
HARDWARE_KEY_KINDS = ("schr_v2", "r3_ctl")
#: A-R3-2: an R3 silicon device on SCHR v3 -- a MAC key and a separate CTR decryption key.
HARDWARE_KEY_KINDS_V3 = ("schr_v3_mac", "schr_v3_enc", "r3_ctl")
#: the key kinds imported CTR-only (keystream, never CMAC)
CTR_KINDS = frozenset({"schr_v3_enc"})


def key_label(kind: str, device_id: str) -> str:
    return f"ztiot-{kind.replace('_', '-')}:{device_id}"


class PufRegistry:
    def __init__(self, hsm: HSMInterface, store: R2Store, nonces: NonceStore):
        self._hsm = hsm
        self._store = store
        self.nonces = nonces
        self._hsm_lock = threading.Lock()
        self._cache: dict[str, dict] = {}
        self._cache_lock = threading.Lock()

    # ------------------------------------------------------------ enrolment
    def enrol(self, bundle: EnrolmentBundle) -> bytes:
        """Import the device's keys into the token and record its commitment.
        Refuses to overwrite: re-enrolment is destroy() then enrol()."""
        if set(bundle.keys) != set(kh.KEY_LABELS):
            raise EnrolmentRefused("bundle must carry exactly puf_auth, schr, session")
        if self._store.get_enrolment(bundle.device_id) is not None:
            raise EnrolmentRefused(f"{bundle.device_id} is already enrolled")
        if len(bundle.fingerprint) != 32:
            raise EnrolmentRefused("fingerprint must be 32 bytes")
        labels = {}
        with self._hsm_lock:
            for kind, raw in bundle.keys.items():
                label = key_label(kind, bundle.device_id)
                if self._hsm.find_key(label) is not None:
                    raise EnrolmentRefused(f"token already holds {label}")
                self._hsm.import_secret_key(raw, label)
                labels[kind] = label
        commit = kh.commitment(bundle.fingerprint, bundle.device_id)
        self._store.put_enrolment(bundle.device_id, commit.hex(), labels)
        self._store.audit(bundle.device_id, "enrol", "ok", "enrolled")
        logger.info(f"PUF enrolled: {bundle.device_id} commitment={commit.hex()[:16]}")
        return commit

    def enrol_hardware(self, device_id: str, fingerprint: bytes, keys: dict) -> bytes:
        """A-R3-1 / A-R3-2: enrol an R3 SILICON device. Its keys are HKDF-derived from the
        on-chip PUF response (+ the second secret). The KEY SET picks the one SCHR version
        it is pinned to: ``schr_v3_mac`` + ``schr_v3_enc`` + ``r3_ctl`` -> v3 (the current
        silicon; the enc key is imported CTR-only, the MAC key CMAC-only); the A-R3-1 set
        ``schr_v2`` + ``r3_ctl`` -> v2. Any other version from it is ``version_not_allowed``."""
        if set(keys) == set(HARDWARE_KEY_KINDS_V3):
            pin = 3
        elif set(keys) == set(HARDWARE_KEY_KINDS):
            pin = 2
        else:
            raise EnrolmentRefused(f"hardware bundle must carry exactly {HARDWARE_KEY_KINDS_V3} "
                                   f"(or the v2 set {HARDWARE_KEY_KINDS})")
        if pin == 3 and len({bytes(v) for v in keys.values()}) != len(keys):
            raise EnrolmentRefused("hardware keys must be distinct (never one key for two uses)")
        if self._store.get_enrolment(device_id) is not None:
            raise EnrolmentRefused(f"{device_id} is already enrolled")
        if len(fingerprint) != 32:
            raise EnrolmentRefused("fingerprint must be 32 bytes")
        labels = {}
        with self._hsm_lock:
            for kind, raw in keys.items():
                label = key_label(kind, device_id)
                if self._hsm.find_key(label) is not None:
                    raise EnrolmentRefused(f"token already holds {label}")
                self._hsm.import_secret_key(raw, label, "ctr" if kind in CTR_KINDS else "cmac")
                labels[kind] = label
        commit = kh.commitment(fingerprint, device_id)
        self._store.put_enrolment(device_id, commit.hex(), labels, schr_versions=(pin,))
        self._store.audit(device_id, "enrol", "ok", f"enrolled hardware (schr v{pin})")
        logger.info(f"R3 hardware enrolled: {device_id} commitment={commit.hex()[:16]}")
        return commit

    def schr_versions(self, device_id: str) -> tuple:
        """The SCHR wire versions this device may submit (A-R3-1 pinning)."""
        row = self._enrolment(device_id)
        if row is None:
            raise NotEnrolled(device_id)
        return tuple(row.get("schr_versions") or (1,))

    def destroy(self, device_id: str) -> int:
        """Zeroise the device's verifier-side keys and drop its enrolment.
        Returns the number of token objects destroyed."""
        n = 0
        # exactly the kinds this device was enrolled with (A-R3-1: an R2 device has
        # puf_auth/schr/session, an R3 device schr_v2/r3_ctl). A blind lookup of absent
        # labels cost ~70 ms p99 on the native token, on the REVOKED path (R1 gate).
        # the cached active enrolment first: no database round-trip on the REVOKED path
        row = self._enrolment(device_id) or self._store.get_enrolment(device_id)
        kinds = tuple(row["key_labels"]) if row else tuple(kh.KEY_LABELS)
        with self._hsm_lock:
            for kind in kinds:
                handle = self._hsm.find_key(key_label(kind, device_id))
                if handle is not None:
                    self._hsm.destroy_key(handle)
                    n += 1
        self._store.delete_enrolment(device_id)
        with self._cache_lock:
            self._cache.pop(device_id, None)
        self._store.audit(device_id, "enrol", "ok", "destroyed")
        return n

    def revoke(self, device_id: str) -> bool:
        """Soft revocation: the enrolment's status becomes ``revoked`` and the
        verifier stops accepting the device -- its proofs, its SCHRs, its
        certificate's PUF binding -- while the token keeps the keys (an operator
        may inspect or reinstate). ``destroy`` is the zeroising counterpart."""
        ok = self._store.set_enrolment_status(device_id, "revoked")
        with self._cache_lock:
            self._cache.pop(device_id, None)
        self._store.audit(device_id, "enrol", "ok" if ok else "rejected", "revoked")
        return ok

    def _enrolment(self, device_id: str) -> dict | None:
        with self._cache_lock:
            hit = self._cache.get(device_id)
        if hit is not None:
            return hit
        row = self._store.get_enrolment(device_id)
        if row is not None and row["status"] == "active":
            with self._cache_lock:
                self._cache[device_id] = row
            return row
        return None

    def is_enrolled(self, device_id: str) -> bool:
        return self._enrolment(device_id) is not None

    def commitment(self, device_id: str) -> bytes:
        row = self._enrolment(device_id)
        if row is None:
            raise NotEnrolled(device_id)
        return bytes.fromhex(row["commitment"])

    # --------------------------------------------------------------- proofs
    def challenge(self, device_id: str, purpose: str) -> bytes:
        """Issue a nonce to an ENROLLED device. Unknown device -> NotEnrolled
        (the route turns that into the same generic answer as any other failure)."""
        if self._enrolment(device_id) is None:
            raise NotEnrolled(device_id)
        return self.nonces.issue(device_id, purpose)

    def mac(self, device_id: str, kind: str, message: bytes) -> bytes:
        """CMAC with the device's enrolled ``kind`` key. Raises NotEnrolled /
        HSMError; never returns a tag from a missing key."""
        row = self._enrolment(device_id)
        if row is None:
            raise NotEnrolled(device_id)
        label = row["key_labels"].get(kind)
        if label is None:                   # e.g. a v1 'schr' key asked of a v2-only device
            raise NotEnrolled(f"{device_id}: enrolment carries no {kind} key")
        with self._hsm_lock:
            handle = self._hsm.find_key(label)
            if handle is None:
                raise NotEnrolled(f"{device_id}: token holds no {kind} key")
            return self._hsm.cmac(handle, message)

    def keystream(self, device_id: str, kind: str, counter_blocks: bytes) -> bytes:
        """CTR keystream with the device's enrolled ``kind`` key (CTR kinds only; the token
        refuses a CMAC key). Raises NotEnrolled / HSMError."""
        if kind not in CTR_KINDS:
            raise NotEnrolled(f"{device_id}: {kind} is not a keystream key")
        row = self._enrolment(device_id)
        label = None if row is None else row["key_labels"].get(kind)
        if label is None:
            raise NotEnrolled(f"{device_id}: no enrolled {kind} key")
        with self._hsm_lock:
            handle = self._hsm.find_key(label)
            if handle is None:
                raise NotEnrolled(f"{device_id}: token holds no {kind} key")
            return self._hsm.ctr_keystream(handle, counter_blocks)

    def _verify(self, device_id: str, purpose: str, message: bytes, nonce: bytes,
                tag: bytes) -> bool:
        if not tag or len(tag) != kh.TAG_LEN or len(nonce) != kh.NONCE_LEN:
            return False
        if self.nonces.check(device_id, purpose, nonce) != "ok":
            return False
        try:
            expected = self.mac(device_id, "puf_auth", message)
        except NotEnrolled:
            return False
        if not hmac.compare_digest(expected, tag):
            return False
        # consumed only AFTER the MAC verified: a forged tag cannot burn the
        # device's own challenge; success is single-use
        return self.nonces.consume(device_id, purpose, nonce)

    def verify_puf_proof(self, device_id: str, cert_thumbprint: bytes, nonce: bytes,
                         tag: bytes, scope: str = "") -> bool:
        try:
            msg = kh.puf_proof_message(device_id, cert_thumbprint, nonce)
        except ValueError:
            return False
        return self._verify(device_id, scoped("auth", scope), msg, nonce, tag)

    def verify_enrolment_proof(self, device_id: str, spki_sha256: bytes, nonce: bytes,
                               tag: bytes) -> bool:
        try:
            msg = kh.enrolment_proof_message(device_id, spki_sha256, nonce)
        except ValueError:
            return False
        return self._verify(device_id, "enrol", msg, nonce, tag)
