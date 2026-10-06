"""R2 item 4: readiness compares the broker's CRL copy with the authoritative CRL.

crlNumber first, then bytes. A LOWER number or DIFFERENT bytes is FAILED:
``ok: False`` in ``core``, so ``ready`` is false, plus one alert per drift.
"""
from __future__ import annotations

import datetime
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

from gateway import startup
from tests.pki_factory import build_test_pki


def _crl(pki: dict, number: int, revoked: tuple[int, ...] = ()) -> bytes:
    ca = x509.load_pem_x509_certificate(Path(pki["ca"]).read_bytes())
    key = serialization.load_pem_private_key(
        (Path(pki["ca"]).parent / "test-ca.key").read_bytes(), password=None)
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateRevocationListBuilder().issuer_name(ca.subject)
         .last_update(now - datetime.timedelta(minutes=5))
         .next_update(now + datetime.timedelta(days=7))
         .add_extension(x509.CRLNumber(number), critical=False))
    for s in revoked:
        b = b.add_revoked_certificate(x509.RevokedCertificateBuilder().serial_number(s)
                                      .revocation_date(now).build())
    return b.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    pki = build_test_pki(tmp_path / "pki")
    auth, copy = tmp_path / "crl.pem", tmp_path / "broker" / "crl.pem"
    copy.parent.mkdir()
    auth.write_bytes(_crl(pki, 7, revoked=(1234,)))
    monkeypatch.setenv("ZT_PKI_CRL", str(auth))
    monkeypatch.setenv("ZT_BROKER_CRL", str(copy))
    alerts: list[dict] = []
    monkeypatch.setattr(startup, "_send_broker_crl_alert",
                        lambda r: (alerts.append(r), "captured")[1])
    monkeypatch.setattr(startup, "_BROKER_CRL_ALERTED", set())
    return {"pki": pki, "auth": auth, "copy": copy, "alerts": alerts}


def test_matching_copy_is_ok(env) -> None:
    env["copy"].write_bytes(env["auth"].read_bytes())
    r = startup.check_broker_crl()
    assert r["ok"] and r["state"] == "OK" and env["alerts"] == []


def test_lower_crl_number_is_failed_and_alerts(env) -> None:
    env["copy"].write_bytes(_crl(env["pki"], 6))       # the previous list, no 1234
    r = startup.check_broker_crl()
    assert r["ok"] is False and r["state"] == "FAILED" and r["drift"] == "lower_number"
    assert r["broker_crl_number"] == 6 and r["authoritative_crl_number"] == 7
    assert len(env["alerts"]) == 1 and env["alerts"][0]["drift"] == "lower_number"


def test_same_number_different_bytes_is_failed_and_alerts(env) -> None:
    env["copy"].write_bytes(_crl(env["pki"], 7))       # same number, no 1234
    r = startup.check_broker_crl()
    assert r["ok"] is False and r["state"] == "FAILED" and r["drift"] == "differs"
    assert len(env["alerts"]) == 1


def test_missing_copy_is_failed(env) -> None:
    r = startup.check_broker_crl()
    assert r["ok"] is False and r["drift"] == "missing"


def test_failed_copy_makes_readiness_false(env, monkeypatch) -> None:
    env["copy"].write_bytes(_crl(env["pki"], 6))
    for name in ("check_hsm", "check_ai_model", "check_pki"):
        monkeypatch.setattr(startup, name, lambda n=name: {"name": n.split("_", 1)[1],
                                                          "ok": True})
    rep = startup.readiness_report()
    assert rep["ready"] is False
    assert any(d["capability"] == "broker revocation list" and d["severity"] == "broken"
               for d in rep["degraded"])
    env["copy"].write_bytes(env["auth"].read_bytes())  # re-staged -> ready again
    assert startup.readiness_report()["ready"] is True


def test_alert_once_per_distinct_drift(env) -> None:
    env["copy"].write_bytes(_crl(env["pki"], 6))
    for _ in range(5):
        startup.check_broker_crl()
    assert len(env["alerts"]) == 1                      # /ready polls do not page 5x
    env["copy"].write_bytes(_crl(env["pki"], 5))        # a different drift does
    startup.check_broker_crl()
    assert len(env["alerts"]) == 2


def test_no_authoritative_crl_gates_nothing(env) -> None:
    env["auth"].unlink()
    r = startup.check_broker_crl()
    assert r["ok"] and r["state"] == "UNCONFIGURED"


def test_real_alert_path_logs_error_without_a_webhook(monkeypatch) -> None:
    from loguru import logger
    monkeypatch.delenv("ZT_ALERT_WEBHOOK_URL", raising=False)
    seen: list[str] = []
    sink = logger.add(lambda m: seen.append(str(m)), level="ERROR")
    try:
        out = startup._send_broker_crl_alert({"state": "FAILED", "broker_copy": "b",
                                              "authoritative": "a"})
    finally:
        logger.remove(sink)
    assert out == "logged (no webhook armed)"
    assert any("broker CRL copy FAILED" in m for m in seen)
