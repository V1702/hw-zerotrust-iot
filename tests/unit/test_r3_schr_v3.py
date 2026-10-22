"""R3 / A-R3-2: SCHR wire version 3 (per-op values ENCRYPTED) on the ONE verifier path.

The full v2 negative set re-run on v3, plus the v3 negatives: ciphertext bit-flip, IV/nonce
reuse, enc/mac key swap, v3 frame relabelled v2. Every negative is paired with an
accept-good in the same test, and every guard has a mutation control (deployment.r2.mutants:
the guard disabled in a throwaway copy, the same input no longer rejected FOR THAT REASON).
The device is the SOFTWARE reference of the chip (r3_ref) -- SW-SYNTHETIC.
"""
from __future__ import annotations

import hashlib
import struct
import subprocess
from pathlib import Path

import pytest

from core.hsm.hsm_interface import HSMOperationError
from core.zerotrust import schr, schr_v2, schr_v3
from core.zerotrust.puf_registry import EnrolmentRefused
from core.zerotrust.trust_state import TrustState
from deployment.r2 import mutants as MU
from vlsi.r3.host import r3_ref

REPO = Path(__file__).resolve().parents[2]
V3 = schr_v3.load_config_v3()
KINDS = ("schr_v3_mac", "schr_v3_enc", "r3_ctl")


class HwDev3:
    """An R3 v3 device as the verifier sees it, keyed from a PUF response."""

    def __init__(self, rig, device_id: str, response: bytes = b"\x5a\xc3\x11"):
        self.rig = rig
        self.ref = r3_ref.RefDevice(device_id, response)
        rig.registry.enrol_hardware(device_id, r3_ref.fingerprint(response, device_id),
                                    {k: self.ref.keys[k] for k in KINDS})
        self.cal = r3_ref.Calib(median=4625, mad=1, k1=10, w=16, n=4, q=3)
        self.config_digest = r3_ref.config_digest(b"\x42" * 32, self.cal)
        rig.store.register_config(device_id, self.config_digest.hex())
        rig.service.track(device_id)
        if not rig.trust.known(device_id):
            rig.trust.enroll(device_id, None)
        self.vectors = [r3_ref.schr_v2.round_features([330 + r + k for r in range(14)])
                        for k in range(4)]
        self.window_seq = 0

    @property
    def device_id(self) -> str:
        return self.ref.device_id

    def frame(self, **kw) -> bytes:
        nonce = kw.pop("nonce", None) or self.rig.service.challenge(self.device_id)
        self.window_seq += 1
        return self.ref.schr_frame_v3(nonce, kw.pop("config_digest", self.config_digest),
                                      kw.pop("vectors", self.vectors),
                                      window_seq=kw.pop("window_seq", self.window_seq), **kw)

    def submit(self, authenticated: bool = False, **kw):
        return self.rig.service.submit(self.frame(**kw),
                                       self.device_id if authenticated else None)


@pytest.fixture
def hw(rig):
    return HwDev3(rig, "a7-210292B578F2A")


def _ok(hw):
    res = hw.submit()
    assert res.accepted and res.reason == "accepted", res.reason
    return res


def _mutant_verifier(rig, points, tag, module=MU.SCHR):
    mut = MU.load_mutant(module, points, tag)
    return mut.SchrVerifier(rig.cfg, rig.registry, rig.store, clock=rig.clock)


def _spy_keystream(rig, monkeypatch) -> list:
    calls: list = []
    real = rig.registry.keystream
    monkeypatch.setattr(rig.registry, "keystream", lambda *a: (calls.append(a), real(*a))[1])
    return calls


# --------------------------------------------------------------------- spec + format
def test_v1_and_v2_text_of_the_spec_are_frozen_and_v3_is_a_new_section():
    then = subprocess.run(["git", "show", "56baca4:docs/schr.md"], cwd=REPO,
                          capture_output=True, check=True).stdout.replace(b"\r\n", b"\n")
    now = (REPO / "docs/schr.md").read_bytes().replace(b"\r\n", b"\n")
    assert now.startswith(then) and b"## Version 3 (A-R3-2)" in now[len(then):]


