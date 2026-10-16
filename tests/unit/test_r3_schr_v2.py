"""R3 / A-R3-1: SCHR wire version 2 on the ONE verifier path.

Every negative is paired with an accept-good in the same test (same rig, same
device), and every guard has a mutation control: the guard disabled in a
throwaway copy of the module (deployment.r2.mutants) and the same input no longer
rejected for that reason. The device here is the SOFTWARE reference of the chip
(vlsi/r3/host/r3_ref.py) -- SW-SYNTHETIC; silicon frames are verify_r3's job.
"""
from __future__ import annotations

import hashlib
import struct
import subprocess
from pathlib import Path

import pytest

from core.zerotrust import schr, schr_v2
from core.zerotrust.trust_state import TrustState
from deployment.r2 import mutants as MU
from vlsi.r3.host import r3_ref

REPO = Path(__file__).resolve().parents[2]
V2 = schr_v2.load_config_v2()


class HwDev:
    """An R3 device as the verifier sees it, keyed from a PUF response."""

    def __init__(self, rig, device_id: str, response: bytes = b"\x5a\xc3\x11"):
        self.rig = rig
        self.ref = r3_ref.RefDevice(device_id, response)
        rig.registry.enrol_hardware(
            device_id, r3_ref.fingerprint(response, device_id),
            {"schr_v2": self.ref.keys["schr_v2"], "r3_ctl": self.ref.keys["r3_ctl"]})
        self.cal = r3_ref.Calib(median=2800, mad=3, k1=8, w=16, n=4, q=3)
        self.config_digest = r3_ref.config_digest(b"\x42" * 32, self.cal)
        rig.store.register_config(device_id, self.config_digest.hex())
        rig.service.track(device_id)
        if not rig.trust.known(device_id):
            rig.trust.enroll(device_id, None)
        self.vectors = [r3_ref.schr_v2.round_features([200 + r + k for r in range(14)])
                        for k in range(4)]
        self.window_seq = 0

    @property
    def device_id(self) -> str:
        return self.ref.device_id

    def frame(self, **kw) -> bytes:
        nonce = kw.pop("nonce", None) or self.rig.service.challenge(self.device_id)
        self.window_seq += 1
        return self.ref.schr_frame(nonce, kw.pop("config_digest", self.config_digest),
                                   kw.pop("vectors", self.vectors),
                                   window_seq=kw.pop("window_seq", self.window_seq), **kw)

    def submit(self, authenticated: bool = False, **kw):
        return self.rig.service.submit(self.frame(**kw),
                                       self.device_id if authenticated else None)


@pytest.fixture
def hw(rig):
    return HwDev(rig, "a7-210292B578F2A")


def _ok(hw):
    res = hw.submit()
    assert res.accepted and res.reason == "accepted", res.reason
    return res


def _mutant_verifier(rig, points, tag, module=MU.SCHR):
    mut = MU.load_mutant(module, points, tag)
    return mut.SchrVerifier(rig.cfg, rig.registry, rig.store, clock=rig.clock)


# --------------------------------------------------------------------- spec
def test_v1_text_of_the_spec_is_byte_identical_and_v2_is_a_separate_section():
    """docs/schr.md at the R2 close (a4582c8) is a byte prefix of the file now."""
    then = subprocess.run(["git", "show", "a4582c8:docs/schr.md"], cwd=REPO,
                          capture_output=True, check=True).stdout.replace(b"\r\n", b"\n")
    now = (REPO / "docs/schr.md").read_bytes().replace(b"\r\n", b"\n")
    assert now.startswith(then) and len(now) > len(then)
    assert b"## Version 2 (A-R3-1)" in now[len(then):]
    assert b"calibration_id" not in now[len(then):].replace(
        b"no `calibration_id`", b"")          # v2 does not re-add it


def test_the_v2_schema_loads_and_matches_the_code():
    assert (V2.version, V2.m_vectors, V2.k_bins, V2.features_bytes) == (2, 4, 5, 80)
    assert V2.domain_fdig == b"ZTIOT-FDIG-v2" and V2.kdf_salt == b"ZTIOT-R2-KDF-v1"
    assert V2.labels["schr_v2"] == b"ztiot/schr-v2"
    assert V2.pin_emulated == {1} and V2.pin_hardware == {2}


def test_features_are_add_subtract_square_waves():
    x = list(range(14))
    b = schr_v2.round_features(x)
    assert b[0] == sum(x)
    assert b[1] == sum(v if r % 2 == 0 else -v for r, v in enumerate(x))
    assert b[4] == sum(x[:7]) - sum(x[7:])
    with pytest.raises(ValueError):
        schr_v2.round_features(x[:13])


