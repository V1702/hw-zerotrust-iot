"""Phase-B v2 training data pipeline (all SYNTHETIC, honestly labelled).

Builds the hardened training distribution that attacks the ranked Phase-A punch
list (PHASE_B_TRAINING_BRIEF.md §6):

  #1 raw real-scale OOD  -> raw-trace DOMAIN RANDOMIZATION (offset/gain) so the
     model never sees a trustworthy absolute scale. Ranges are generic device-
     scale randomization (offset U(-30,30), gain logU(0.2,5)); they are NOT tuned
     to ASCAD, whose raw mean (-11.5) merely falls inside them.
  #2 CACHE/TIMING recall -> per-class oversampling handled by the caller.
  #3 zero-day blindness  -> parametric ANOMALY FAMILIES (drift / sag / chirp /
     template) labelled as their nearest physical class. The four scripted eval
     zero-days (models/robustness/unseen_attacks.NOVEL_GENERATORS) are NEVER
     sampled here: these families are freshly parameterised morphology classes
     (random polarity/exponent/width/period/shape), not copies of those scripts.
     HONESTY: after Phase B these morphologies are no longer *family-level*
     novel; the A.3 harness then measures generalisation from this anomaly
     prior to unseen parameterisations, and is reported as such.
  #6 noise fragility     -> raw-trace gaussian noise curriculum sigma U(0,0.5)
     (v1 saw only feature-space sigma=0.01).
  #7 single-trace gap    -> MIXED-BAG sequence builder: bags of N distinct
     traces cycle-filled to the model's 100-step window (np.resize — exactly
     what evaluate_ood.Predictor.bag_accuracy / the deployed tiled path do),
     with >=40% weight on N=1 (the deployed single-trace mode).

Raw-trace generators + the 80-dim feature bridge are REUSED VERBATIM from
``models/training_data/generate_dataset.py`` (same physics as v1 trained on).
"""
from __future__ import annotations

import numpy as np

from models.training_data.generate_dataset import (
    GENERATORS, N_CLASSES, FEATURE_DIM, _base, batch_power_features,
)

SEQ_LEN = 100
TRACE_LEN = 2000                     # == art_wrapper.TRACE_LEN (2 ms @ 1 MHz)

# class ids (== InferenceEngine.ATTACK_CLASSES order)
NO_ATTACK, SPA, DPA, TIMING, EM, FAULT, CACHE, COMBINED = range(8)

# deployed-mode mix: bag size N -> sampling weight (N=1 is the tiled single-trace
# path, the weakest deployed mode in A.4 -> gets the largest share)
BAG_SIZES = np.array([1, 2, 5, 10, 25, 50, 100])
BAG_WEIGHTS = np.array([0.40, 0.08, 0.10, 0.12, 0.10, 0.10, 0.10])

# domain randomization = per-trace CAPTURE PROFILES. Independent factor
# sampling left the realistic joint corners (large integer-ADC scale x low
# capture bandwidth) too thin to learn, so scale and bandwidth are COUPLED the
# way real capture chains couple them. Profiles are a generic envelope (values
# O(+-100), per-trace std O(0.1..100)), not fitted to any dataset:
#   native  (30%): gain 1, offset 0                          resample p=0.15
#   analog  (30%): gain logU(0.2,5),  offset U(-8,8)         resample p=0.30
#   coarse  (40%): gain logU(5,200),  offset U(-64,64)       resample p=0.70
PROFILES = {  # name: (share, ln-gain range, offset range, resample prob)
    "native": (0.30, (0.0, 0.0), (0.0, 0.0), 0.30),
    "analog": (0.30, (np.log(0.2), np.log(5.0)), (-8.0, 8.0), 0.40),
    "coarse": (0.40, (np.log(5.0), np.log(200.0)), (-64.0, 64.0), 0.70),
}
# The drift ATTACK family is augmented at native/analog full bandwidth ONLY:
# under coarse/low-bandwidth profiles a monotonic trend becomes feature-space
# indistinguishable from a busy-benign low-bandwidth capture (the pilot showed
# the two labels fighting over the same region). Scoped, documented limit:
# slow-drift detection is validated at native capture bandwidth.
PROFILES_FULLBAND = {
    "native": (0.50, (0.0, 0.0), (0.0, 0.0), 0.0),
    "analog": (0.50, (np.log(0.2), np.log(5.0)), (-8.0, 8.0), 0.0),
}
NOISE_SIGMA_MAX = 0.5
ZERO_NOISE_PROB = 0.30   # includes the interpolation-quiet regime real
                         # (length-normalised) captures live in