def test_the_v3_schema_loads_and_keys_are_separate(hw):
    assert (V3.version, V3.enc_bytes, V3.ctr_blocks) == (3, 114, 8)
    assert V3.labels["schr_v3_enc"] == b"ztiot/schr-v3-enc" and V3.labels["schr_v3_mac"] == b"ztiot/schr-v3-mac"
    assert V3.pin_hardware == {3}
    k = hw.ref.keys
    assert len({k["schr_v3_enc"], k["schr_v3_mac"], k["schr_v2"], k["r3_ctl"], k["r3_aes"]}) == 5
    assert hw.rig.registry.schr_versions(hw.device_id) == (3,)


def test_frame_layout_header_clear_values_encrypted_mac_over_everything(hw):
    f = hw.frame(detection_state=1, severity=2)
    n = len(hw.device_id)
    assert f[0] == 3 and struct.unpack(">H", f[1:3])[0] == len(f) == 204 + n
    off = 4 + n
    nonce = f[off + 8:off + 24]
    ct = f[off + 8 + 16 + 32 + 10:][:114]
    pt = schr_v3.plaintext(V3, hw.vectors, detection_state=1, severity=2)
    assert ct != pt and schr_v2.features_bytes(hw.vectors) not in f       # no clear feature bytes
    ks = schr_v3.aes_ecb(hw.ref.keys["schr_v3_enc"], schr_v3.counter_blocks(nonce, hw.ref.counter))
    assert schr_v3.xor(ct, ks) == pt                                       # AES-CTR under the ENC key
    assert f[-16:] == r3_ref.aes_cmac(hw.ref.keys["schr_v3_mac"], f[:-16])  # CMAC over all, MAC key


def test_counter_block_is_nonce_counter_block_index(hw):
    nonce = bytes(range(16))
    blocks = schr_v3.counter_blocks(nonce, (7 << 32) | 0x01020304)
    assert len(blocks) == 128 and len({blocks[i:i + 16] for i in range(0, 128, 16)}) == 8
    assert blocks[16:32] == nonce[:11] + bytes([1, 2, 3, 4, 1])


# ------------------------------------------------------------ IV uniqueness (device side)
def test_same_nonce_and_counter_is_refused_before_any_encryption(hw):
    n = hw.rig.service.challenge(hw.device_id)
    hw.frame(nonce=n, counter=5)
    before = hw.ref.encryptions
    with pytest.raises(r3_ref.IvReuseRefused):
        hw.frame(nonce=n, counter=5)
    assert hw.ref.encryptions == before                 # no keystream was made
    with pytest.raises(r3_ref.IvReuseRefused):          # the counter's 32 IV bits wrap: same block
        hw.frame(nonce=n, counter=5 + (1 << 32))
    assert hw.ref.encryptions == before
    _ok(hw)                                             # accept-good: a fresh nonce


# ------------------------------------------------------- accept and the v2 negative set
def test_valid_v3_record_is_accepted_and_decrypted(hw):
    res = _ok(hw)
    assert res.record.stats_raw == schr_v2.features_bytes(hw.vectors)
    assert hw.rig.verifier.latest(hw.device_id).counter == hw.ref.counter


def test_bad_mac_paired_with_accept_good_and_nothing_decrypted(hw, monkeypatch):
    calls = _spy_keystream(hw.rig, monkeypatch)
    _ok(hw)
    assert len(calls) == 1
    f = bytearray(hw.frame()); f[-1] ^= 1
    assert hw.rig.service.submit(bytes(f)).reason == "bad_mac"
    assert len(calls) == 1                              # no decryption before the MAC verifies
    _ok(hw)


def test_ciphertext_bit_flip_is_bad_mac_paired_with_accept_good(hw, monkeypatch):
    calls = _spy_keystream(hw.rig, monkeypatch)
    f = bytearray(hw.frame())
    f[4 + len(hw.device_id) + 8 + 16 + 32 + 10 + 3] ^= 0x01         # inside the ciphertext
    assert hw.rig.service.submit(bytes(f)).reason == "bad_mac" and calls == []
    _ok(hw)


