"""§2.7 P4 — expiry is visible before it is an outage.

``docs/PKI_PRODUCTION.md`` recorded "1-year leaf lifetime, no rotation
automation. Nothing renews them, nothing warns before expiry, and expiry will
present as a fleet-wide connection failure." ``check_pki()`` is the warning
that did not exist.

Both branches of the readiness decision are exercised here, deliberately:
putting the check in ``core`` changed ``--check`` semantics, so "an expired
anchor makes the gateway not-ready" is a behaviour that has to be pinned in
both directions or it is just an opinion in a docstring.

Every certificate below is minted in ``tmp_path`` with a chosen ``not_after``.
Nothing here touches ``certs/`` — the shipped dev PKI is read-only for tests.
"""
import datetime
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from gateway.startup import PKI_EXPIRY_WARN_DAYS, check_pki, readiness_report

ANCHOR_VARS = ("GATEWAY_CA", "GATEWAY_CERT", "GATEWAY_KEY")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (*ANCHOR_VARS, "ZT_PKI_STRICT", "ZT_PKI_CRL"):
        monkeypatch.delenv(var, raising=False)


def _mint(dest: Path, cn: str, days_from_now: float) -> str:
    """A self-signed certificate expiring exactly *days_from_now* from now.

    Negative values mint an already-expired certificate, which is the only way
    to test the not-ready branch without waiting a year.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=400))
        .not_valid_after(now + datetime.timedelta(days=days_from_now))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None),
                       critical=True)
        .sign(key, hashes.SHA256())
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return str(dest)


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def test_reports_real_not_after_data_from_the_actual_bundle(monkeypatch, tmp_path):
    ca = _mint(tmp_path / "ca.crt", "Some Real Root", 500)
    monkeypatch.setenv("GATEWAY_CA", ca)
    monkeypatch.setenv("GATEWAY_CERT", str(tmp_path / "absent.crt"))

    result = check_pki()
    assert result["ok"] is True
    assert result["anchor"] == ca
    entry = result["certificates"][0]
    assert entry["subject_cn"] == "Some Real Root"
    assert entry["role"] == "anchor"
    # 499 or 500 depending on where the clock falls inside the day
    assert 498 <= entry["days_remaining"] <= 500
    assert entry["not_after"].startswith(str(datetime.date.today().year + 1)[:2])


def test_it_reports_the_gateway_leaf_as_well_as_the_anchor(monkeypatch, tmp_path):
    monkeypatch.setenv("GATEWAY_CA", _mint(tmp_path / "ca.crt", "Root", 500))
    monkeypatch.setenv("GATEWAY_CERT", _mint(tmp_path / "gw.crt", "gateway.local", 88))
    roles = {e["role"]: e for e in check_pki()["certificates"]}
    assert set(roles) == {"anchor", "gateway_leaf"}
    assert roles["gateway_leaf"]["subject_cn"] == "gateway.local"


def test_it_reports_whether_the_anchor_is_the_development_root(monkeypatch):
    """Against the real shipped bundle, which IS the dev root."""
    ca = Path(__file__).resolve().parents[2] / "certs" / "ca-chain.crt"
    if not ca.exists():
        pytest.skip("dev PKI not generated")
    monkeypatch.setenv("GATEWAY_CA", str(ca))
    result = check_pki()
    assert result["is_development_root"] is True
    assert result["ok"] is True
    cns = {e["subject_cn"] for e in result["certificates"]}
    assert "ZTIOT Root CA" in cns


def test_it_reports_the_resolved_crl(monkeypatch, tmp_path):
    monkeypatch.setenv("GATEWAY_CA", _mint(tmp_path / "ca.crt", "Root", 500))
    assert check_pki()["crl"] is None
    monkeypatch.setenv("ZT_PKI_CRL", "/opt/pki/list.crl")
    assert check_pki()["crl"] == "/opt/pki/list.crl"


# --------------------------------------------------------------------------- #
# Expiring is not expired
# --------------------------------------------------------------------------- #
def test_a_certificate_inside_the_warn_window_warns_but_stays_ok(monkeypatch, tmp_path):
    monkeypatch.setenv("GATEWAY_CA",
                       _mint(tmp_path / "ca.crt", "Nearly", PKI_EXPIRY_WARN_DAYS - 5))
    monkeypatch.setenv("GATEWAY_CERT", str(tmp_path / "absent.crt"))
    result = check_pki()
    assert result["ok"] is True, "expiring must not be reported as expired"
    assert "warning" in result and "Nearly" in result["warning"]


def test_a_healthy_certificate_carries_no_warning(monkeypatch, tmp_path):
    monkeypatch.setenv("GATEWAY_CA",
                       _mint(tmp_path / "ca.crt", "Fine", PKI_EXPIRY_WARN_DAYS + 60))
    monkeypatch.setenv("GATEWAY_CERT", str(tmp_path / "absent.crt"))
    result = check_pki()
    assert result["ok"] is True
    assert "warning" not in result


def test_the_warn_threshold_is_thirty_days():
    """Pinned because it is a stated operational commitment, not a free knob."""
    assert PKI_EXPIRY_WARN_DAYS == 30


# --------------------------------------------------------------------------- #
# The readiness decision, BOTH directions (the P4 gate)
# --------------------------------------------------------------------------- #
def test_an_expired_anchor_reports_not_ok(monkeypatch, tmp_path):
    monkeypatch.setenv("GATEWAY_CA", _mint(tmp_path / "ca.crt", "Stale", -1))
    monkeypatch.setenv("GATEWAY_CERT", str(tmp_path / "absent.crt"))
    result = check_pki()
    assert result["ok"] is False
    assert "expired" in result["detail"] and "Stale" in result["detail"]


def test_an_expired_anchor_makes_the_whole_gateway_not_ready(monkeypatch, tmp_path):
    """The deliberate semantic change: check_pki is a CORE check."""
    monkeypatch.setenv("GATEWAY_CA", _mint(tmp_path / "ca.crt", "Stale", -1))
    monkeypatch.setenv("GATEWAY_CERT", str(tmp_path / "absent.crt"))
    report = readiness_report()
    assert report["ready"] is False
    pki = next(c for c in report["core"] if c["name"] == "pki")
    assert pki["ok"] is False


def test_a_valid_anchor_does_not_by_itself_make_the_gateway_not_ready(
        monkeypatch, tmp_path):
    """The other direction. If this fails, the test above proves nothing —
    'not ready' would just be the machine's baseline state."""
    monkeypatch.setenv("GATEWAY_CA", _mint(tmp_path / "ca.crt", "Good", 900))
    monkeypatch.setenv("GATEWAY_CERT", str(tmp_path / "absent.crt"))
    report = readiness_report()
    pki = next(c for c in report["core"] if c["name"] == "pki")
    assert pki["ok"] is True
    assert "pki" in [c["name"] for c in report["core"]], "must be a CORE check"


