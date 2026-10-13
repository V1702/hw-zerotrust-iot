"""Real R2 stacks for tests (no mocks, no stubs).

Two ways to get one:

* :class:`Rig` -- a self-contained stack on an ephemeral lab PKI, a sim-backend
  HSM, an in-memory R2 store and a MANUAL clock (so staleness is tested without
  sleeping). Its enforcement callables drive the real ``TrustStateMachine`` and
  the real ``AuthEngine`` revocation; they stand in for ResponseEngine only where
  the unit under test is the SCHR layer (the real ResponseEngine path is
  exercised in the Docker harness and in tests/unit/test_r1_trust.py).
* :func:`gateway_stack` -- the same helpers bound to the gateway singletons in
  ``gateway.api.dependencies`` (used by the integration / security suites).

Both expose ``provision(device_id)`` (manufacture -> enrol -> register config ->
enrolment proof -> certificate), ``login(dev)`` (the full challenge/PUF-proof
flow) and ``submit(dev, ...)`` (nonce -> signed SCHR -> verifier).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from core.hsm.hsm_interface import HSMInterface
from core.zerotrust import schr
from core.zerotrust.auth_engine import AuthEngine
from core.zerotrust.ca_signer import import_ca_key_once, load_ca
from core.zerotrust.identity_manager import IdentityManager
from core.zerotrust.nonce_store import NonceStore
from core.zerotrust.puf_registry import PufRegistry
from core.zerotrust.r2_store import R2Store
from core.zerotrust.revocation_ledger import RevocationLedger
from core.zerotrust.trust_state import TrustState, TrustStateMachine
from deployment.lab_pki import build_hierarchy
from hw_sim.emulated_device import EmulatedDevice, config_digest


class ManualClock:
    """A monotonic clock the test advances by hand."""

    def __init__(self, start: float = 1000.0):
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> float:
        self.t += dt
        return self.t


@dataclass
class RigDevice:
    device: EmulatedDevice
    cert_pem: bytes
    serial: int
    config_digest: bytes
    windows: list = field(default_factory=list)

    @property
    def device_id(self) -> str:
        return self.device.device_id


def sample_windows(seed: int = 0, n: int = 4, length: int = 128) -> list:
    rng = np.random.default_rng(seed)
    return [rng.normal(2859.0, 40.0, length) for _ in range(n)]


@dataclass
class Stack:
    identity: IdentityManager
    registry: PufRegistry
    store: R2Store
    service: schr.SchrService
    trust: TrustStateMachine
    auth: AuthEngine
    cfg: schr.SchrConfig
    clock: object = None
    devices: dict = field(default_factory=dict)       # device_id -> RigDevice (provisioned once)

    # ----------------------------------------------------------- lifecycle
    def provision(self, device_id: str, *, issue_cert: bool = True,
                  board_serial: str | None = None) -> RigDevice:
        """Manufacture, enrol and certify ``device_id`` -- once. A second call
        returns the same device (a function-scoped fixture may ask repeatedly)."""
        if device_id in self.devices:
            return self.devices[device_id]
        birth = EmulatedDevice.manufacture(device_id, cfg=self.cfg)
        dev = birth.device
        self.registry.enrol(birth.bundle)
        digest = config_digest(board_serial or device_id, "00" * 32, {"gain": 0.1188})
        self.store.register_config(device_id, digest.hex())
        self.service.track(device_id)
        cert_pem, serial = b"", 0
        if issue_cert:
            nonce = self.registry.challenge(device_id, "enrol")
            proof = dev.enrolment_proof(nonce)
            cert = self.identity.issue_device_certificate(
                device_id, dev.public_key_pem(), proof, validity_days=30)
            cert_pem, serial = cert.cert_pem, cert.serial
            if not self.trust.known(device_id):
                self.trust.enroll(device_id, serial)
        rd = RigDevice(dev, cert_pem, serial, digest, sample_windows(hash(device_id) & 0xFFFF))
        self.devices[device_id] = rd
        return rd

    def login(self, rd: RigDevice):
        nonce = self.auth.issue_challenge(rd.device_id)
        return self.auth.authenticate_device(
            rd.device_id, rd.cert_pem, nonce, rd.device.puf_proof(rd.cert_pem, nonce))

    def frame(self, rd: RigDevice, **kw) -> bytes:
        nonce = kw.pop("nonce", None) or self.service.challenge(rd.device_id)
        return rd.device.schr_frame(nonce, kw.pop("config_digest", rd.config_digest),
                                    rd.windows, **kw)

    def submit(self, rd: RigDevice, authenticated: bool = False, **kw):
        return self.service.submit(self.frame(rd, **kw),
                                   rd.device_id if authenticated else None)

    def logged_in_hardware(self, rd: RigDevice):
        """A valid fresh SCHR, then the full login: the hardware-trust path."""
        res = self.submit(rd)
        assert res.accepted, res.reason
        tok = self.login(rd)
        assert tok is not None and tok.trust_level == "hardware"
        return tok


class Rig(Stack):
    """A self-contained stack. ``rig.actions`` records enforcement calls."""

    def __init__(self, tmp_path: Path, key_bits: int = 2048):
        paths = build_hierarchy(Path(tmp_path) / "pki", key_bits)
        self.paths = paths
        clock = ManualClock()
        cfg = schr.load_config()
        hsm = HSMInterface("", "rig-token", "1234", backend="sim")
        hsm.connect()
        store = R2Store()
        nonces = NonceStore(hsm.get_random, cfg.nonce_ttl_s, cfg.nonce_max_outstanding,
                            clock=clock)
        registry = PufRegistry(hsm, store, nonces)
        import_ca_key_once(hsm, paths["intermediate_key"].read_bytes(),
                           paths["intermediate"], paths["chain"])   # provisioning, once
        signer = load_ca(hsm, paths["intermediate"], paths["chain"])
        identity = IdentityManager(signer, RevocationLedger(paths["ledger"]), registry)
        trust = TrustStateMachine()
        verifier = schr.SchrVerifier(cfg, registry, store, clock=clock)
        self.actions: list[tuple] = []
        self.hsm = hsm
        self.nonces = nonces
        self.verifier = verifier
        service = schr.SchrService(cfg, verifier, trust, self._degrade, self._quarantine,
                                   clock=clock)
        auth = AuthEngine(puf_registry=registry, identity_manager=identity,
                          trust_states=trust, schr_service=service)
        super().__init__(identity, registry, store, service, trust, auth, cfg, clock)

    def _degrade(self, device_id: str, reason: str) -> None:
        self.actions.append(("degrade", device_id, reason))
        self.trust.transition(device_id, TrustState.DEGRADED, reason)

    def _quarantine(self, device_id: str, reason: str) -> None:
        self.actions.append(("quarantine", device_id, reason))
        self.auth.revoke_device(device_id)
        self.trust.transition(device_id, TrustState.QUARANTINED, reason)


_GATEWAY_STACK: Stack | None = None


def gateway_stack() -> Stack:
    """The helpers bound to the gateway singletons (integration / security).
    Memoised: provisioned devices persist for the process, like the singletons."""
    global _GATEWAY_STACK
    if _GATEWAY_STACK is None:
        from gateway.api import dependencies as d
        _GATEWAY_STACK = Stack(
            d.get_identity_manager(), d.get_puf_registry(), d.get_r2_store(),
            d.get_schr_service(), d.get_trust_states(), d.get_auth_engine(),
            d.get_schr_config())
    return _GATEWAY_STACK


def admin_token(auth: AuthEngine) -> str:
    """An admin-scope bearer, minted the way the penetration suite mints claims."""
    return auth._generate_jwt("test-admin", {"scope": "admin", "trust_level": "hardware"})


# --------------------------------------------------------------------------- #
# HTTP-level helpers (the gateway app through Starlette's TestClient)
# --------------------------------------------------------------------------- #
def http_login(client, stack: Stack, rd: RigDevice, *, report_schr: bool = True):
    """The full network flow: (optionally) report a valid SCHR, ask for a PUF
    challenge, answer it, post /auth/device. Returns the Response."""
    if report_schr:
        res = stack.submit(rd)
        assert res.accepted, res.reason
    nonce = bytes.fromhex(client.post("/api/v1/auth/challenge",
                                      json={"device_id": rd.device_id}).json()["nonce"])
    return client.post("/api/v1/auth/device", json={
        "device_id": rd.device_id, "cert_pem": rd.cert_pem.decode(),
        "puf_nonce": nonce.hex(),
        "puf_response": rd.device.puf_proof(rd.cert_pem, nonce).hex()})


def device_token(device_id: str, *, hardware: bool = True) -> str:
    """Provision a device on the gateway singletons and return a bearer for it
    (hardware trust when ``hardware``: a valid fresh SCHR is reported first)."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    stack = gateway_stack()
    rd = stack.provision(device_id)
    with TestClient(app) as c:
        r = http_login(c, stack, rd, report_schr=hardware)
        assert r.status_code == 200, r.text
        return r.json()["access_token"]