def test_replay_and_iv_nonce_reuse_paired_with_accept_good(hw):
    f = hw.frame()
    assert hw.rig.service.submit(f).accepted
    assert hw.rig.service.submit(f).reason == "nonce_reused"
    # the device made a NEW record under the SAME nonce (a later counter): the verifier refuses
    # the reused nonce before decrypting
    rec = schr_v3.parse_v3(hw.rig.cfg, V3, f)
    g = hw.frame(nonce=rec.nonce)
    assert hw.rig.service.submit(g).reason == "nonce_reused"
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
    f = ghost.schr_frame_v3(rig.nonces.issue("ghost-r3", "schr"), hw.config_digest, hw.vectors,
                            window_seq=1)
    assert rig.service.submit(f).reason == "unknown_device"
    _ok(hw)


def test_wrong_config_digest_paired_with_accept_good(hw, monkeypatch):
    calls = _spy_keystream(hw.rig, monkeypatch)
    assert hw.submit(config_digest=b"\x5a" * 32).reason == "config_unregistered"
    assert calls == []                                   # config digest is checked BEFORE decrypt
    _ok(hw)


def test_wrong_feature_digest_paired_with_accept_good(hw):
    assert hw.submit(feature_digest_override=b"\x11" * 32).reason == "feature_digest_mismatch"
    _ok(hw)


def test_feature_digest_is_recomputed_bit_exactly_from_the_decrypted_integers(hw):
    vecs = [list(v) for v in hw.vectors]
    vecs[3][4] += 1
    stale = schr_v2.feature_digest_v2(V3.v2, schr_v2.features_bytes(hw.vectors))
    assert hw.submit(vectors=vecs, feature_digest_override=stale).reason == "feature_digest_mismatch"
    _ok(hw)


def test_bad_enum_inside_the_ciphertext_paired_with_accept_good(hw):
    assert hw.submit(detection_state=9).reason == "bad_enum"
    _ok(hw)


def test_missing_schr_degrades_then_quarantines_and_a_valid_one_keeps_it_trusted(rig, hw):
    _ok(hw)
    rig.clock.advance(rig.cfg.t_fresh_s - 0.5)
    _ok(hw)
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
def test_truncated_and_extended_v3_frames(hw, mutate, reason):
    _ok(hw)
    res = hw.rig.service.submit(mutate(hw.frame()))
    assert not res.accepted and res.reason == reason
    _ok(hw)


# ---------------------------------------------------------------- keys and versions
def test_enc_mac_key_swap_is_bad_mac_paired_with_accept_good(hw, monkeypatch):
    calls = _spy_keystream(hw.rig, monkeypatch)
    assert hw.submit(swap_keys=True).reason == "bad_mac" and calls == []
    _ok(hw)


def test_the_token_refuses_to_use_one_key_for_both(rig, hw):
    reg, hsm = rig.registry, rig.hsm
    enc = hsm.find_key(f"ztiot-schr-v3-enc:{hw.device_id}")
    mac = hsm.find_key(f"ztiot-schr-v3-mac:{hw.device_id}")
    with pytest.raises(HSMOperationError):
        hsm.cmac(enc, b"x")                               # the CTR key cannot MAC
    with pytest.raises(HSMOperationError):
        hsm.ctr_keystream(mac, bytes(16))                 # the MAC key cannot make keystream
    assert len(reg.keystream(hw.device_id, "schr_v3_enc", bytes(16))) == 16   # accept-good


def test_hardware_enrolment_refuses_identical_v3_keys_and_mixed_sets(rig):
    with pytest.raises(EnrolmentRefused):
        rig.registry.enrol_hardware("hw-same", b"\x00" * 32, {k: b"\x07" * 32 for k in KINDS})
    with pytest.raises(EnrolmentRefused):
        rig.registry.enrol_hardware("hw-mix", b"\x00" * 32,
                                    {"schr_v2": b"\x01" * 32, "schr_v3_enc": b"\x02" * 32, "r3_ctl": b"\x03" * 32})


