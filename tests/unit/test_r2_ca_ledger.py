"""R2 item 0: ONE CA hierarchy, signing through the HSM, with ONE revocation ledger."""
from __future__ import annotations

import datetime
import shutil
import subprocess
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from core.hsm.hsm_interface import HSMInterface
from core.zerotrust.ca_signer import (CA_HSM_LABEL, CAConfigError, HsmRsaPrivateKey,
                                      import_ca_key_once, load_ca)
from core.zerotrust.revocation_ledger import LedgerError, RevocationLedger
from deployment.lab_pki import build_hierarchy


@pytest.fixture()
def hsm():
    h = HSMInterface("", "ca-test", "1234", backend="sim")
    h.connect()
    return h


@pytest.fixture()
def pki(tmp_path):
    return build_hierarchy(tmp_path / "pki")


def _provision(hsm, pki, key=None):
    """The one-time import (deployment/ca/ca.sh import-once); never start-up."""
    return import_ca_key_once(hsm, (key or pki["intermediate_key"]).read_bytes(),
                              pki["intermediate"], pki["chain"])


def _load(hsm, pki, provision=True, **over):
    if provision and hsm.find_key(CA_HSM_LABEL) is None:
        _provision(hsm, pki)
    kw = dict(cert_path=pki["intermediate"], chain_path=pki["chain"])
    kw.update(over)
    return load_ca(hsm, **kw)


# --------------------------------------------------------------- the CA binds to the HSM
def test_ca_signs_through_the_hsm_and_holds_no_key_in_process(hsm, pki):
    signer = _load(hsm, pki)
    assert isinstance(signer.key, HsmRsaPrivateKey)
    with pytest.raises(NotImplementedError):
        signer.key.private_bytes(serialization.Encoding.PEM,
                                 serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption())
    with pytest.raises(NotImplementedError):
        signer.key.private_numbers()
    assert hsm.find_key(CA_HSM_LABEL) is not None
    # the signature the HSM made verifies under the intermediate's public key
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    sig = signer.key.sign(b"x", padding.PKCS1v15(), hashes.SHA256())
    signer.cert.public_key().verify(sig, b"x", padding.PKCS1v15(), hashes.SHA256())


def test_the_key_is_imported_once_and_found_again(hsm, pki):
    a = _load(hsm, pki)
    b = _load(hsm, pki)
    assert b.cert.serial_number == a.cert.serial_number
    with pytest.raises(CAConfigError, match="already holds"):
        _provision(hsm, pki)                       # no silent second copy


@pytest.mark.parametrize("what", ["cert", "chain", "token"])
def test_refuses_to_start_without_a_ca(hsm, pki, what):
    over = {"cert": dict(cert_path=pki["intermediate"].with_name("none.crt")),
            "chain": dict(chain_path=pki["chain"].with_name("none.crt")),
            "token": dict(provision=False)}[what]
    with pytest.raises(CAConfigError):
        _load(hsm, pki, **over)


def test_start_up_never_reads_a_key_file(hsm, pki, monkeypatch):
    """R2 Step 4: a token without the key FAILS CLOSED even when a valid key
    file sits at the old env path; nothing is imported, no CA is created."""
    monkeypatch.setenv("ZT_CA_KEY_PATH", str(pki["intermediate_key"]))
    before = sorted(p.name for p in pki["intermediate"].parent.rglob("*"))
    with pytest.raises(CAConfigError, match="holds no key"):
        load_ca(hsm, pki["intermediate"], pki["chain"])
    assert hsm.find_key(CA_HSM_LABEL) is None
    assert sorted(p.name for p in pki["intermediate"].parent.rglob("*")) == before
    import inspect
    from core.zerotrust import ca_signer
    assert "key_path" not in inspect.signature(load_ca).parameters
    assert "read_bytes" not in inspect.getsource(ca_signer.load_ca)


def test_refuses_a_root_as_the_signing_ca(hsm, pki):
    """The gateway signs with the INTERMEDIATE, never the root."""
    with pytest.raises(CAConfigError, match="self-signed"):
        _load(hsm, pki, cert_path=pki["root"])


def test_refuses_an_intermediate_not_issued_by_the_chains_root(hsm, pki, tmp_path):
    other = build_hierarchy(tmp_path / "other")
    with pytest.raises(CAConfigError, match="not issued by the root"):
        _load(hsm, pki, chain_path=other["chain"])


def test_refuses_a_key_that_is_not_the_certificates(hsm, pki, tmp_path):
    other = build_hierarchy(tmp_path / "other")
    with pytest.raises(CAConfigError, match="not the private key"):
        _provision(hsm, pki, key=other["intermediate_key"])
    assert hsm.find_key(CA_HSM_LABEL) is None


