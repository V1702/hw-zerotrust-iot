"""R2 follow-up 1: the REVOKED path survives a kill between any two steps.

A kill is injected at every step boundary of ``ResponseEngine._enter_revoked`` (the
production code, unchanged) with a ``BaseException`` that no ``except`` in the path
can swallow. The "restarted gateway" is a SECOND set of objects -- a fresh
IdentityManager, trust machine, AuthEngine, key-metadata store, CRL publisher --
over the same ledger, CRL files, key token and database: exactly what a new process
finds. ``ResponseEngine.recover_revocations`` (run by ``gateway.startup.bootstrap``)
must make the revocation true again:

  (a) the revoked serial is in the published CRL AND the broker's copy;
  (b) the next CRL re-issue -- the gateway's own, and openssl's from the ledger -- does
      not drop it;
  (c) the device is REVOKED, its keys are gone, it cannot authenticate.

The Docker lab (deployment/r2/crash_e2e.py) repeats this with a real SIGKILL against
a real broker; this suite is the exhaustive, deterministic version.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from cryptography import x509

from core.ai_defense.response_engine import ResponseEngine
from core.ai_defense.sla_monitor import SLAMonitor
from core.hsm.key_manager import KeyManager
from core.zerotrust import crl_stage
from core.zerotrust.auth_engine import AuthEngine
from core.zerotrust.crl_publisher import CRLPublishError, CRLPublisher
from core.zerotrust.identity_manager import IdentityManager
from core.zerotrust.micro_seg import MicroSegmentation
from core.zerotrust.revocation_ledger import RevocationLedger
from core.zerotrust.trust_state import TrustState, TrustStateMachine
from tests.r2_support import Rig


class Crash(BaseException):
    """A process kill: nothing in the path catches BaseException."""


class _Net:
    """Test double for the nftables enforcer (no nft on the unit host)."""

    def apply(self, device_id, ip):
        return True

    def confirm(self, device_id):
        return True


class Gateway:
    """One 'process': every collaborator ``ResponseEngine`` needs, over shared storage."""

    def __init__(self, rig: Rig, crl: Path, copy: Path, *, first: bool):
        if first:
            self.identity = rig.identity
            self.trust = rig.trust
            self.auth = rig.auth
        else:                                           # a new process: nothing in memory
            self.identity = IdentityManager(rig.identity._signer,
                                            RevocationLedger(rig.paths["ledger"]),
                                            rig.registry)
            self.trust = TrustStateMachine()
            self.auth = AuthEngine(puf_registry=rig.registry, identity_manager=self.identity,
                                   trust_states=self.trust, schr_service=rig.service)
        self.keys = KeyManager(rig.hsm)
        self.seg = MicroSegmentation()
        self.pub = CRLPublisher(self.identity, crl, broker_copy=copy, reload="none")
        self.engine = ResponseEngine(
            policy_engine=object(), micro_seg=self.seg, key_manager=self.keys,
            auth_engine=self.auth, trust_states=self.trust, net_enforcer=_Net(),
            identity_manager=self.identity, crl_publisher=self.pub,
            sla_monitor=SLAMonitor())


@pytest.fixture()
def lab(tmp_path):
    rig = Rig(tmp_path)
    crl, copy = tmp_path / "crl.pem", tmp_path / "broker" / "crl.pem"
    shutil.copy(rig.paths["crl"], crl)
    copy.parent.mkdir()
    shutil.copy(crl, copy)
    return rig, crl, copy


def _device(rig, gw: Gateway, name: str):
    rd = rig.provision(name)
    gw.keys.provision_session_key(name)
    gw.seg.set_device_ip(name, "10.0.0.9")
    gw.seg.assign_device(name, "segment_sensor")
    return rd


def _revoke(gw: Gateway, name: str) -> None:
    gw.engine._enter_revoked(name, "unit", {}, [])
    gw.engine.wait_crl()                    # R3: the CRL half runs after the ack; a Crash there re-raises


def _arm(monkeypatch, gw: Gateway, where: str, step: str, hook: str | None = None):
    """Make ``step`` crash before / after it runs."""
    owner = {"revoke_certificate": gw.identity, "revoke_device": gw.auth,
             "_isolate_network": gw.engine, "publish": gw.pub, "reload_broker": gw.pub,
             "wipe_device_keys": gw.keys, "destroy": gw.identity.puf_registry,
             "flush_ledger_async": gw.identity}.get(step)
    if step == "stage":                                 # inside publish: CRL written, copy not
        orig, owner, name = crl_stage.stage, crl_stage, "stage"
    else:
        orig, name = getattr(owner, step), step

    def wrapped(*a, **k):
        if where == "before":
            raise Crash(f"before {step}")
        out = orig(*a, **k)
        raise Crash(f"after {step}")

    monkeypatch.setattr(owner, name, wrapped)


STEPS = [("before", "revoke_certificate"), ("after", "revoke_certificate"),
         ("after", "revoke_device"), ("after", "_isolate_network"),
         ("before", "stage"), ("after", "publish"), ("after", "reload_broker"),
         ("after", "wipe_device_keys"), ("after", "destroy"), ("after", "flush_ledger_async")]


def _crl_serials(path: Path) -> set[int]:
    return {r.serial_number for r in x509.load_pem_x509_crl(path.read_bytes())}


def _assert_revoked_everywhere(rig, gw2: Gateway, rd, crl: Path, copy: Path, name: str):
    # (a) the published CRL and the broker's copy, byte-identical
    assert rd.serial in _crl_serials(crl)
    assert rd.serial in _crl_serials(copy)
    assert copy.read_bytes() == crl.read_bytes()
    assert gw2.identity.ledger.is_revoked(rd.serial)
    # (b) the next re-issue -- openssl's from the ledger, then the gateway's own -- keeps
    #     it, and openssl numbers ABOVE what was published (a kill before the REVOKED
    #     path's last step leaves the ledger's crlnumber behind the published CRL)
    published_no = x509.load_pem_x509_crl(crl.read_bytes()).extensions.get_extension_for_class(
        x509.CRLNumber).value.crl_number
    if shutil.which("openssl"):
        pki = rig.paths["intermediate"].parent
        if not (pki / "crl.cnf").exists():
            (pki / "crl.cnf").write_text(
                "[ ca ]\ndefault_ca = CA_default\n[ CA_default ]\ndir = .\n"
                "database = ./crl-db/index.txt\ncrlnumber = ./crl-db/crlnumber\n"
                "certificate = ./intermediate.crt\nprivate_key = ./intermediate.key\n"
                "default_md = sha256\ndefault_crl_days = 30\n")
        res = subprocess.run(["openssl", "ca", "-config", "crl.cnf", "-gencrl", "-batch",
                              "-out", "reissued.crl"], cwd=pki, capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
        again = x509.load_pem_x509_crl((pki / "reissued.crl").read_bytes())
        assert again.get_revoked_certificate_by_serial_number(rd.serial) is not None
        assert again.extensions.get_extension_for_class(
            x509.CRLNumber).value.crl_number > published_no
    out = gw2.pub.publish()
    assert rd.serial in out["revoked_serials"] and rd.serial in _crl_serials(crl)
    # (c) REVOKED, no keys, cannot authenticate
    assert gw2.trust.state(name) is TrustState.REVOKED
    assert not rig.registry.is_enrolled(name)
    assert rig.hsm.find_key(gw2.keys.session_label(name)) is None
    nonce = gw2.auth._puf.challenge  # enrolment is gone: no challenge can even be issued
    with pytest.raises(Exception):
        nonce(name, "auth")
    assert gw2.auth.authenticate_device(name, rd.cert_pem, bytes(16), bytes(16)) is None


@pytest.mark.parametrize("where,step", STEPS, ids=[f"{w}-{s}" for w, s in STEPS])
def test_a_kill_at_every_step_boundary_loses_nothing_once_the_ledger_has_it(
        lab, monkeypatch, where, step):
    rig, crl, copy = lab
    gw1 = Gateway(rig, crl, copy, first=True)
    name = f"cr-{where}-{step}".replace("_", "-")
    rd = _device(rig, gw1, name)
    gw1.engine.trust_states.get(name)
    with monkeypatch.context() as m:
        _arm(m, gw1, where, step)
        with pytest.raises(Crash):
            _revoke(gw1, name)
    committed = RevocationLedger(rig.paths["ledger"]).is_revoked(rd.serial)

    gw2 = Gateway(rig, crl, copy, first=False)             # the restarted process
    report = gw2.engine.recover_revocations()
    if not committed:
        # killed BEFORE the commit point: nothing durable happened -- no half-revocation
        assert (where, step) == ("before", "revoke_certificate")
        assert report["devices"] == [] and report["revoked"] == []
        assert rd.serial not in _crl_serials(crl)
        assert gw2.identity.verify_certificate(rd.cert_pem).is_valid
        assert rig.registry.is_enrolled(name)
        return
    assert (where, step) != ("before", "revoke_certificate")
    assert [d["device_id"] for d in report["devices"]] == [name]
    _assert_revoked_everywhere(rig, gw2, rd, crl, copy, name)


def test_recovery_is_idempotent_and_a_second_run_changes_nothing(lab):
    rig, crl, copy = lab
    gw1 = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw1, "cr-idem")
    _revoke(gw1, "cr-idem")
    gw1.identity.wait_durable()
    gw2 = Gateway(rig, crl, copy, first=False)
    first = gw2.engine.recover_revocations()
    snap = (crl.read_bytes(), copy.read_bytes(), rig.paths["ledger"].read_bytes())
    second = gw2.engine.recover_revocations()
    assert not first["republished"] and not second["republished"]
    assert snap == (crl.read_bytes(), copy.read_bytes(), rig.paths["ledger"].read_bytes())
    assert first["revoked"] == second["revoked"] == [rd.serial]


# ---------------------------------------------------- power loss: unsynced files lost
LOST = [(l, c, b) for l in (0, 1) for c in (0, 1) for b in (0, 1) if (l, c, b) != (1, 1, 1)]


@pytest.mark.parametrize("lost", LOST, ids=lambda t: "lost-" + "".join(
    n for n, f in zip(("ledger-", "crl-", "copy"), t) if f).strip("-"))
def test_power_loss_that_drops_unsynced_files_is_recovered_while_one_record_survives(
        lab, lost):
    """Any one surviving record rebuilds the others. Since R2 FU1 the REVOKED path
    makes the ledger durable before it acknowledges (R3: the CRL and the broker copy
    follow, rebuilt from it), so after an ack nothing can be lost; these combinations stand for other ways a record
    goes missing (an operator restoring an old ledger, a filesystem that does not keep
    rename order) and pin RECONCILIATION: a surviving CRL re-enters a lost ledger
    record (``imported_from_crl``), a surviving ledger re-publishes the lists."""
    rig, crl, copy = lab
    before = (rig.paths["ledger"].read_bytes(), crl.read_bytes(), copy.read_bytes())
    gw1 = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw1, "cr-pl")
    # the device's own V line is part of the ledger BEFORE the revocation: keep it
    ledger_before = rig.paths["ledger"].read_bytes()
    _revoke(gw1, "cr-pl")
    if lost[0]:
        rig.paths["ledger"].write_bytes(ledger_before)
    if lost[1]:
        crl.write_bytes(before[1])
    if lost[2]:
        copy.write_bytes(before[2])
    gw2 = Gateway(rig, crl, copy, first=False)
    report = gw2.engine.recover_revocations()
    assert rd.serial in report["revoked"]
    if lost[0]:
        assert report["imported_from_crl"] == [rd.serial]
    _assert_revoked_everywhere(rig, gw2, rd, crl, copy, "cr-pl")


def test_documented_limit__losing_ledger_crl_and_copy_together_loses_an_unsynced_revocation(lab):
    """What recovery CANNOT do: invent a revocation no durable record holds. Up to
    R2 FU1 this was a live window (the fsync ran after the ack, and the emulated
    power-loss campaign lost acked revocations in it); the REVOKED path now makes the
    ledger durable before the ack, so after an ack this state is unreachable. The test pins the boundary: lose all three, nothing is left
    to recover from."""
    rig, crl, copy = lab
    before = (crl.read_bytes(), copy.read_bytes())
    gw1 = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw1, "cr-limit")
    ledger_before = rig.paths["ledger"].read_bytes()
    _revoke(gw1, "cr-limit")
    rig.paths["ledger"].write_bytes(ledger_before)
    crl.write_bytes(before[0])
    copy.write_bytes(before[1])
    gw2 = Gateway(rig, crl, copy, first=False)
    assert gw2.engine.recover_revocations()["revoked"] == []
    assert rd.serial not in _crl_serials(crl)


def test_once_wait_durable_returns_the_revocation_is_on_stable_storage(lab):
    rig, crl, copy = lab
    gw1 = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw1, "cr-dur")
    _revoke(gw1, "cr-dur")
    assert gw1.identity.wait_durable() is True
    assert RevocationLedger(rig.paths["ledger"]).crlnumber() == \
        x509.load_pem_x509_crl(crl.read_bytes()).extensions.get_extension_for_class(
            x509.CRLNumber).value.crl_number + 1
    assert rd.serial in _crl_serials(crl) and rd.serial in _crl_serials(copy)


def test_a_crl_not_signed_by_our_ca_stops_the_gateway_starting(lab, tmp_path):
    from deployment.lab_pki import build_hierarchy
    rig, crl, copy = lab
    other = build_hierarchy(tmp_path / "other")
    crl.write_bytes(Path(other["crl"]).read_bytes())
    gw = Gateway(rig, crl, copy, first=False)
    # nothing revoked: another CA's list is only reported
    assert gw.engine.recover_revocations()["foreign_crl"] == [str(crl)]
    # something revoked: it cannot be enforced over that list -> refuse to start
    rd = _device(rig, gw, "cr-foreign")
    rig.identity.revoke_certificate("cr-foreign", "unit")
    with pytest.raises(CRLPublishError, match="cannot be trusted"):
        gw.engine.recover_revocations()


def test_the_ledger_commit_precedes_every_other_effect(lab, monkeypatch):
    """Ordering is the whole point: record, in order, what each step saw of the ledger."""
    rig, crl, copy = lab
    gw = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw, "cr-order")
    seen: list[tuple[str, bool]] = []
    ledger = RevocationLedger(rig.paths["ledger"])

    def spy(owner, name):
        orig = getattr(owner, name)

        def w(*a, **k):
            seen.append((name, ledger.is_revoked(rd.serial)))
            return orig(*a, **k)
        monkeypatch.setattr(owner, name, w)

    for owner, name in ((gw.auth, "revoke_device"), (gw.engine, "_isolate_network"),
                        (gw.pub, "publish"), (gw.pub, "reload_broker"),
                        (gw.keys, "wipe_device_keys"), (gw.identity.puf_registry, "destroy")):
        spy(owner, name)
    _revoke(gw, "cr-order")
    assert [n for n, _ in seen] == ["revoke_device", "_isolate_network", "wipe_device_keys",
                                    "destroy", "publish", "reload_broker"]
    assert all(revoked for _, revoked in seen)


# ------------------------------------------------- R2 FU1: reconciliation + monotone
def test_mutation__without_the_crl_import_a_lost_ledger_record_is_lost(lab, monkeypatch):
    """MUTATION CONTROL for reconciliation: switch off exactly the CRL -> ledger
    import and the lost-ledger case above must lose the revocation."""
    rig, crl, copy = lab
    gw1 = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw1, "cr-mut")
    ledger_before = rig.paths["ledger"].read_bytes()
    _revoke(gw1, "cr-mut")
    rig.paths["ledger"].write_bytes(ledger_before)           # the ledger record is gone
    monkeypatch.setattr(ResponseEngine, "_import_from_crls", lambda self, listed, report: None)
    gw2 = Gateway(rig, crl, copy, first=False)
    report = gw2.engine.recover_revocations()
    # the revocation is LOST: not in the ledger, the device is not REVOKED
    assert rd.serial not in report["revoked"]
    assert not RevocationLedger(rig.paths["ledger"]).is_revoked(rd.serial)
    assert gw2.trust.state("cr-mut") is not TrustState.REVOKED
    # (the monotone guard still refuses to publish a list without it: fail closed at
    # the next re-issue, but the gateway itself has forgotten the revocation)
    with pytest.raises(CRLPublishError, match="dropped revoked serials"):
        gw2.pub.publish()


def _crl_with(rig, serials: list[int]) -> bytes:
    """A CRL of the rig's CA listing exactly ``serials``."""
    import datetime
    from cryptography.hazmat.primitives import hashes
    ca = x509.load_pem_x509_certificate(rig.identity.get_ca_cert_pem())
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateRevocationListBuilder().issuer_name(ca.subject)
         .last_update(now).next_update(now + datetime.timedelta(days=1)))
    for s_ in serials:
        b = b.add_revoked_certificate(x509.RevokedCertificateBuilder().serial_number(s_)
                                      .revocation_date(now).build())
    return b.sign(rig.identity._ca_key, hashes.SHA256()).public_bytes(
        __import__("cryptography.hazmat.primitives.serialization",
                   fromlist=["Encoding"]).Encoding.PEM)