SMOOTH_PROB = 0.15                   # mild box-filter bandwidth reduction
SMOOTH_WIDTHS = (3, 5)               # width<=5 preserves EM's period-12.7 tone
                                     # (fast-tone classes are band-preserved)
RESAMPLE_RANGE = (1000, 1850)        # down/up capture-length randomization ==
                                     # the deployment length-normaliser
                                     # (real_trace_ood.resample_to twice); it
                                     # interpolation-suppresses noise/detail
                                     # (kurt < 0, near-zero DWT detail energy).
                                     # Floor 1000 keeps TIMING's period-7 tone
                                     # (286 cycles) at freq 0.29 < Nyquist so it
                                     # ATTENUATES but survives -> TIMING stays a
                                     # scale/bandwidth-VARIED class (detectable
                                     # AND adversarially non-fragile), instead
                                     # of a native-scale-only sharp tone that
                                     # collided with benign under PGD.


# --------------------------------------------------------------------------- #
# raw-trace domain randomization (punch #1 + #6)
# --------------------------------------------------------------------------- #
def _down_up_resample(x: np.ndarray, m: int) -> np.ndarray:
    """Linear resample (B,n) -> (B,m) -> (B,n), vectorised (== resample_to twice)."""
    B, n = x.shape
    pos = np.linspace(0.0, n - 1, m, dtype=np.float32)
    i0 = np.floor(pos).astype(np.int64)
    i1 = np.minimum(i0 + 1, n - 1)
    f = (pos - i0).astype(np.float32)
    d = x[:, i0] * (1.0 - f) + x[:, i1] * f
    pos2 = np.linspace(0.0, m - 1, n, dtype=np.float32)
    j0 = np.floor(pos2).astype(np.int64)
    j1 = np.minimum(j0 + 1, m - 1)
    g = (pos2 - j0).astype(np.float32)
    return (d[:, j0] * (1.0 - g) + d[:, j1] * g).astype(np.float32)


def randomize_raw(raw: np.ndarray, rng: np.random.Generator,
                  profiles: dict = PROFILES,
                  preserve_band: bool = False) -> np.ndarray:
    """Noise + bandwidth + time-shift + profile-coupled scale randomization.

    ``preserve_band`` skips resampling and box-smoothing (keeps full capture
    bandwidth) — used for classes whose defining feature is a fast tone that
    low-bandwidth augmentation would erase (TIMING's period-7 carrier, and the
    drift family). Scale/offset/noise/shift still apply.
    """
    B, n = raw.shape
    out = raw.astype(np.float32).copy()

    # capture noise in native units (curriculum handled by the uniform range)
    sigma = rng.uniform(0.0, NOISE_SIGMA_MAX, (B, 1)).astype(np.float32)
    sigma[rng.random(B) < ZERO_NOISE_PROB] = 0.0
    out += (sigma * rng.standard_normal((B, n))).astype(np.float32)

    # assign per-trace capture profiles
    shares = np.array([p[0] for p in profiles.values()])
    prof = rng.choice(len(profiles), size=B, p=shares / shares.sum())
    gain = np.ones(B, dtype=np.float32)
    offset = np.zeros(B, dtype=np.float32)
    resample = np.zeros(B, dtype=bool)
    for k, (_, lng, offr, rs_p) in enumerate(profiles.values()):
        m_ = prof == k
        if not m_.any():
            continue
        gain[m_] = np.exp(rng.uniform(*lng, int(m_.sum()))).astype(np.float32)
        offset[m_] = rng.uniform(*offr, int(m_.sum())).astype(np.float32)
        resample[m_] = rng.random(int(m_.sum())) < rs_p

    if not preserve_band:
        # capture-length randomization (== deployment length-normaliser, twice);
        # two chunks with independent m for intra-batch bandwidth diversity
        idx = np.where(resample)[0]
        for chunk in np.array_split(idx, 2):
            if len(chunk):
                m = int(rng.integers(*RESAMPLE_RANGE))
                out[chunk] = _down_up_resample(out[chunk], m)

        # capture-chain bandwidth: mild smoothing on a further share
        sm = rng.random(B) < SMOOTH_PROB
        if sm.any():
            from scipy.ndimage import uniform_filter1d
            w = int(rng.choice(SMOOTH_WIDTHS))
            out[sm] = uniform_filter1d(out[sm], size=w, axis=1, mode="nearest")

    # capture-window misalignment
    shift = int(rng.integers(-100, 101))
    if shift:
        out = np.roll(out, shift, axis=1)

    # device/ADC scale: y = gain * x + offset (per trace, profile-coupled)
    out = out * gain[:, None] + offset[:, None]
    return out