def test_refuses_a_token_key_that_does_not_match(hsm, pki, tmp_path):
    """A stale key under the same label (another hierarchy) must not be used."""
    other = build_hierarchy(tmp_path / "other")
    hsm.import_rsa_signing_key(other["intermediate_key"].read_bytes(), CA_HSM_LABEL)
    with pytest.raises(CAConfigError, match="does not match"):
        _load(hsm, pki)


# ------------------------------------------------------------------ the ledger
def _ledger(pki) -> RevocationLedger:
    return RevocationLedger(pki["ledger"])


def test_revocation_appears_in_the_ledger_the_store_and_the_crl(tmp_path):
    """The single-ledger requirement: authority = openssl index.txt; the gateway's
    cert-store flag and the CRL both derive from it."""
    from tests.r2_support import Rig
    rig = Rig(tmp_path)
    rd = rig.provision("led-1")
    assert rig.identity.revoke_certificate("led-1", "keyCompromise")
    ledger = RevocationLedger(rig.paths["ledger"])
    line = [ln for ln in rig.paths["ledger"].read_text().splitlines() if ln.startswith("R")]
    assert len(line) == 1 and f"{rd.serial:X}".rjust(len(line[0].split("\t")[3]), "0") \
        == line[0].split("\t")[3]
    assert ledger.is_revoked(rd.serial)                       # 1. the ledger (authority)
    assert rig.identity._store.is_revoked(rd.serial)          # 2. the gateway store (derived)
    crl = x509.load_pem_x509_crl(rig.identity.generate_crl())
    assert crl.get_revoked_certificate_by_serial_number(rd.serial) is not None   # 3. the CRL