def test_pki_is_in_core_not_services(monkeypatch, tmp_path):
    monkeypatch.setenv("GATEWAY_CA", _mint(tmp_path / "ca.crt", "Good", 900))
    report = readiness_report()
    assert "pki" in {c["name"] for c in report["core"]}
    assert "pki" not in {s["name"] for s in report["services"]}


# --------------------------------------------------------------------------- #
# Degenerate inputs
# --------------------------------------------------------------------------- #
def test_a_missing_pki_is_ok_and_says_it_is_unconfigured(monkeypatch, tmp_path):
    """A fresh checkout has no certs/. That must not be 'not ready'."""
    monkeypatch.setenv("GATEWAY_CA", str(tmp_path / "nothing-here.crt"))
    result = check_pki()
    assert result["ok"] is True
    assert result["configured"] is False


def test_a_malformed_anchor_fails_visibly(monkeypatch, tmp_path):
    """ca_bundle_is_development_root swallows parse errors and falls back to a
    substring scan, so a corrupt bundle reports the same answer as a clean
    non-dev one. check_pki must not inherit that ambiguity."""
    bad = tmp_path / "bad.crt"
    bad.write_text("-----BEGIN CERTIFICATE-----\nnot a certificate\n"
                   "-----END CERTIFICATE-----\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_CA", str(bad))
    result = check_pki()
    assert result["ok"] is False
    assert "could not be parsed" in result["detail"]
