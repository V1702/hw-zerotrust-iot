"""R1 close-out: readiness reports the CRL's freshness.

CRL checking fails CLOSED, so a CRL past nextUpdate refuses every mTLS
handshake. Readiness must say so: DEGRADED inside 24 h of nextUpdate, FAILED
(ready: false) once expired. Each case signs a real CRL.
"""
from __future__ import annotations

import datetime

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from gateway import startup
from tests.pki_factory import build_test_pki

NOW = datetime.datetime.now(datetime.timezone.utc)


def _crl(path, next_update):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "crl-test-ca")])
    crl = (x509.CertificateRevocationListBuilder().issuer_name(name)
           .last_update(NOW - datetime.timedelta(days=30))
           .next_update(next_update).sign(key, hashes.SHA256()))
    path.write_bytes(crl.public_bytes(serialization.Encoding.PEM))
    return str(path)


@pytest.mark.parametrize("delta,state", [
    (datetime.timedelta(days=20), "OK"),
    (datetime.timedelta(hours=25), "OK"),
    (datetime.timedelta(hours=23), "DEGRADED"),
    (datetime.timedelta(minutes=5), "DEGRADED"),
    (datetime.timedelta(seconds=-1), "FAILED"),
    (datetime.timedelta(days=-2), "FAILED"),
])
def test_crl_freshness_states(tmp_path, delta, state):
    r = startup.crl_freshness(_crl(tmp_path / "c.pem", NOW + delta), NOW)
    assert r["state"] == state


def test_an_unreadable_crl_is_FAILED(tmp_path):
    p = tmp_path / "c.pem"
    p.write_text("not a crl")
    assert startup.crl_freshness(str(p), NOW)["state"] == "FAILED"
    assert startup.crl_freshness(str(tmp_path / "missing.pem"), NOW)["state"] == "FAILED"


def test_no_crl_configured_gates_nothing():
    assert startup.crl_freshness(None)["state"] == "UNCONFIGURED"


def _host(monkeypatch, tmp_path, next_update):
    pki = build_test_pki(tmp_path)
    monkeypatch.setenv("GATEWAY_CA", pki["ca"])
    monkeypatch.setenv("GATEWAY_CERT", pki["gateway_cert"])
    monkeypatch.setenv("GATEWAY_KEY", pki["gateway_key"])
    monkeypatch.setenv("ZT_PKI_CRL", _crl(tmp_path / "live.pem", next_update))


def test_near_expiry_crl_is_DEGRADED_and_still_ready(monkeypatch, tmp_path):
    _host(monkeypatch, tmp_path, NOW + datetime.timedelta(hours=6))
    pki = startup.check_pki()
    assert pki["ok"] is True and pki["crl_freshness"]["state"] == "DEGRADED"
    caps = startup.degraded_capabilities([pki])
    assert any(c["capability"] == "CRL freshness" and c["severity"] == "degraded"
               for c in caps)


def test_expired_crl_is_FAILED_and_readiness_is_false(monkeypatch, tmp_path):
    _host(monkeypatch, tmp_path, NOW - datetime.timedelta(hours=1))
    pki = startup.check_pki()
    assert pki["ok"] is False and pki["crl_freshness"]["state"] == "FAILED"
    caps = startup.degraded_capabilities([pki])
    assert any(c["capability"] == "PKI trust anchor" and c["severity"] == "broken"
               for c in caps)
    monkeypatch.setattr(startup, "check_hsm", lambda: {"name": "hsm", "ok": True})
    monkeypatch.setattr(startup, "check_ai_model",
                        lambda: {"name": "ai_model", "ok": True})
    assert startup.readiness_report()["ready"] is False
