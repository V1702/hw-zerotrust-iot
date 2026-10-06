"""R2 pre-task 3: the DEFAULT broker config refuses a revoked certificate.

Runs the real ``eclipse-mosquitto:2.0`` image with the committed DEFAULT
``config/mosquitto/mosquitto.conf`` (not the R1 config, not the dev profile)
against a throwaway PKI from ``tests.pki_factory``:

* positive control: a valid device cert gets CONNACK 0;
* the revoked device cert is refused at the TLS layer (no CONNACK);
* control: the SAME cert, against an empty CRL from the same CA, is accepted --
  so the refusal is the CRL, not the cert (mosquitto logs only "certificate
  verify failed", never the word "revoked");
* with NO crl.pem staged the broker does not start -- fail closed, by design.

Skipped when Docker is not reachable.
"""
from __future__ import annotations

import shutil
import socket
import ssl
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from tests.pki_factory import build_test_pki

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CONF = REPO / "config" / "mosquitto" / "mosquitto.conf"
IMAGE = "eclipse-mosquitto:2.0"

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def _docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if not _docker_ok():
    pytest.skip("docker engine not reachable", allow_module_level=True)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _stage(tmp: Path, revoked: tuple[str, ...], with_crl: bool = True) -> tuple[dict, Path]:
    pki = build_test_pki(tmp / "pki", revoked=revoked)
    certs = tmp / "certs"
    certs.mkdir()
    shutil.copy(pki["ca"], certs / "ca.crt")
    shutil.copy(pki["gateway_cert"], certs / "server.crt")
    shutil.copy(pki["gateway_key"], certs / "server.key")
    if with_crl:
        shutil.copy(pki["crl"], certs / "crl.pem")
    for f in certs.iterdir():
        f.chmod(0o644)          # mosquitto runs as uid 1883 inside the image
    return pki, certs


def _run_broker(certs: Path, port: int) -> str:
    name = f"zt-crl-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        ["docker", "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8883",
         "-v", f"{DEFAULT_CONF}:/mosquitto/config/mosquitto.conf:ro",
         "-v", f"{certs}:/mosquitto/certs:ro", IMAGE],
        check=True, capture_output=True, text=True, timeout=120)
    return name


def _state(name: str) -> tuple[str, str]:
    st = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                        capture_output=True, text=True).stdout.strip()
    logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
    return st, logs.stdout + logs.stderr


def _wait_listening(name: str, port: int, deadline: float = 30.0) -> None:
    t0 = time.time()
    while time.time() - t0 < deadline:
        running, logs = _state(name)
        if running != "true":
            pytest.fail(f"broker exited:\n{logs}")
        # the default config logs notice+ only, so no "Opening listen socket"
        # line: readiness is a TCP accept on the published port
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            time.sleep(1.0)
            return
        except OSError:
            pass
        time.sleep(0.5)
    pytest.fail(f"broker not listening after {deadline}s:\n{_state(name)[1]}")


def _rm(name: str) -> None:
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _empty_crl(pki: dict, dest: Path) -> None:
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    ca = x509.load_pem_x509_certificate(Path(pki["ca"]).read_bytes())
    key = serialization.load_pem_private_key(
        (Path(pki["ca"]).parent / "test-ca.key").read_bytes(), password=None)
    now = datetime.datetime.now(datetime.timezone.utc)
    crl = (x509.CertificateRevocationListBuilder().issuer_name(ca.subject)
           .last_update(now - datetime.timedelta(minutes=5))
           .next_update(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256()))
    dest.write_bytes(crl.public_bytes(serialization.Encoding.PEM))
    dest.chmod(0o644)


def _connect(ca: str, cert: str, key: str, port: int, cid: str) -> dict:
    """TLS 1.3 + client cert -> MQTT CONNECT -> CONNACK. Under TLS 1.3 the server
    checks the client cert AFTER the client's handshake completes, so a revoked
    cert shows up as an alert / close on the first read, not in wrap_socket."""
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(cert, key)
    b = cid.encode()
    vh = b"\x00\x04MQTT\x04\x02\x00\x3c"            # MQTT 3.1.1, clean session
    payload = len(b).to_bytes(2, "big") + b
    pkt = bytes([0x10, len(vh) + len(payload)]) + vh + payload
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        with ctx.wrap_socket(raw, server_hostname="localhost") as tls:
            tls.settimeout(5)
            tls.sendall(pkt)
            data = tls.recv(4)
            if len(data) < 4:
                return {"accepted": False, "layer": "tls-or-mqtt", "error": "closed before CONNACK"}
            return {"accepted": data[3] == 0, "layer": "mqtt", "connack_rc": data[3]}
    except ssl.SSLError as exc:
        return {"accepted": False, "layer": "tls", "error": str(exc)}
    except OSError as exc:
        return {"accepted": False, "layer": "tls-or-mqtt", "error": f"{type(exc).__name__}: {exc}"}


def test_default_config_refuses_revoked_cert(tmp_path: Path) -> None:
    pki, certs = _stage(tmp_path, revoked=("device_002",))
    port = _free_port()
    name = _run_broker(certs, port)
    try:
        _wait_listening(name, port)
        good = _connect(pki["ca"], pki["device_001_cert"], pki["device_001_key"], port, "d1")
        bad = _connect(pki["ca"], pki["device_002_cert"], pki["device_002_key"], port, "d2")
        logs = _state(name)[1]
    finally:
        _rm(name)
    assert good == {"accepted": True, "layer": "mqtt", "connack_rc": 0}, (good, logs)
    assert bad["accepted"] is False and bad["layer"] != "mqtt", (bad, logs)
    assert "certificate verify failed" in logs.lower(), logs

    # control: same leaf, same CA, CRL without it -> accepted
    _empty_crl(pki, certs / "crl.pem")
    port = _free_port()
    name = _run_broker(certs, port)
    try:
        _wait_listening(name, port)
        ctl = _connect(pki["ca"], pki["device_002_cert"], pki["device_002_key"], port, "d2")
        logs = _state(name)[1]
    finally:
        _rm(name)
    assert ctl == {"accepted": True, "layer": "mqtt", "connack_rc": 0}, (ctl, logs)


def test_default_config_fails_closed_without_crl(tmp_path: Path) -> None:
    _, certs = _stage(tmp_path, revoked=(), with_crl=False)
    name = _run_broker(certs, _free_port())
    try:
        t0 = time.time()
        while time.time() - t0 < 30:
            running, logs = _state(name)
            if running != "true":
                break
            time.sleep(0.5)
        running, logs = _state(name)
    finally:
        _rm(name)
    assert running == "false", f"broker started WITHOUT a CRL:\n{logs}"
    assert "crl" in logs.lower(), logs