def test_monotone__a_reissue_that_drops_a_serial_is_refused_even_at_the_same_count(lab):
    rig, _, _ = lab
    old, new = _crl_with(rig, [11, 12]), _crl_with(rig, [11, 13])
    out = crl_stage.monotone(old, new, rig.paths["ledger"])
    assert not out["ok"] and out["dropped"] == [12]               # a COUNT check passes this
    assert crl_stage.monotone(old, _crl_with(rig, [11, 12, 13]), rig.paths["ledger"])["ok"]


def test_monotone__only_an_EXPIRED_certificate_may_leave_the_list(lab, tmp_path):
    rig, _, _ = lab
    ledger = tmp_path / "index.txt"
    ledger.write_text("R\t200101000000Z\t260101000000Z\t0B\tunknown\t/CN=old\n"
                      "R\t491231235959Z\t260101000000Z\t0C\tunknown\t/CN=live\n",
                      encoding="ascii")
    old = _crl_with(rig, [11, 12])
    expired_gone = crl_stage.monotone(old, _crl_with(rig, [12]), ledger)
    assert expired_gone["ok"] and expired_gone["expired_dropped"] == [11]
    live_gone = crl_stage.monotone(old, _crl_with(rig, [11]), ledger)
    assert not live_gone["ok"] and live_gone["dropped"] == [12]
    assert not crl_stage.monotone(old, _crl_with(rig, [12]), None)["ok"]   # no ledger: no drop


def test_publish_checks_the_broker_copy_too(lab):
    """After a power loss the broker's copy can be the NEWER list. A publish that
    would drop a serial only the copy lists is refused (reconciliation runs first at
    start-up and imports it)."""
    rig, crl, copy = lab
    gw = Gateway(rig, crl, copy, first=True)
    copy.write_bytes(_crl_with(rig, [424242]))
    with pytest.raises(CRLPublishError, match="dropped revoked serials"):
        gw.pub.publish()