def test_no_float_anywhere_in_v2(hw):
    rec = schr_v2.parse_v2(hw.rig.cfg, V2, hw.frame())
    assert all(isinstance(v, int) for vec in schr_v2.decode_features(V2, rec.stats_raw)
               for v in vec)
    src = (REPO / "core/zerotrust/schr_v2.py").read_text(encoding="utf-8")
    assert "float" not in src.split("def parse_v2")[1].split("def decode_features")[0]


def test_a_v2_frame_starts_with_its_version_and_a_v1_frame_never_can(rig, hw):
    f = hw.frame()
    assert f[0] == 2 and struct.unpack(">H", f[1:3])[0] == len(f) == 204 + len(hw.device_id)
    rd = rig.provision("x" * 32)                      # the LARGEST v1 frame
    assert rig.frame(rd)[0] in (0, 1)                 # 284 bytes -> 0x01


# ------------------------------------------------------- accept and negatives
def test_valid_v2_record_is_accepted(hw):
    _ok(hw)
    acc = hw.rig.verifier.latest(hw.device_id)
    assert acc.counter == hw.ref.counter


def test_bad_mac_paired_with_accept_good(hw):
    _ok(hw)
    f = bytearray(hw.frame()); f[-1] ^= 1
    assert hw.rig.service.submit(bytes(f)).reason == "bad_mac"
    g = bytearray(hw.frame()); g[40] ^= 1                         # payload, tag kept
    assert hw.rig.service.submit(bytes(g)).reason == "bad_mac"
    _ok(hw)


def test_replay_paired_with_accept_good(hw):
    f = hw.frame()
    assert hw.rig.service.submit(f).accepted
    assert hw.rig.service.submit(f).reason == "nonce_reused"
    _ok(hw)


def test_stale_and_foreign_nonce_paired_with_accept_good(rig, hw):
    n = rig.service.challenge(hw.device_id)
    rig.clock.advance(rig.cfg.nonce_ttl_s + 1)
    assert hw.submit(nonce=n).reason == "nonce_expired"
    assert hw.submit(nonce=bytes(16)).reason == "nonce_unknown"
    _ok(hw)


def test_rolled_back_and_equal_counter_paired_with_accept_good(hw):
    assert hw.submit(counter=10).accepted
    assert hw.submit(counter=9).reason == "counter_rollback"
    assert hw.submit(counter=10).reason == "counter_replay"
    assert hw.submit(counter=11).accepted


def test_unknown_device_paired_with_accept_good(rig, hw):
    ghost = r3_ref.RefDevice("ghost-r3", b"\x01\x02\x03")
    nonce = rig.nonces.issue("ghost-r3", "schr")
    f = ghost.schr_frame(nonce, hw.config_digest, hw.vectors, window_seq=1)
    assert rig.service.submit(f).reason == "unknown_device"
    _ok(hw)


def test_wrong_config_digest_paired_with_accept_good(hw):
    assert hw.submit(config_digest=b"\x5a" * 32).reason == "config_unregistered"
    _ok(hw)


def test_wrong_feature_digest_paired_with_accept_good(hw):
    assert hw.submit(feature_digest_override=b"\x11" * 32).reason == "feature_digest_mismatch"
    _ok(hw)


def test_feature_digest_is_recomputed_bit_exactly_from_the_integers(hw):
    """One LSB of one bin, MAC re-made by the device: the carried digest no longer
    matches the recompute."""
    good = hw.frame()
    rec = schr_v2.parse_v2(hw.rig.cfg, V2, good)
    assert rec.feature_digest == hashlib.sha256(b"ZTIOT-FDIG-v2" + rec.stats_raw).digest()
    vecs = [list(v) for v in hw.vectors]
    vecs[3][4] += 1
    stale_digest = schr_v2.feature_digest_v2(V2, schr_v2.features_bytes(hw.vectors))
    assert hw.submit(vectors=vecs, feature_digest_override=stale_digest).reason == \
        "feature_digest_mismatch"
    _ok(hw)


def test_missing_schr_degrades_then_quarantines_and_a_valid_one_keeps_it_trusted(rig, hw):
    _ok(hw)
    rig.clock.advance(rig.cfg.t_fresh_s - 0.5)
    _ok(hw)                                                      # accept-good resets the clock
    rig.clock.advance(rig.cfg.t_fresh_s + 0.1)
    assert (hw.device_id, "degraded") in rig.service.sweep()
    rig.clock.advance(rig.cfg.t_stale_s)
    assert (hw.device_id, "quarantined") in rig.service.sweep()
    assert rig.trust.state(hw.device_id) is TrustState.QUARANTINED