def test_a_fresh_gateway_derives_its_flags_from_the_ledger(tmp_path):
    """Revocation survives a gateway restart: a new IdentityManager on the same
    ledger already knows the serial (the store is only a derived cache)."""
    from core.zerotrust.identity_manager import IdentityManager
    from tests.r2_support import Rig
    rig = Rig(tmp_path)
    rd = rig.provision("led-2")
    rig.identity.revoke_certificate("led-2", "superseded")
    again = IdentityManager(rig.identity._signer, RevocationLedger(rig.paths["ledger"]),
                            rig.registry)
    assert again._store.is_revoked(rd.serial)
    assert again.verify_certificate(rd.cert_pem).reason == "revoked"


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_openssl_gencrl_from_the_same_ledger_lists_the_gateways_revocation(tmp_path):
    """reissue_crl.sh signs the scheduled CRL with `openssl ca -gencrl` from this
    very file; a serial the GATEWAY revoked must be in it."""
    from tests.r2_support import Rig
    rig = Rig(tmp_path)
    rd = rig.provision("led-3")
    rig.identity.revoke_certificate("led-3", "keyCompromise")
    pki = rig.paths["intermediate"].parent
    (pki / "crl.cnf").write_text(
        "[ ca ]\ndefault_ca = CA_default\n[ CA_default ]\ndir = .\n"
        "database = ./crl-db/index.txt\ncrlnumber = ./crl-db/crlnumber\n"
        "certificate = ./intermediate.crt\nprivate_key = ./intermediate.key\n"
        "default_md = sha256\ndefault_crl_days = 30\n")
    out = subprocess.run(["openssl", "ca", "-config", "crl.cnf", "-gencrl", "-batch",
                          "-out", "openssl.crl"], cwd=pki, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    crl = x509.load_pem_x509_crl((pki / "openssl.crl").read_bytes())
    assert crl.get_revoked_certificate_by_serial_number(rd.serial) is not None


def test_ledger_write_is_atomic_and_idempotent(pki):
    led = _ledger(pki)
    now = datetime.datetime.now(datetime.timezone.utc)
    assert led.revoke(0xABC, "/CN=x", now + datetime.timedelta(days=1)) is True
    assert led.revoke(0xABC, "/CN=x", now + datetime.timedelta(days=1)) is False   # idempotent
    assert led.record_issued(0xDEF, "/CN=y", now + datetime.timedelta(days=1)) is True
    assert led.record_issued(0xDEF, "/CN=y", now + datetime.timedelta(days=1)) is False
    assert led.revoke(0xDEF, "/CN=y", now) is True          # V -> R keeps the subject
    assert {e.serial for e in led.entries() if e.status == "R"} == {0xABC, 0xDEF}
    assert not list(Path(pki["ledger"]).parent.glob("*.tmp"))
    # the lock is free again after use (a held lock would raise "not stealing"); the
    # lock FILE stays by design -- it is a kernel flock, not an O_EXCL marker
    assert led.revoke(0x123, "/CN=w", now) is True


def test_ledger_lock_is_never_stolen(pki):
    """A lock that is REALLY held is waited for and then refused -- never stolen."""
    from core.zerotrust import revocation_ledger as rl
    import os
    led = _ledger(pki)
    led.LOCK_TIMEOUT_S = 0.2
    lock = Path(str(pki["ledger"]) + ".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR)
    rl._os_lock(fd)
    try:
        with pytest.raises(LedgerError, match="not stealing"):
            led.revoke(1, "/CN=z", datetime.datetime.now(datetime.timezone.utc))
    finally:
        rl._os_unlock(fd)
        os.close(fd)
    assert led.revoke(1, "/CN=z", datetime.datetime.now(datetime.timezone.utc))


def test_a_holder_killed_inside_the_lock_does_not_wedge_the_ledger(pki):
    """Found by the SIGKILL campaign: an O_EXCL lock file survived its killed holder and
    the gateway then refused to start. The OS lock dies with the process."""
    import subprocess
    import sys
    code = ("import os,signal,sys;from core.zerotrust.revocation_ledger import RevocationLedger as L;"
            "l=L(sys.argv[1]);c=l._locked();c.__enter__();print('held',flush=True);"
            "os.kill(os.getpid(),signal.SIGKILL if os.name=='posix' else 9)")
    p =subprocess.run([sys.executable, "-c", code, str(pki["ledger"])],
                       capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2])
    assert "held" in p.stdout and p.returncode != 0
    assert Path(str(pki["ledger"]) + ".lock").exists()          # the stale FILE is left behind
    led = _ledger(pki)
    led.LOCK_TIMEOUT_S = 2.0
    assert led.revoke(7, "/CN=k", datetime.datetime.now(datetime.timezone.utc))


def test_publishing_advances_the_openssl_crlnumber(tmp_path):
    from core.zerotrust.crl_publisher import CRLPublisher
    from tests.r2_support import Rig
    rig = Rig(tmp_path)
    led = RevocationLedger(rig.paths["ledger"])
    before = led.crlnumber()
    shutil.copy(rig.paths["crl"], tmp_path / "crl.pem")       # the CRL already published
    rig.provision("led-4")
    rig.identity.revoke_certificate("led-4", "unit")
    out = CRLPublisher(rig.identity, tmp_path / "crl.pem", reload="none").publish()
    assert out["crl_number"] == 2
    assert led.crlnumber() == out["crl_number"] + 1 > before
    # and the CRL's issuer is the INTERMEDIATE the gateway signs with
    crl = x509.load_pem_x509_crl((tmp_path / "crl.pem").read_bytes())
    assert crl.issuer == rig.identity._ca_cert.subject


def test_async_flush_revocation_is_visible_at_once_and_durable_after_wait(tmp_path):
    """The REVOKED path renames the ledger into place WITHOUT an fsync in front of the
    CRL and flushes after the last latency-critical step: the revocation is visible
    immediately, ``wait_durable`` joins the flush, and a failed flush is reported, not
    swallowed."""
    from tests.r2_support import Rig
    rig = Rig(tmp_path)
    rd = rig.provision("led-5")
    assert rig.identity.revoke_certificate("led-5", "keyCompromise", sync=False)
    assert RevocationLedger(rig.paths["ledger"]).is_revoked(rd.serial)     # visible NOW
    rig.identity.flush_ledger_async()
    assert rig.identity.wait_durable() is True
    rig.provision("led-6")
    assert rig.identity.revoke_certificate("led-6", "keyCompromise", sync=False)
    rig.paths["ledger"].unlink()                      # the flush will find no file
    rig.identity.flush_ledger_async()
    assert rig.identity.wait_durable() is False       # reported as a failure


def test_deferred_crlnumber_is_advanced_by_the_flush_not_by_publish(tmp_path):
    """The REVOKED path leaves the openssl crlnumber to the flush thread: publish() does not
    touch it (two metadata operations off the critical path), the flush advances it, and it
    still ends ABOVE the published CRL's number."""
    from core.zerotrust.crl_publisher import CRLPublisher
    from tests.r2_support import Rig
    rig = Rig(tmp_path)
    led = RevocationLedger(rig.paths["ledger"])
    shutil.copy(rig.paths["crl"], tmp_path / "crl.pem")
    rig.provision("led-7")
    rig.identity.revoke_certificate("led-7", "unit", sync=False)
    before = led.crlnumber()
    out = CRLPublisher(rig.identity, tmp_path / "crl.pem", reload="none").publish(
        defer_crlnumber=True)
    assert out["ledger_crlnumber"] == out["crl_number"] == 2
    assert led.crlnumber() == before                       # publish() left it alone
    rig.identity.flush_ledger_async(advance_crlnumber_to=out["ledger_crlnumber"])
    assert rig.identity.wait_durable() is True
    assert led.crlnumber() == out["crl_number"] + 1 > before
