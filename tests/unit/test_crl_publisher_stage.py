"""R2 item 2: the REVOKED path's CRLPublisher stages the broker copy (shared code)."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.zerotrust import crl_stage
from core.zerotrust.crl_publisher import CRLPublisher, CRLPublishError
from tests.r2_support import Rig


@pytest.fixture(scope="module")
def idm_pair(tmp_path_factory):
    rig = Rig(tmp_path_factory.mktemp("crl_pub_rig"))
    return rig.identity, rig


def _revoke(rig: Rig, device: str) -> int:
    rd = rig.provision(device)
    assert rig.identity.revoke_certificate(device, "unit")
    return rd.serial


def test_publish_stages_byte_identical_copy_with_rising_crl_number(idm_pair, tmp_path) -> None:
    idm, rig = idm_pair
    auth, copy = tmp_path / "crl.pem", tmp_path / "broker" / "crl.pem"
    pub = CRLPublisher(idm, auth, broker_copy=copy, reload="none")
    s1 = _revoke(rig, "u1")
    o1 = pub.publish(must_contain=s1)
    assert copy.read_bytes() == auth.read_bytes()
    assert o1["staged"]["sha256"] == crl_stage.sha256(auth.read_bytes())
    s2 = _revoke(rig, "u2")
    o2 = pub.publish(must_contain=s2)
    assert o2["crl_number"] == o1["crl_number"] + 1
    assert crl_stage.compare(auth, copy)["state"] == "match"
    assert {s1, s2} <= set(o2["revoked_serials"])


def test_refuses_to_overwrite_another_issuers_crl(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    other = Rig(tmp_path / "someone-else")
    auth = tmp_path / "crl.pem"
    auth.write_bytes(other.identity.generate_crl())
    before = auth.read_bytes()
    with pytest.raises(CRLPublishError, match="issued by"):
        CRLPublisher(idm, auth, reload="none").publish()
    assert auth.read_bytes() == before                  # the other CA's list untouched


def test_refuses_a_crl_that_drops_a_revocation(tmp_path) -> None:
    rig = Rig(tmp_path / "drop")
    idm = rig.identity
    auth = tmp_path / "crl.pem"
    pub = CRLPublisher(idm, auth, reload="none")
    s = _revoke(rig, "d1")
    pub.publish(must_contain=s)
    # a ledger that forgot the revocation (R2 item 0: the ledger IS the authority)
    rig.paths["ledger"].write_text("".join(
        ln + "\n" for ln in rig.paths["ledger"].read_text().splitlines()
        if not ln.startswith("R")), encoding="ascii")
    with pytest.raises(CRLPublishError, match="dropped"):
        pub.publish()


def test_r1_layout_has_no_separate_copy(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    out = CRLPublisher(idm, tmp_path / "crl.pem", reload="none").publish()
    assert "staged" not in out


def test_reload_none_and_unknown_spec(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    assert CRLPublisher(idm, tmp_path / "c.pem", reload="none").reload_broker() == []
    with pytest.raises(CRLPublishError, match="unknown"):
        CRLPublisher(idm, tmp_path / "c.pem", reload="bogus:x").reload_broker()


def test_stage_never_leaves_a_partial_file(idm_pair, tmp_path) -> None:
    import threading
    idm, _ = idm_pair
    src_a, src_b = tmp_path / "a.pem", tmp_path / "b.pem"
    src_a.write_bytes(idm.generate_crl())
    src_b.write_bytes(idm.generate_crl() + b"\n")        # different length
    dst = tmp_path / "dst.pem"
    crl_stage.stage(src_a, dst)
    ok = {src_a.read_bytes(), src_b.read_bytes()}
    seen, stop = [], threading.Event()

    def reader():
        while not stop.is_set():
            try:
                seen.append(dst.read_bytes())
            except PermissionError:          # Windows: os.replace mid-open
                pass

    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(200):
            crl_stage.stage(src_b if i % 2 else src_a, dst)
    finally:
        stop.set()
        t.join(timeout=10)
    assert seen and all(s in ok for s in seen)