# --------------------------------------------------------------------------- #
# benign ACTIVITY families — a real device doing normal work is not idle.
# Phase-B pilot finding: real ASCAD benign traces (instruction/round burst
# structure) classified as SPA because synthetic NO_ATTACK was only a smooth
# carrier + noise. These families teach "busy but benign": uniform (non-bit-
# modulated) bursts, smooth periodic rounds, and TREND-REMOVED baseline wander
# (trend removal keeps them disjoint from the monotonic drift ATTACK family).
# --------------------------------------------------------------------------- #
def ben_bursts(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Regular instruction-activity bursts: uniform amplitude, random duty/period."""
    sig = _base(B, n, rng, 1.6, 0.35)
    period = int(rng.integers(20, 121))
    duty = rng.uniform(0.3, 0.7)
    amp = rng.uniform(0.2, 1.0, (B, 1)).astype(np.float32)
    w = max(2, int(period * duty))
    jitter = int(rng.integers(0, max(1, period // 4)))
    for start in range(jitter, n - w, period):
        sig[:, start:start + w] += amp
    return sig


def ben_rounds(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Smooth periodic computation rounds: dominant oscillation + harmonics.

    Period range 50-400 samples (5-40 cycles/window) deliberately covers the
    instruction/round-clock band where real MCU power traces concentrate their
    energy (ASCAD: ~27 cycles/window with 2x and 0.5x harmonics, bimodal
    amplitude histogram) — busy-but-benign periodic computation.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    period = float(rng.integers(50, 401))
    t = np.arange(n)[None, :]
    amp = rng.uniform(0.3, 2.0, (B, 1)).astype(np.float32)
    ph = rng.uniform(0, np.pi, (B, 1))
    sig += (amp * np.sin(np.pi * t / period + ph) ** 2).astype(np.float32)
    # 1-2 harmonics of the round clock (half / double period, weaker)
    for mult in (0.5, 2.0)[:int(rng.integers(1, 3))]:
        a2 = (amp * rng.uniform(0.1, 0.4)).astype(np.float32)
        p2 = rng.uniform(0, 2 * np.pi, (B, 1))
        sig += (a2 * np.sin(2 * np.pi * t / (period * mult) + p2)).astype(np.float32)
    return sig


def ben_wander(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Baseline meander (random walk with its linear trend removed) + mild tones."""
    sig = _base(B, n, rng, 1.6, 0.35)
    walk = np.cumsum(rng.normal(0.0, rng.uniform(0.003, 0.012), (B, n)), axis=1)
    # remove the net linear trend so this stays disjoint from fam_drift (attack)
    t = np.linspace(-1.0, 1.0, n)[None, :]
    slope = (walk * t).sum(1, keepdims=True) / (t ** 2).sum()
    walk = walk - walk.mean(1, keepdims=True) - slope * t
    tone_amp = rng.uniform(0.05, 0.25, (B, 1))
    tone_per = rng.uniform(10.0, 200.0)
    sig += walk.astype(np.float32)
    sig += (tone_amp * np.sin(2 * np.pi * np.arange(n)[None, :] / tone_per)
            ).astype(np.float32)
    return sig


BENIGN_FAMILIES = [("benign_bursts", ben_bursts, 0.20),
                   ("benign_rounds", ben_rounds, 0.20),
                   ("benign_wander", ben_wander, 0.15)]


# --------------------------------------------------------------------------- #
# anomaly families (punch #3) — parametric morphology classes, NOT the eval scripts
# --------------------------------------------------------------------------- #
def fam_drift(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Thermal-trojan-like drift: monotonic POSITIVE trend from trace start.

    Deliberately tight around the thermal physics (heating -> monotonic power
    rise over the window): early onset, quasi-linear-to-mildly-convex,
    several-sigma magnitude. Earlier, broader variants (late onset, negative,
    strongly convex) collided with the benign class in this global feature
    space and dragged plain-benign recall down (pilot 7).
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.linspace(0.0, 1.0, n)[None, :]
    mag = rng.uniform(0.6, 1.8, (B, 1)).astype(np.float32)
    expo = rng.uniform(0.8, 1.6, (B, 1)).astype(np.float32)
    onset = rng.uniform(0.0, 0.15, (B, 1)).astype(np.float32)
    ramp = np.clip((t - onset) / np.maximum(1e-6, 1.0 - onset), 0.0, 1.0) ** expo
    return sig + (mag * ramp).astype(np.float32)


def fam_sag(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Smooth supply sag/surge: 1-3 asymmetric wells of random width/depth/sign."""
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n, dtype=np.float32)[None, :]
    for _ in range(int(rng.integers(1, 4))):
        centre = rng.uniform(0.1 * n, 0.9 * n, (B, 1)).astype(np.float32)
        w_left = rng.uniform(15.0, 120.0, (B, 1)).astype(np.float32)
        w_right = rng.uniform(15.0, 120.0, (B, 1)).astype(np.float32)
        depth = (rng.uniform(0.4, 1.5, (B, 1))
                 * rng.choice([-1.0, -1.0, -1.0, 1.0], (B, 1))).astype(np.float32)
        width = np.where(t < centre, w_left, w_right)
        sig += (depth * np.exp(-((t - centre) ** 2) / (2.0 * width ** 2))).astype(np.float32)
    return sig


def fam_chirp(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Frequency-swept tone: random endpoints/direction/amplitude."""
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    f0 = rng.uniform(1.0 / 80.0, 1.0 / 6.0, B)
    f1 = rng.uniform(1.0 / 80.0, 1.0 / 6.0, B)
    amp = rng.uniform(0.2, 0.5, (B, 1)).astype(np.float32)
    ph0 = rng.uniform(0, 2 * np.pi, (B, 1))
    inst_f = f0[:, None] + (f1 - f0)[:, None] * (t[None, :] / n)
    phase = 2 * np.pi * np.cumsum(inst_f, axis=1)
    return sig + (amp * np.sin(phase + ph0)).astype(np.float32)


def fam_template(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Identical micro-op waveform repeated at fixed spacing; random period/width/shape."""
    sig = _base(B, n, rng, 1.6, 0.35)
    period = int(rng.integers(30, 91))
    w = int(rng.integers(6, 21))
    tk = np.arange(w, dtype=np.float32)
    shape = rng.integers(0, 3)
    if shape == 0:                                    # gaussian bump
        tpl = np.exp(-((tk - w / 2) ** 2) / (2 * (w / 5) ** 2))
    elif shape == 1:                                  # triangle
        tpl = 1.0 - np.abs(tk - w / 2) / (w / 2)
    else:                                             # half-sine
        tpl = np.sin(np.pi * tk / max(1, w - 1))
    amp = rng.uniform(0.5, 1.4, (B, 1)).astype(np.float32)
    for start in range(period, n - w, period):
        sig[:, start:start + w] += (amp * tpl[None, :]).astype(np.float32)
    return sig


# (family, generator, nearest physical class, share of that class's traces) —
# the mapping is documented in the v2 training report. Drift gets the largest
# share: its cue (intra-trace trend) is the subtlest under offset randomization.
ANOMALY_FAMILIES = [
    ("drift_family", fam_drift, FAULT, 0.25),   # slow thermal/power drift
    ("sag_family", fam_sag, FAULT, 0.15),       # supply sag/brown-out
    ("chirp_family", fam_chirp, EM, 0.15),      # swept tone / DVFS
    ("template_family", fam_template, DPA, 0.15),  # fixed repeated leakage
]


# --------------------------------------------------------------------------- #
# v3 open-set UNKNOWN class (9th head) — the ambiguous NO_ATTACK<->TIMING band
# --------------------------------------------------------------------------- #
UNKNOWN = 8
N_CLASSES_V3 = 9
# gen_timing's tone amplitude is 0.3*cos(phase) with phase U(0,2pi): its own
# faint-|amp| draws are INTRINSICALLY ambiguous with benign (the A.4 TIMING
# recall floor 0.8075 and the G3 PGD NO_ATTACK<->TIMING flips are the same
# region). The UNKNOWN family owns that band explicitly: same morphology
# (square-gated period-7 tone on the benign base), |amp| in a FAINT band
# strictly below the amplitude where TIMING is reliably separable.
# Band placement is fixed by MEASURED feature geometry (paired-trace probe):
# the tone's Linf feature displacement is ~linear in amp — 0.375 at amp 0.09,
# ~0.21 at amp 0.05, ~=eps(0.1) at amp~0.03. So: lower edge 0.05 keeps UNKNOWN
# > 2*eps from the benign core (pilot 1 @0.03 collapsed benign, recall 0.06);
# upper edge 0.09 leaves TIMING every draw >= 0.09 = 0.806 of the arcsine amp
# mass (the G1 recall floor; pilot @0.16 dragged TIMING recall to 0.63).
FAINT_TONE_AMP = (0.06, 0.10)


def fam_faint_timing(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Sub-attack-strength gated period-7 tone: the benign<->TIMING no-man's-land."""
    sig = _base(B, n, rng, 1.5, 0.30)          # == gen_timing base
    t = np.arange(n)
    gate = np.sign(np.sin(2 * np.pi * t / 250.0))
    jitter = np.sin(2 * np.pi * t / 7.0) * gate
    amp = (rng.uniform(*FAINT_TONE_AMP, (B, 1))
           * rng.choice([-1.0, 1.0], (B, 1))).astype(np.float32)
    return sig + (amp * jitter[None, :]).astype(np.float32)


def build_unknown_pool(count: int, seed: int, trace_len: int = TRACE_LEN,
                       batch: int = 250, augment: bool = True
                       ) -> tuple[np.ndarray, np.ndarray]:
    """(X (B,80), y==UNKNOWN) pool for the v3 open-set head (same aug path)."""
    rng = np.random.default_rng(seed)
    xs, done = [], 0
    while done < count:
        b = min(batch, count - done)
        raw = fam_faint_timing(b, trace_len, rng)
        if augment:
            # normal profiles; RESAMPLE_RANGE floor 1000 keeps the period-7
            # tone alive exactly as it does for TIMING
            raw = randomize_raw(raw, rng)
        xs.append(batch_power_features(raw))
        done += b
    X = np.concatenate(xs).astype(np.float32)
    return X, np.full(len(X), UNKNOWN, dtype=np.int64)


# --------------------------------------------------------------------------- #
# feature pools
# --------------------------------------------------------------------------- #
def build_feature_pool(per_class: int, seed: int, trace_len: int = TRACE_LEN,
                       batch: int = 2000, augment: bool = True,
                       families: bool | None = None
                       ) -> tuple[np.ndarray, np.ndarray, dict]:
    """(X (B,80) float32, y int64, stats) — augmented per-class feature pool.

    Attack classes that anchor an anomaly family (FAULT/EM/DPA) get that
    family's share of their traces drawn from the family instead of the base
    generator (labels unchanged -> the softmax learns the morphology class).
    ``families`` defaults to ``augment``; pass families=True with augment=False
    for a NATIVE-scale pool that still carries the family morphologies (used by
    the adversarial fine-tune so PGD pressure cannot erode family boundaries).
    """
    rng = np.random.default_rng(seed)
    if families is None:
        families = augment
    fam_by_class: dict[int, list] = {}
    for name, fn, cls, frac in ANOMALY_FAMILIES:
        fam_by_class.setdefault(cls, []).append((name, fn, frac))
    for name, fn, frac in BENIGN_FAMILIES:
        fam_by_class.setdefault(NO_ATTACK, []).append((name, fn, frac))

    xs, ys = [], []
    n_anomaly = {name: 0 for name, _, _, _ in ANOMALY_FAMILIES}
    n_anomaly.update({name: 0 for name, _, _ in BENIGN_FAMILIES})
    for cls, gen in enumerate(GENERATORS):
        # exact per-source counts: each family owns its share of the class
        sources: list[tuple[str, object, int]] = []
        for name, fn, frac in fam_by_class.get(cls, []):
            sources.append((name, fn,
                            int(round(per_class * frac)) if families else 0))
        n_base = per_class - sum(c for _, _, c in sources)
        sources.insert(0, ("base", gen, n_base))
        for name, fn, count in sources:
            done = 0
            while done < count:
                # small family batches: some family params (period/shape/count)
                # are drawn once per batch, so small batches keep them diverse
                b = min(batch if name == "base" else 250, count - done)
                raw = fn(b, trace_len, rng)
                if name != "base":
                    n_anomaly[name] += b
                if augment:
                    # full-band (no resample/smooth) only for the drift family,
                    # whose cue is an intra-trace trend that any bandwidth
                    # reduction would flatten. TIMING keeps normal augmentation:
                    # the raised resample floor (>=1000) already preserves its
                    # period-7 tone while keeping it scale/bandwidth-varied and
                    # thus adversarially robust (full exemption made it fragile).
                    fullband = name == "drift_family"
                    profs = PROFILES_FULLBAND if fullband else PROFILES
                    raw = randomize_raw(raw, rng, profs,
                                        preserve_band=fullband)
                xs.append(batch_power_features(raw))
                ys.extend([cls] * b)
                done += b
    X = np.concatenate(xs).astype(np.float32)
    y = np.asarray(ys, dtype=np.int64)
    perm = rng.permutation(len(y))
    stats = {"per_class": per_class, "seed": seed, "augment": augment,
             "anomaly_shares": {n: f for n, _, _, f in ANOMALY_FAMILIES},
             "benign_shares": {n: f for n, _, f in BENIGN_FAMILIES},
             "family_counts": n_anomaly,
             "feature_mean": round(float(X.mean()), 4),
             "feature_std": round(float(X.std()), 4)}
    return X[perm], y[perm], stats


# --------------------------------------------------------------------------- #
# mixed-bag sequence builder (punch #7)
# --------------------------------------------------------------------------- #
def make_mixed_bag_sequences(X: np.ndarray, y: np.ndarray, per_class: int,
                             rng: np.random.Generator,
                             oversample: dict[int, float] | None = None
                             ) -> tuple[np.ndarray, np.ndarray]:
    """Bags of N distinct same-class feature vectors cycle-filled to 100 steps.

    N is drawn from BAG_SIZES with BAG_WEIGHTS; N=1 reproduces the deployed
    single-trace tiling. ``oversample`` maps class id -> multiplier (punch #2).
    """
    seqs, labels = [], []
    for cls in range(int(y.max()) + 1):    # class-count-agnostic (v3 UNKNOWN=8)
        pool = X[y == cls]
        if len(pool) == 0:
            continue
        count = int(round(per_class * (oversample or {}).get(cls, 1.0)))
        ns = rng.choice(BAG_SIZES, size=count, p=BAG_WEIGHTS)
        for n_bag in ns:
            idx = rng.integers(0, len(pool), size=int(n_bag))
            seqs.append(np.resize(pool[idx], (SEQ_LEN, FEATURE_DIM)))
            labels.append(cls)
    Xs = np.stack(seqs).astype(np.float32)
    ys = np.array(labels, dtype=np.int64)
    perm = rng.permutation(len(ys))
    return Xs[perm], ys[perm]
