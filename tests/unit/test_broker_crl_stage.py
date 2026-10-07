"""R2 pre-task 3: the broker's CRL copy is part of the PKI lifecycle.

The DEFAULT mosquitto.conf enforces ``crlfile /mosquitto/certs/crl.pem``
(the bind-mounted ``config/mosquitto/certs/crl.pem``). A renewal that refreshed
only ``certs/crl.pem`` would leave the broker on a stale list, so drift between
the two copies is a due renewal and ``reissue_crl.sh`` re-stages both.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from tests.pki_factory import build_test_pki

REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "pki_lifecycle_stage", REPO / "deployment" / "scripts" / "pki_lifecycle.py")
pki_lifecycle = importlib.util.module_from_spec(_SPEC)
sys.modules["pki_lifecycle_stage"] = pki_lifecycle
_SPEC.loader.exec_module(pki_lifecycle)


@pytest.fixture()
def certs(tmp_path: Path) -> Path:
    pki = build_test_pki(tmp_path / "pki")
    d = tmp_path / "certs"
    d.mkdir()
    (d / "crl.pem").write_bytes(Path(pki["crl"]).read_bytes())
    return d


def _stage(inv):
    return [e for e in inv if e["kind"] == "crl_stage"]


def test_matching_copy_is_not_due(certs: Path, tmp_path: Path) -> None:
    staged = tmp_path / "broker_crl.pem"
    staged.write_bytes((certs / "crl.pem").read_bytes())
    assert _stage(pki_lifecycle.inventory(certs, broker_crl=staged)) == []


@pytest.mark.parametrize("state", ["missing", "differs"])
def test_drift_is_due_now_and_renewable(certs: Path, tmp_path: Path, state: str) -> None:
    staged = tmp_path / "broker_crl.pem"
    if state == "differs":
        staged.write_bytes(b"-----BEGIN X509 CRL-----\nstale\n-----END X509 CRL-----\n")
    inv = pki_lifecycle.inventory(certs, broker_crl=staged)
    (e,) = _stage(inv)
    assert e["stage_state"] == state and e["renewable"] and e["tool"] == "reissue_crl.sh"
    # due even with a 0-day threshold: drift is never "not yet"
    buckets = pki_lifecycle.classify(inv, threshold=0, crl_threshold=0)
    assert e in buckets["renewable"] and e not in buckets["expired"]


def test_one_reissue_covers_crl_and_stage(monkeypatch) -> None:
    """RESTORED (R2 audit): ``renew`` must run reissue_crl.sh ONCE for the CRL and the
    broker-copy targets together -- the script stages as part of re-issuing, so a second
    call would only re-sign a second CRL. The real script is exercised end to end in
    tests/integration/test_reissue_crl_stage_real.py; this pins the de-duplication."""
    calls = []
    monkeypatch.setattr(pki_lifecycle, "_bash", lambda: "bash")
    monkeypatch.setattr(pki_lifecycle, "_run",
                        lambda script, *a: (calls.append(script), (0, "ok"))[1])
    targets = [{"kind": "crl", "name": "crl", "renewable": True},
               {"kind": "crl_stage", "name": "broker_crl", "renewable": True}]
    out = pki_lifecycle.renew(targets)
    assert calls == ["reissue_crl.sh"] and all(r["ok"] for r in out)


def test_default_config_enforces_crl() -> None:
    conf = (REPO / "config" / "mosquitto" / "mosquitto.conf").read_text(encoding="utf-8")
    lines = [l.split("#")[0].strip() for l in conf.splitlines()]
    assert "crlfile /mosquitto/certs/crl.pem" in lines
    assert "require_certificate true" in lines


def test_renewal_and_prepare_call_the_shared_stage_code() -> None:
    # behaviour is tested for real in tests/integration/test_reissue_crl_stage_real.py;
    # this pins that both scripts use the SAME module the REVOKED path uses
    reissue = (REPO / "deployment" / "scripts" / "reissue_crl.sh").read_text(encoding="utf-8")
    assert "-m core.zerotrust.crl_stage stage" in reissue
    prep = (REPO / "config" / "mosquitto" / "prepare_certs.sh").read_text(encoding="utf-8")
    assert "-m core.zerotrust.crl_stage stage" in prep and "exit 1" in prep


def test_drift_has_no_clock(certs: Path, tmp_path: Path) -> None:
    """Drift is not a date: it must not fake a days_remaining (that broke the
    supplied-clock contract) yet stays due and is never reported as expired."""
    import datetime
    future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=5000)
    inv = pki_lifecycle.inventory(certs, now=future, broker_crl=tmp_path / "absent.pem")
    (e,) = _stage(inv)
    assert e["days_remaining"] is None
    b = pki_lifecycle.classify(inv, threshold=0, crl_threshold=0)
    assert e in b["renewable"] and e not in b["expired"]