@pytest.mark.parametrize("mutate,reason", [
    (lambda f: f[:60], "truncated"),
    (lambda f: f[:-1], "length_mismatch"),
    (lambda f: f + b"\x00", "length_mismatch"),
    (lambda f: f[:1] + struct.pack(">H", len(f) + 1) + f[3:] + b"\x00", "length_mismatch"),
    (lambda f: f + b"\x00" * 400, "oversized"),
])
def test_truncated_and_extended_v2_frames(hw, mutate, reason):
    _ok(hw)
    res = hw.rig.service.submit(mutate(hw.frame()))
    assert not res.accepted and res.reason == reason
    _ok(hw)


# ---------------------------------------------------------- version separation
def test_v2_relabelled_v1_fails_and_v1_relabelled_v2_fails(rig, hw):
    _ok(hw)
    f = hw.frame()
    as_v1 = b"\x01" + f[1:]                      # dispatches to the v1 codec
    assert not rig.service.submit(as_v1).accepted
    rd = rig.provision("emu-1")
    g = rig.frame(rd)
    as_v2 = b"\x02" + g[1:]
    assert not rig.service.submit(as_v2).accepted
    assert rig.submit(rd).accepted                          # v1 accept-good, same run
    _ok(hw)


def test_v1_frame_from_a_v2_pinned_device_is_version_not_allowed_and_quarantines(rig, hw):
    _ok(hw)
    # a perfectly formed, correctly MAC'd v1 record naming the v2-pinned device: the
    # attacker holds the v1 domain and even uses the device's own schr_v2 key
    nonce = rig.service.challenge(hw.device_id)
    body = schr.encode_body(rig.cfg, device_id=hw.device_id, counter=999, nonce=nonce,
                            config_digest=hw.config_digest, window_seq=1,
                            stats=__import__("numpy").zeros((4, 8), "float32"))
    f = body + r3_ref.aes_cmac(hw.ref.keys["schr_v2"], schr.mac_message(rig.cfg, body))
    res = rig.service.submit(f)                             # unauthenticated: reject only
    assert res.reason == "version_not_allowed"
    assert rig.trust.state(hw.device_id) is TrustState.TRUSTED
    res = rig.service.submit(f, authenticated_device=hw.device_id)
    assert res.reason == "version_not_allowed"
    assert rig.trust.state(hw.device_id) is TrustState.QUARANTINED


def test_v2_frame_from_a_v1_pinned_emulated_device_is_refused(rig):
    rd = rig.provision("emu-2")
    assert rig.submit(rd).accepted                          # accept-good (v1)
    assert rig.registry.schr_versions("emu-2") == (1,)
    ref = r3_ref.RefDevice("emu-2", b"\x00\x00\x00")
    f = ref.schr_frame(rig.service.challenge("emu-2"), rd.config_digest,
                       [[0] * 5] * 4, window_seq=1)
    assert rig.service.submit(f).reason == "version_not_allowed"


def test_v1_regression_emulated_devices_still_pass_unchanged(rig):
    rd = rig.provision("emu-3")
    for _ in range(5):
        assert rig.submit(rd).accepted
    assert rig.registry.schr_versions("emu-3") == (1,)


def test_hardware_enrolment_refuses_an_r2_bundle_shape(rig):
    from core.zerotrust.puf_registry import EnrolmentRefused
    with pytest.raises(EnrolmentRefused):
        rig.registry.enrol_hardware("hw-bad", b"\x00" * 32, {"schr": b"\x00" * 32})


