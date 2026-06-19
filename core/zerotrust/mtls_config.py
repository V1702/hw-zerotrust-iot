"""Mutual-TLS configuration for the zero-trust gateway (Task 3.3).

Builds hardened :class:`ssl.SSLContext` objects enforcing:

  * minimum TLS 1.3
  * AEAD-only cipher suites (AES-256-GCM, ChaCha20-Poly1305)
  * mandatory client certificates (mTLS)
  * certificate pinning for critical devices
  * ALPN protocol ``ztiot/1.0``

The helpers also extract the device identity (certificate CN) from an
established TLS socket and validate the presented client certificate.
"""
from __future__ import annotations

import hashlib
import ssl

from loguru import logger

ALPN_PROTOCOL = "ztiot/1.0"
# TLS 1.3 suites (OpenSSL names). Set via SSLContext.set_ciphers for <1.3 hand-off;
# TLS 1.3 suite selection is controlled by the OpenSSL build but we record intent.
TLS13_CIPHERS = "TLS_AES_256_GCM_SHA384:TLS_CHACHA20_POLY1305_SHA256"


class MTLSConfig:
    """Factory + validator for mutual-TLS connections."""

    def __init__(self) -> None:
        # device_id -> pinned SHA-256 thumbprint (hex) of the peer certificate
        self._pins: dict[str, str] = {}

    # --------------------------- context build ----------------------------- #
    def generate_ssl_context(self, ca_cert_path: str, cert_path: str,
                             key_path: str,
                             server_side: bool = True) -> ssl.SSLContext:
        """Build a TLS 1.3, mTLS-enforcing SSL context.

        ``server_side`` selects ``CLIENT_AUTH`` (gateway) vs ``SERVER_AUTH``
        (device) purpose; both require and verify the peer certificate.
        """
        purpose = ssl.Purpose.CLIENT_AUTH if server_side else ssl.Purpose.SERVER_AUTH
        ctx = ssl.create_default_context(purpose=purpose, cafile=ca_cert_path)

        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.maximum_version = ssl.TLSVersion.TLSv1_3

        # Require and verify the peer certificate (mTLS).
        ctx.verify_mode = ssl.CERT_REQUIRED
        if server_side:
            ctx.check_hostname = False  # device CN is matched by us, not DNS

        ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
        ctx.load_verify_locations(cafile=ca_cert_path)

        # AEAD-only suites. TLS 1.3 ciphers are fixed by OpenSSL; restrict the
        # (unused) <1.3 list defensively and ignore platforms that reject it.
        try:
            ctx.set_ciphers("ECDHE+AESGCM:ECDHE+CHACHA20")
        except ssl.SSLError:  # pragma: no cover - platform dependent
            logger.debug("custom cipher string rejected by this OpenSSL build")

        try:
            ctx.set_alpn_protocols([ALPN_PROTOCOL])
        except NotImplementedError:  # pragma: no cover
            logger.debug("ALPN not supported by this build")

        logger.info(
            f"SSL context built (server_side={server_side}, TLS1.3, mTLS required)")
        return ctx

    # --------------------------- validation -------------------------------- #
    def validate_client_certificate(self, ssl_socket) -> bool:
        """Return ``True`` if the peer presented a usable certificate.

        Also enforces certificate pinning when the resolved device id has a pin.
        """
        try:
            cert = ssl_socket.getpeercert()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"getpeercert failed: {exc}")
            return False
        if not cert:
            logger.warning("mTLS: no client certificate presented")
            return False

        device_id = self.get_device_id_from_cert(ssl_socket)
        if device_id and device_id in self._pins:
            der = getattr(ssl_socket, "getpeercert", lambda binary_form=False: None)(True)
            if der is None or not self._pin_matches(device_id, der):
                logger.error(f"mTLS: certificate pin mismatch for {device_id}")
                return False
        return True

    def get_device_id_from_cert(self, ssl_socket) -> str:
        """Extract the device id (certificate CN) from a TLS socket."""
        try:
            cert = ssl_socket.getpeercert()
        except Exception:  # noqa: BLE001
            return ""
        return self._cn_from_peercert(cert)

    def create_device_tls_config(self, device_id: str) -> dict:
        """Return the per-device TLS configuration descriptor."""
        return {
            "device_id": device_id,
            "min_version": "TLSv1.3",
            "ciphers": TLS13_CIPHERS.split(":"),
            "client_cert_required": True,
            "alpn": [ALPN_PROTOCOL],
            "pinned": device_id in self._pins,
            "pin": self._pins.get(device_id),
        }

    # ----------------------------- pinning --------------------------------- #
    def pin_device(self, device_id: str, cert_der: bytes) -> str:
        """Pin a critical device's certificate by SHA-256 thumbprint."""
        thumb = hashlib.sha256(cert_der).hexdigest()
        self._pins[device_id] = thumb
        logger.info(f"Pinned certificate for critical device {device_id}")
        return thumb

    def _pin_matches(self, device_id: str, cert_der: bytes) -> bool:
        return self._pins.get(device_id) == hashlib.sha256(cert_der).hexdigest()

    # ----------------------------- helpers --------------------------------- #
    @staticmethod
    def _cn_from_peercert(cert: dict | None) -> str:
        if not cert:
            return ""
        for rdn in cert.get("subject", ()):  # subject is a tuple of RDNs
            for key, value in rdn:
                if key == "commonName":
                    return value
        return ""
