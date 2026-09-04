"""The audit-reproduction battery: pin the properties that make it evidence.

The external audit of 2026-09-05 asserted nine findings with no benign arm and
no stated amplitude. ``audit_g6_reproduction`` answers it by measurement, and
these tests pin the three things that make that answer worth more than the
assertion it replaces:

* **the cipher is real** -- the physical-DPA arm claims to leak AES-128 round
  Hamming distances, so the AES implementation is checked against the FIPS-197
  vector. A leakage model built on a broken cipher would look identical to one
  built on a working one, and would refute nothing;
* **every arm carries a benign expectation**, including two arms that a correct
  detector must NOT flag. A battery that can only be failed and never falsely
  passed is not a measurement;
* **the import direction holds** -- eval imports training, never the reverse,
  so an eval vector cannot leak into a training distribution and quietly become
  in-distribution. That is the discipline held since V5_SPECIFICITY_PLAN 3.2,
  and it is exactly what makes these vectors admissible as "unseen".

No test here loads the model. Scoring is the harness's job and takes minutes;
these are the contract.
"""
import numpy as np
import pytest

from models.robustness import audit_g6_reproduction as A


# --------------------------------------------------------------------------- #
# The cipher, unfaked
# --------------------------------------------------------------------------- #
def test_aes128_matches_the_fips197_vector():
    """If this fails, every number in the physical-DPA arm is meaningless."""
    plain = bytes.fromhex("00112233445566778899aabbccddeeff")
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    ciphertext = bytes(A._aes_round_states(plain, key)[-1])
    assert ciphertext.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"


def test_there_are_eleven_round_states_and_they_all_differ():
    """Round 0 is the initial AddRoundKey; 1..10 are the cipher rounds."""
    states = A._aes_round_states(bytes(range(16)), bytes(range(16)))
    assert len(states) == 11
    assert all(len(s) == 16 for s in states)
    assert all(0 <= b <= 255 for s in states for b in s)
    # a state that repeated would mean a round did nothing
    assert len({tuple(s) for s in states}) == 11


def test_the_hamming_distances_are_cipher_like_not_uniform():
    """~64 of 128 bits flip per AES round. This is the leakage VARIABLE, and it
    is the whole difference from ``gen_dpa``, which draws it uniformly."""
    hd = A._hamming_distance_profile(np.random.default_rng(0), 64)
    assert hd.shape == (64, 10)
    assert hd.min() >= 0 and hd.max() <= 128
    assert 55.0 < float(hd.mean()) < 73.0, float(hd.mean())


# --------------------------------------------------------------------------- #
# The battery's shape: it must be falsifiable in both directions
# --------------------------------------------------------------------------- #
def test_the_battery_has_at_least_two_arms_a_correct_detector_must_not_flag():
    """Without these the report could only ever accuse, never exonerate."""
    benign = [n for n, (_, expect, _) in A.VECTORS.items() if not expect]
    assert "benign_plain" in benign
    assert "peripheral_bus" in benign, (
        "the peripheral-bus arm measures a FALSE-ALARM rate; labelling it an "
        "attack would invert the finding")
    assert len(benign) >= 2


def test_every_arm_declares_an_expectation_and_a_note():
    for name, (gen, expect, note) in A.VECTORS.items():
        assert callable(gen), name
        assert isinstance(expect, bool), name
        assert note.strip(), name


def test_the_amplitude_reference_is_the_trained_generators_own_peak():
    """``amp=1.0`` must mean "the scale ``gen_dpa`` itself deposits", or the
    sweep cannot separate a blind spot from a weak signal. ``gen_dpa`` uses
    ``0.15 * HW`` with ``HW`` in 0..8."""
    assert A.GEN_DPA_PEAK == pytest.approx(0.15 * 8)
    assert 1.0 in A.AMPLITUDES
    assert min(A.AMPLITUDES) < 1.0 < max(A.AMPLITUDES), (
        "the sweep must bracket the trained scale on both sides")


def test_the_consensus_rung_matches_the_deployed_flag():
    """Scoring at a rung the gateway does not use would not be a reproduction."""
    assert (A.CONSENSUS_WINDOW, A.CONSENSUS_THRESHOLD) == (10, 3)


# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", sorted(A.VECTORS))
def test_each_generator_returns_a_finite_batch_of_the_right_shape(name):
    gen = A.VECTORS[name][0]
    out = gen(6, 512, np.random.default_rng(3), 1.0)
    assert out.shape == (6, 512), name
    assert np.isfinite(out).all(), name


@pytest.mark.parametrize("name", [n for n in sorted(A.VECTORS)
                                  if n != "benign_plain"])
def test_amplitude_actually_scales_the_deposited_vector(name):
    """A sweep whose knob does nothing would silently prove nothing."""
    gen = A.VECTORS[name][0]
    weak = gen(24, 1024, np.random.default_rng(9), 0.25)
    loud = gen(24, 1024, np.random.default_rng(9), 2.0)
    assert loud.std() > weak.std() * 1.2, name


def test_benign_plain_ignores_amplitude_because_it_is_the_control():
    a = A.gen_benign_plain(16, 512, np.random.default_rng(1), 0.0)
    b = A.gen_benign_plain(16, 512, np.random.default_rng(1), 5.0)
    assert np.array_equal(a, b), "the control must not have a knob"


def test_microspikes_stay_narrow_and_high_crest():
    """NOV-2's whole claim is sub-energy but high crest. If the generator made
    wide pulses it would be testing ``gen_fault`` instead."""
    raw = A.gen_bram_microspike(32, 2000, np.random.default_rng(4), 1.0)
    base = A.gen_benign_plain(32, 2000, np.random.default_rng(4))
    crest_raw = np.abs(raw).max(1) / np.sqrt((raw ** 2).mean(1))
    crest_base = np.abs(base).max(1) / np.sqrt((base ** 2).mean(1))
    assert crest_raw.mean() > crest_base.mean() * 1.5


def test_cdcd_sits_inside_the_ben_bursts_parameter_box():
    """The load-bearing claim of section 3 of AUDIT_G6_RESPONSE.md: NOV-1 is a
    BENIGN TRAINING FAMILY. ``ben_bursts`` draws period 20..120 and duty
    0.3..0.7, and this vector is period 64 at duty 0.30..0.40. If either range
    ever moves, the label-collision finding must be re-derived, not assumed."""
    import inspect

    from models.training_v2 import data as D
    src = inspect.getsource(D.ben_bursts)
    assert "rng.integers(20, 121)" in src, (
        "ben_bursts period range moved; re-derive the NOV-1 collision")
    assert "rng.uniform(0.3, 0.7)" in src, (
        "ben_bursts duty range moved; re-derive the NOV-1 collision")
    cdcd = inspect.getsource(A.gen_cdcd_duty)
    assert "period = 64.0" in cdcd
    assert "0.30, 0.40" in cdcd


# --------------------------------------------------------------------------- #
# Import direction
# --------------------------------------------------------------------------- #
def test_the_training_package_never_imports_this_eval_module():
    """Eval -> training only. The reverse would make these vectors
    in-distribution and destroy their standing as unseen."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    for sub in ("models/training_v2", "models/training_data"):
        for py in (root / sub).rglob("*.py"):
            text = py.read_text(encoding="utf-8", errors="ignore")
            assert "audit_g6_reproduction" not in text, py