def http_enrol(client, admin_headers: dict, device_id: str, **fields) -> tuple[RigDevice, dict]:
    """Admin enrolment over HTTP: bundle -> /devices/enroll, then the enrolment
    proof -> /devices/enroll/certificate. Returns (device, last response json)."""
    birth = EmulatedDevice.manufacture(device_id)
    dev = birth.device
    digest = config_digest(device_id, "00" * 32, {"http": True})
    e = client.post("/api/v1/devices/enroll", headers=admin_headers, json={
        "device_id": device_id, "puf_fingerprint": birth.bundle.fingerprint.hex(),
        "keys": {k: v.hex() for k, v in birth.bundle.keys.items()},
        "config_digests": [digest.hex()], **fields})
    assert e.status_code == 200, e.text
    proof = dev.enrolment_proof(bytes.fromhex(e.json()["enrol_nonce"]))
    c = client.post("/api/v1/devices/enroll/certificate", headers=admin_headers, json={
        "device_id": device_id, "public_key_pem": dev.public_key_pem().decode(),
        "nonce": proof.nonce.hex(), "tag": proof.tag.hex()})
    assert c.status_code == 200, c.text
    body = c.json()
    rd = RigDevice(dev, body["cert_pem"].encode(), int(body["serial"]), digest,
                   sample_windows(hash(device_id) & 0xFFFF))
    return rd, {**e.json(), **body}


# --------------------------------------------------------------------------- #
# helpers for the in-process live-run scripts (models/robustness/*_run.py)
# --------------------------------------------------------------------------- #
def report_schr(device_id: str) -> None:
    """The device reports a fresh valid SCHR to the gateway singletons."""
    stack = gateway_stack()
    res = stack.submit(stack.provision(device_id))
    assert res.accepted, res.reason


def mint_over_http(port: int, device_id: str) -> dict:
    """A real token through the real routes: report an SCHR, ask for a PUF
    challenge over HTTP, answer it, post /auth/device. Returns the response body."""
    import httpx
    stack = gateway_stack()
    rd = stack.provision(device_id)
    report_schr(device_id)
    base = f"http://127.0.0.1:{port}/api/v1/auth"
    nonce = bytes.fromhex(httpx.post(f"{base}/challenge", json={"device_id": device_id},
                                     timeout=30).json()["nonce"])
    r = httpx.post(f"{base}/device", json={
        "device_id": device_id, "cert_pem": rd.cert_pem.decode(),
        "puf_nonce": nonce.hex(),
        "puf_response": rd.device.puf_proof(rd.cert_pem, nonce).hex()}, timeout=30)
    r.raise_for_status()
    return r.json()