def test_v3_relabelled_v2_and_v2_relabelled_v3_fail(rig, hw):
    _ok(hw)
    f = hw.frame()
    as_v2 = b"\x02" + f[1:]          # same length; the v2 codec meets the ciphertext as fields
    assert not rig.service.submit(as_v2).accepted
    from tests.unit.test_r3_schr_v2 import HwDev
    v2dev = HwDev(rig, "a7-v2-device")
    g = v2dev.frame()
    as_v3 = b"\x03" + g[1:]
    assert not rig.service.submit(as_v3).accepted
    assert v2dev.submit().accepted                        # v2 accept-good, same run
    _ok(hw)


def test_v2_frame_from_a_v3_pinned_device_is_version_not_allowed_and_quarantines(rig, hw):
    _ok(hw)
    nonce = rig.service.challenge(hw.device_id)
    body = schr_v2.encode_body_v2(schr_v2.load_config_v2(), device_id=hw.device_id, counter=999,
                                  nonce=nonce, config_digest=hw.config_digest, window_seq=1,
                                  vectors=hw.vectors)
    f = body + r3_ref.aes_cmac(hw.ref.keys["schr_v3_mac"], body)
    assert rig.service.submit(f).reason == "version_not_allowed"
    assert rig.trust.state(hw.device_id) is TrustState.TRUSTED
    assert rig.service.submit(f, authenticated_device=hw.device_id).reason == "version_not_allowed"
    assert rig.trust.state(hw.device_id) is TrustState.QUARANTINED


def test_v1_and_v2_pinning_unchanged(rig):
    rd = rig.provision("emu-v3reg")
    assert rig.submit(rd).accepted and rig.registry.schr_versions("emu-v3reg") == (1,)
    from tests.unit.test_r3_schr_v2 import HwDev
    assert rig.registry.schr_versions(HwDev(rig, "a7-v2-pin").device_id) == (2,)