# ------------------------------------------------------------- mutation controls
def test_mutation_point_table_matches_the_source_exactly_once():
    for pid, (rel, old, _new) in MU.POINTS.items():
        src = (MU.REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert src.count(old) == 1, f"{pid}: {src.count(old)} matches in {rel}"


def test_mutation_mac_guard_disabled_accepts_a_forged_v2(rig, hw):
    f = bytearray(hw.frame()); f[-1] ^= 1
    assert rig.verifier.verify(bytes(f)).reason == "bad_mac"
    assert _mutant_verifier(rig, ["step3_mac"], "v2mac").verify(bytes(f)).accepted


def test_mutation_digest_guard_disabled_accepts_a_wrong_feature_digest(rig, hw):
    f = hw.frame(feature_digest_override=b"\x11" * 32)
    assert rig.verifier.verify(f).reason == "feature_digest_mismatch"
    assert _mutant_verifier(rig, ["step6_digest"], "v2dig").verify(f).accepted


def test_mutation_config_guard_disabled_accepts_a_wrong_config_digest(rig, hw):
    f = hw.frame(config_digest=b"\x5a" * 32)
    assert rig.verifier.verify(f).reason == "config_unregistered"
    assert _mutant_verifier(rig, ["step5_config"], "v2cfg").verify(f).accepted


def test_mutation_counter_guard_disabled_accepts_a_rollback(rig, hw):
    assert hw.submit(counter=10).accepted
    f = hw.frame(counter=9)
    m = _mutant_verifier(rig, ["step7_counter"], "v2ctr")
    real = rig.verifier.verify(f)
    assert real.reason == "counter_rollback"
    assert m.verify(hw.frame(counter=9)).accepted


def test_mutation_nonce_guard_disabled_accepts_a_stale_nonce(rig, hw):
    n = rig.service.challenge(hw.device_id)
    rig.clock.advance(rig.cfg.nonce_ttl_s + 1)
    f = hw.frame(nonce=n)
    assert rig.verifier.verify(f).reason == "nonce_expired"
    res = _mutant_verifier(rig, ["step4_nonce", "step4_nonce_in_lock", "step4_consume"],
                           "v2nonce").verify(f)
    assert res.accepted


def test_mutation_unknown_device_guard_disabled_falls_through(rig, hw):
    """Step 2's two guards (is_enrolled, and the pin lookup's NotEnrolled) disabled:
    the record is no longer REJECTED -- the verifier raises instead (recorded as the
    'crashes the verifier' outcome of the R2 mutation discipline)."""
    from core.zerotrust.puf_registry import NotEnrolled
    ghost = r3_ref.RefDevice("ghost-r3b", b"")
    f = ghost.schr_frame(bytes(16), hw.config_digest, hw.vectors, window_seq=1)
    assert rig.verifier.verify(f).reason == "unknown_device"
    _ok(hw)
    m = _mutant_verifier(rig, ["step2_enrolled", "step2_pin_not_enrolled"], "v2unk")
    with pytest.raises(NotEnrolled):
        m.verify(f)


def test_mutation_version_pin_disabled_lets_a_v1_frame_past_step_2(rig, hw):
    nonce = rig.service.challenge(hw.device_id)
    body = schr.encode_body(rig.cfg, device_id=hw.device_id, counter=999, nonce=nonce,
                            config_digest=hw.config_digest, window_seq=1,
                            stats=__import__("numpy").zeros((4, 8), "float32"))
    f = body + b"\x00" * 16
    assert rig.verifier.verify(f).reason == "version_not_allowed"
    res = _mutant_verifier(rig, ["step2_version_pin"], "v2pin").verify(f)
    # past the pin, the v1 key ('schr') does not exist for a hardware device
    assert res.reason == "unknown_device"


def test_mutation_v2_dispatch_disabled_rejects_every_v2_frame(rig, hw):
    """Paired the other way: the dispatcher is what lets a GOOD v2 frame in."""
    f = hw.frame()
    m = _mutant_verifier(rig, ["v2_dispatch"], "v2disp")
    assert not m.verify(f).accepted
    assert rig.verifier.verify(f).accepted


@pytest.mark.parametrize("points,mutate,reason", [
    (["v2_parse_exact_size", "v2_parse_length"], lambda f: f + b"\x00", "length_mismatch"),
    (["v2_parse_min_frame"], lambda f: f[:60], "truncated"),
])
def test_mutation_v2_parse_guards(rig, hw, monkeypatch, points, mutate, reason):
    bad = mutate(hw.frame())
    assert rig.verifier.verify(bad).reason == reason
    mut = MU.load_mutant(MU.SCHR_V2, points, "v2p" + points[0][-4:])
    monkeypatch.setattr(schr, "schr_v2", mut)
    res = rig.verifier.verify(bad)
    assert res.reason != reason                # no longer rejected FOR THAT reason


def test_destroy_touches_exactly_the_enrolled_key_kinds(rig, hw, monkeypatch):
    """REVOKED-path cost guard: destroy() looks up only the labels the device was enrolled
    with (a blind lookup of absent labels put ~70 ms on R1's REVOKED p99, found at 58948f6)."""
    rd = rig.provision("emu-destroy")
    looked: list[str] = []
    real = rig.hsm.find_key
    monkeypatch.setattr(rig.hsm, "find_key", lambda label: (looked.append(label), real(label))[1])
    assert rig.registry.destroy(hw.device_id) == 2
    assert sorted(looked) == sorted([f"ztiot-schr-v2:{hw.device_id}", f"ztiot-r3-ctl:{hw.device_id}"])
    looked.clear()
    assert rig.registry.destroy("emu-destroy") == 3
    assert len(looked) == 3 and all(l.endswith(":emu-destroy") for l in looked)
