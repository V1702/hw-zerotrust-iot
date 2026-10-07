"""EMULATED device for R2 (SW-SYNTHETIC origin): the PUF, its own key token, and
the device side of the SCHR / PUF protocols.

This is a model of what the silicon will do in R3, not the silicon. What it
keeps faithful, because the verifier's checks depend on it:

* the device holds NO long-term secret. Its root secret is reconstructed from a
  noisy SRAM read plus public helper data at every boot (``hw_sim.sram_puf``);
* the derived keys live in the device's OWN token (a separate sim-backend
  ``HSMInterface``) and are used only through ``cmac``; the root secret is
  dropped after boot;
* it produces the three things the verifier checks -- an enrolment proof over its
  public key, a PUF proof over (certificate, nonce), and signed SCHR frames.

What it does NOT do (NOT-DONE, R3/R10): generate SCHRs on-chip, run an on-die
detector or controller, produce tamper or failed-unlock events, acknowledge a
state change, or bind its key to an encrypted configuration.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import numpy as np
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from core.hsm.hsm_interface import HSMInterface
from core.zerotrust import key_hierarchy as kh
from core.zerotrust import schr
from core.zerotrust.puf_registry import EnrolmentBundle, EnrolmentProof
from hw_sim.sram_puf import HelperData, SimSramPuf


def config_digest(board_serial: str, bitstream_sha256: str,
                  calibration: dict | None = None) -> bytes:
    """SHA-256 of the device's configuration: the quantities that decide which
    calibration the verifier applies. Canonical JSON, domain separated."""
    blob = json.dumps({"serial": board_serial, "bitstream_sha256": bitstream_sha256,
                       "calibration": calibration or {}}, sort_keys=True,
                      separators=(",", ":")).encode()
    return hashlib.sha256(b"ZTIOT-CFG-v1" + blob).digest()


@dataclass
class DeviceBirth:
    """What the factory produces for one device: the device itself, the bundle
    that goes over the trusted provisioning channel, and the helper data."""

    device: "EmulatedDevice"
    bundle: EnrolmentBundle


class EmulatedDevice:
    def __init__(self, device_id: str, puf: SimSramPuf, helper: HelperData,
                 cfg: schr.SchrConfig | None = None):
        self.device_id = device_id
        self.puf = puf
        self.helper = helper
        self.cfg = cfg or schr.load_config()
        self.counter = 0
        self._token = HSMInterface("", f"device-{device_id}", "1234", backend="sim")
        self._token.connect()
        self._handles: dict[str, str] = {}
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.booted = False

    # ----------------------------------------------------------- manufacture
    @classmethod
    def manufacture(cls, device_id: str, flip_p: float = 0.04,
                    cfg: schr.SchrConfig | None = None,
                    rng: np.random.Generator | None = None) -> DeviceBirth:
        puf = SimSramPuf(flip_p=flip_p, rng=rng)
        secret, helper = puf.enrol()
        dev = cls(device_id, puf, helper, cfg)
        keys = kh.derive_keys(secret, device_id)
        bundle = EnrolmentBundle(device_id, kh.fingerprint(secret, device_id), keys)
        del secret
        dev.boot()
        return DeviceBirth(dev, bundle)

    def boot(self) -> None:
        """Reconstruct the root secret from a fresh noisy read, derive the keys
        into the device token, drop the secret."""
        secret = self.puf.recover(self.helper)
        for kind, raw in kh.derive_keys(secret, self.device_id).items():
            label = f"dev-{kind}"
            h = self._token.find_key(label)
            if h is not None:
                self._token.destroy_key(h)
            self._handles[kind] = self._token.import_secret_key(raw, label)
        del secret
        self.booted = True

    # ---------------------------------------------------------------- crypto
    def _cmac(self, kind: str, message: bytes) -> bytes:
        return self._token.cmac(self._handles[kind], message)

    def public_key_pem(self) -> bytes:
        return self._key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)

    def private_key_pem(self) -> bytes:
        return self._key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption())

    def enrolment_proof(self, nonce: bytes, public_key_pem: bytes | None = None) -> EnrolmentProof:
        pub = serialization.load_pem_public_key(public_key_pem or self.public_key_pem())
        spki = pub.public_bytes(serialization.Encoding.DER,
                                serialization.PublicFormat.SubjectPublicKeyInfo)
        msg = kh.enrolment_proof_message(self.device_id, hashlib.sha256(spki).digest(), nonce)
        return EnrolmentProof(nonce, self._cmac("puf_auth", msg))

    def puf_proof(self, cert_pem: bytes, nonce: bytes) -> bytes:
        der = x509.load_pem_x509_certificate(cert_pem).public_bytes(serialization.Encoding.DER)
        return self._cmac("puf_auth", kh.puf_proof_message(
            self.device_id, hashlib.sha256(der).digest(), nonce))

    # ------------------------------------------------------------------ SCHR
    def next_counter(self) -> int:
        self.counter += 1
        return self.counter

    def schr_stats(self, windows) -> np.ndarray:
        """``(M, K)`` statistics of the last M raw windows (zero-padded at the
        front if fewer than M have been seen)."""
        rows = [schr.window_stats(w) for w in list(windows)[-self.cfg.m_vectors:]]
        while len(rows) < self.cfg.m_vectors:
            rows.insert(0, np.zeros(self.cfg.k_stats, dtype=np.float32))
        return np.stack(rows)

    def sign_body(self, body: bytes) -> bytes:
        """Append the CMAC under THIS device's SCHR key to a frame body."""
        return body + self._cmac("schr", schr.mac_message(self.cfg, body))

    def schr_frame(self, nonce: bytes, config_digest_: bytes, windows, *,
                   window_seq: int = 0, detection_state: int = 0, severity: int = 0,
                   controller_state: int = 0, tamper_status: int = 0,
                   failed_unlock_count: int = 0, counter: int | None = None,
                   **body_overrides) -> bytes:
        """A complete, correctly MAC'd frame. ``counter`` / ``body_overrides``
        let the negative tests build specific bad-but-authentic records."""
        body = schr.encode_body(
            self.cfg, device_id=self.device_id,
            counter=self.next_counter() if counter is None else counter,
            nonce=nonce, config_digest=config_digest_, window_seq=window_seq,
            stats=self.schr_stats(windows), detection_state=detection_state,
            severity=severity, controller_state=controller_state,
            tamper_status=tamper_status, failed_unlock_count=failed_unlock_count,
            **body_overrides)
        return self.sign_body(body)