# ------------------------------------------------------------- mutation controls
def test_mutation_point_table_matches_the_source_exactly_once():
    for pid, (rel, old, _new) in MU.POINTS.items():
        src = (MU.REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert src.count(old) == 1, f"{pid}: {src.count(old)} matches in {rel}"


def test_mutation_mac_guard_disabled_lets_a_ciphertext_flip_past_the_mac(rig, hw):
    f = bytearray(hw.frame())
    f[4 + len(hw.device_id) + 8 + 16 + 32 + 10 + 3] ^= 0x01
    assert rig.verifier.verify(bytes(f)).reason == "bad_mac"
    res = _mutant_verifier(rig, ["step3_mac"], "v3mac").verify(bytes(f))
    assert res.reason != "bad_mac"                        # falls through: decrypts garbage


def test_mutation_mac_guard_disabled_lets_a_key_swap_past_the_mac(rig, hw):
    f = hw.frame(swap_keys=True)
    assert rig.verifier.verify(f).reason == "bad_mac"
    assert _mutant_verifier(rig, ["step3_mac"], "v3swap").verify(f).reason != "bad_mac"


def test_mutation_mac_with_the_enc_key_is_stopped_by_the_token(rig, hw):
    """Control of the key separation itself: a verifier that MACs with the DECRYPTION key
    does not get a tag -- the token refuses a CTR key for CMAC (fails closed)."""
    f = hw.frame()
    assert rig.verifier.verify(f).accepted
    res = _mutant_verifier(rig, ["v3_mac_with_enc_key"], "v3enc").verify(hw.frame())
    assert res.reason == "hsm_unavailable"


def test_mutation_registry_ctr_kind_guard_disabled_still_refused_by_the_token(rig, hw):
    from core.zerotrust.puf_registry import NotEnrolled
    with pytest.raises(NotEnrolled):                                  # real: the registry refuses
        rig.registry.keystream(hw.device_id, "schr_v3_mac", bytes(16))
    mut = MU.load_mutant(MU.REGISTRY, ["registry_ctr_kind"], "v3reg")
    reg = mut.PufRegistry(rig.hsm, rig.store, rig.nonces)
    with pytest.raises(HSMOperationError):                            # mutant: the token still does
        reg.keystream(hw.device_id, "schr_v3_mac", bytes(16))


def test_mutation_nonce_guard_disabled_accepts_a_reused_nonce(rig, hw):
    f = hw.frame()
    assert rig.verifier.verify(f).accepted
    g = hw.frame(nonce=schr_v3.parse_v3(rig.cfg, V3, f).nonce)
    assert rig.verifier.verify(g).reason == "nonce_reused"
    res = _mutant_verifier(rig, ["step4_nonce", "step4_nonce_in_lock", "step4_consume"],
                           "v3nonce").verify(g)
    assert res.accepted


def test_mutation_digest_guard_disabled_accepts_a_wrong_feature_digest(rig, hw):
    f = hw.frame(feature_digest_override=b"\x11" * 32)
    assert rig.verifier.verify(f).reason == "feature_digest_mismatch"
    assert _mutant_verifier(rig, ["step6_digest"], "v3dig").verify(f).accepted


def test_mutation_config_guard_disabled_accepts_a_wrong_config_digest(rig, hw):
    f = hw.frame(config_digest=b"\x5a" * 32)
    assert rig.verifier.verify(f).reason == "config_unregistered"
    assert _mutant_verifier(rig, ["step5_config"], "v3cfg").verify(f).accepted


def test_mutation_counter_guard_disabled_accepts_a_rollback(rig, hw):
    assert hw.submit(counter=10).accepted
    assert rig.verifier.verify(hw.frame(counter=9)).reason == "counter_rollback"
    assert _mutant_verifier(rig, ["step7_counter"], "v3ctr").verify(hw.frame(counter=8)).accepted


def test_mutation_enum_guard_disabled_accepts_a_bad_enum(rig, hw):
    f = hw.frame(detection_state=9)
    assert rig.verifier.verify(f).reason == "bad_enum"
    assert _mutant_verifier(rig, ["v3_enum_after_decrypt"], "v3enum").verify(f).accepted


def test_mutation_version_pin_disabled_lets_a_v2_frame_past_step_2(rig, hw):
    body = schr_v2.encode_body_v2(schr_v2.load_config_v2(), device_id=hw.device_id, counter=999,
                                  nonce=rig.service.challenge(hw.device_id),
                                  config_digest=hw.config_digest, window_seq=1, vectors=hw.vectors)
    f = body + bytes(16)
    assert rig.verifier.verify(f).reason == "version_not_allowed"
    res = _mutant_verifier(rig, ["step2_version_pin"], "v3pin").verify(f)
    assert res.reason == "unknown_device"                 # a v3 device holds no v2 key


def test_mutation_v3_dispatch_disabled_rejects_every_v3_frame(rig, hw):
    f = hw.frame()
    assert not _mutant_verifier(rig, ["v3_dispatch"], "v3disp").verify(f).accepted
    assert rig.verifier.verify(f).accepted


@pytest.mark.parametrize("points,mutate,reason", [
    (["v3_parse_exact_size", "v3_parse_length"], lambda f: f + b"\x00", "length_mismatch"),
    (["v3_parse_min_frame"], lambda f: f[:60], "truncated"),
    (["v3_parse_max_frame", "v3_parse_length", "v3_parse_exact_size"], lambda f: f + b"\x00" * 400, "oversized"),
])
def test_mutation_v3_parse_guards(rig, hw, monkeypatch, points, mutate, reason):
    bad = mutate(hw.frame())
    assert rig.verifier.verify(bad).reason == reason
    mut = MU.load_mutant(MU.SCHR_V3, points, "v3p" + points[0][-4:])
    monkeypatch.setattr(schr, "schr_v3", mut)
    assert rig.verifier.verify(bad).reason != reason
