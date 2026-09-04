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
    GENERATORS, N_CLASSES, FEATURE_DIM, FEATURE_DIM_V2, _base,
    batch_power_features,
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
BENIGN_LOWPASS_RANGE = (60, 1000)    # V4: deep band-limited capture (BENIGN
                                     # ONLY), m log-uniform. Real
                                     # length-normalised captures are far below
                                     # the attack-safe resample floor (ASCAD
                                     # domain-matched benign: FFT tail ~0.003,
                                     # DWT detail ~0 => needs m down to ~60 to
                                     # cover); v4's energy/colour features
                                     # expose that region, so benign must cover
                                     # it or real quiet captures get assigned
                                     # an arbitrary attack class (iter-11:
                                     # floor 300 left ASCAD dm benign -> SPA).
                                     # Ceiling 1000 (iter-14): reverted to
                                     # iter-12's overlapping range. Iter-13's
                                     # disjoint ceiling 600 collapsed TIMING
                                     # recall to 0.78 (121 clean TIMING ->
                                     # NO_ATTACK) and NO_ATTACK to 0.89; the
                                     # iter-12 overlap costs only ~0.08 benign
                                     # recall (0.92, still above the 0.80
                                     # gate) with TIMING at 0.98.
TIMING_LOWPASS_RANGE = (600, 1000)   # V4: shallow low-pass for TIMING only.
                                     # TIMING's period-7 tone needs m >= ~571
                                     # (Nyquist) to survive, so 600 is cue-safe.
                                     # Gives the model lowpass-regime TIMING
                                     # contrast: without it, lowpassed benign
                                     # sits in unclaimed space and splits
                                     # ~50/50 NO_ATTACK/TIMING (iter-11).
                                     # Deeper low-pass (m < 600) stays
                                     # benign-exclusive by construction.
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


def _pink_noise(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Unit-std 1/f (flicker/thermal-like) coloured noise, vectorised (B, n).

    V4 hardening (RC-C): the v1/v2 augmentation only ever injects WHITE gaussian
    noise, so coloured (pink) capture/camouflage noise is fully out of
    distribution — exactly the regime a spread-spectrum comb hides in. Adding it
    as an augmentation option teaches the flat-vs-coloured discriminator.
    """
    white = rng.standard_normal((B, n))
    f = np.fft.rfftfreq(n)
    f[0] = f[1]                                   # avoid /0 at DC
    spec = np.fft.rfft(white, axis=1) / np.sqrt(f)[None, :]
    pink = np.fft.irfft(spec, n=n, axis=1)
    pink /= (pink.std(axis=1, keepdims=True) + 1e-9)
    return pink.astype(np.float32)


def randomize_raw(raw: np.ndarray, rng: np.random.Generator,
                  profiles: dict = PROFILES,
                  preserve_band: bool = False,
                  color_prob: float = 0.0,
                  noise_max: float = NOISE_SIGMA_MAX) -> np.ndarray:
    """Noise + bandwidth + time-shift + profile-coupled scale randomization.

    ``preserve_band`` skips resampling and box-smoothing (keeps full capture
    bandwidth) — used for classes whose defining feature is a fast tone that
    low-bandwidth augmentation would erase (TIMING's period-7 carrier, and the
    drift family). Scale/offset/noise/shift still apply.

    ``color_prob`` (V4): fraction of traces whose capture noise is 1/f PINK
    instead of white. Benign/known classes keep it 0.0 (white capture noise);
    the spread-spectrum broadband family passes >0 so the model learns that
    coloured broadband energy is anomalous, not benign white capture noise.

    ``noise_max`` (V4): capture-noise sigma ceiling. Families whose defining cue
    is faint by construction (the faint-TIMING UNKNOWN band) pass a lower
    ceiling so augmentation cannot bury the cue — a buried cue turns the sample
    into "augmented benign labelled UNKNOWN", which drags the open-set boundary
    onto the benign core (the same contamination mechanism as the iteration-2
    spread-family regression, on the other UNKNOWN half).
    """
    B, n = raw.shape
    out = raw.astype(np.float32).copy()

    # capture noise in native units (curriculum handled by the uniform range)
    sigma = rng.uniform(0.0, noise_max, (B, 1)).astype(np.float32)
    sigma[rng.random(B) < ZERO_NOISE_PROB] = 0.0
    noise = rng.standard_normal((B, n)).astype(np.float32)
    if color_prob > 0.0:
        col = rng.random(B) < color_prob
        if col.any():
            noise[col] = _pink_noise(int(col.sum()), n, rng)
    out += (sigma * noise).astype(np.float32)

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


# Probability that ``ben_supply`` draws its ITER-3 correlated-severity mode
# (every benign term forced to its STRONG band together). 0.35 is the iter-3
# value and the DEFAULT — the shipped v5 training distribution is unchanged.
# V5_PE_CONTRAST_STRICT_PLAN.md §5.5 allows the v5 driver to raise this for the
# ADVERSARIAL pool ONLY (see train_model_v5.py --adv-bensupply-corr-p), which
# reweights an EXISTING mode; it never touches the eval-side gen_vripple, the
# ripple period bands, or any range's disjointness from the eval generator.
BEN_SUPPLY_CORR_P = 0.35


def ben_supply(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """V5 benign SUPPLY-FLUCTUATION family (labelled NO_ATTACK).

    The missing negative behind the v4 VRIPPLE false-alarm blind spot
    (V5_SPECIFICITY_PLAN.md §1/§3.1): v4's training set contained no benign
    broadband-noise negatives, so "loud + spectrally-flat" was routed to
    UNKNOWN. This family superposes four physically-motivated benign supply
    terms on the benign substrate; the load-bearing term is elevated broadband
    WHITE noise (flat spectrum). COLOUR DISCIPLINE: the noise here must stay
    WHITE (rng.standard_normal, never _pink_noise) — flatness/slope/comb
    features are the discriminator against the coloured/comb UNKNOWN spread
    family, and feeding pink here would re-collide with fam_spread_spectrum.

    HONESTY / disjointness (§3.2): every range below is DELIBERATELY DISJOINT
    from the EVAL-ONLY ``models.robustness.vripple_specificity.gen_vripple``
    (which this module NEVER imports — import direction is eval -> training
    utils only):
        ripple count : random 1 or 3        (eval: fixed 2)
        ripple period: U(430,900) | U(950,1800)  (eval: U(120,400)).
                       ITER-2 FIX: the iter-1 fast band U(60,110) CONTAINED
                       the device-clock period (64), teaching "clock-band
                       tone = benign" and silently burying the held-out PJDL
                       phase attack (period-64 carrier) — G10 PJDL fell from
                       1.0 (v4) to 0.20. Ripple must stay SLOW: both bands
                       sit far below the clock bin and its harmonics.
        ripple amp   : U(0.03,0.09) | U(0.16,0.28)  (eval: U(0.05,0.15))
        load steps   : random {2,3,5,6}     (eval: fixed 4)
        step width   : U(n/20,n/13) | U(n/3.5,n/3)  (eval: U(n/12,n/4))
        step level   : U(-0.22,0.22)        (eval: U(-0.30,0.30))
        drift        : signed linear U(-0.20,0.20) + quadratic U(-0.06,0.06)
                       (eval: linear-only U(-0.30,0.30)·(t/n))
        noise sigma  : U(0.06,0.10) | U(0.14,0.80) — guard band around the
                       eval's fixed 0.12; ceiling 0.80 > NOISE_SIGMA_MAX
        severity     : per-term INDEPENDENT draws, plus an ITER-3
                       correlated mode (~35%) forcing all terms strong
                       together (eval: one global scalar — still a
                       different mechanism: forced bands vs continuous
                       scaling of different ranges)

    Drift caveat (§3.3): |drift| capped at 0.20, BIDIRECTIONAL — strictly
    below fam_drift's monotonic-positive 0.6..1.8 and thermal_trojan_ramp's
    0.6..1.0, so the G5 thermal-ramp zero-day stays flagged.
    """
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n, dtype=np.float64)[None, :]

    # ITER-3: correlated-severity mode (~35%). Independent per-term severity
    # draws undersample the "everything strong at once" corner, which is
    # exactly the eval's high-severity regime (one global scalar): iter-2
    # component-isolation FPs were all <=0.065 alone but 0.215 combined at
    # sev=1.0. In corr mode every term is forced to its STRONG band together;
    # all ranges stay inside the existing disjoint-from-eval bands.
    corr = rng.random() < BEN_SUPPLY_CORR_P

    # 1) DC-DC ripple: 1 or 3 SLOW sinusoids, disjoint period/amp bands.
    #    Both bands are far below the device-clock bin (period 64) and its
    #    harmonics: a fast band near the clock would teach "clock-band tone
    #    = benign" and mask phase-locked attacks (iter-1 PJDL regression).
    for _ in range(int(rng.choice([1, 3]))):
        if rng.random() < 0.5:
            per = rng.uniform(430.0, 900.0)
        else:
            per = rng.uniform(950.0, 1800.0)
        if corr or rng.random() >= 0.5:
            amp = rng.uniform(0.16, 0.28, (B, 1))
        else:
            amp = rng.uniform(0.03, 0.09, (B, 1))
        ph = rng.uniform(0, 2 * np.pi, (B, 1))
        sig += amp * np.sin(2 * np.pi * t / per + ph)

    # 2) load-step transients: {2,3,5,6} smooth sigmoid level shifts
    for _ in range(int(rng.choice([2, 3, 5, 6]))):
        centre = rng.uniform(0.08 * n, 0.92 * n, (B, 1))
        if rng.random() < 0.5:
            width = rng.uniform(n / 20.0, n / 13.0, (B, 1))
        else:
            width = rng.uniform(n / 3.5, n / 3.0, (B, 1))
        if corr:
            level = rng.uniform(0.14, 0.22, (B, 1)) * rng.choice([-1.0, 1.0], (B, 1))
        else:
            level = rng.uniform(-0.22, 0.22, (B, 1))
        sig += level / (1.0 + np.exp(-(t - centre) / (width / 6.0)))

    # 3) small SIGNED thermal drift: linear + mild quadratic, |.| <= ~0.20
    if corr:
        slope = rng.uniform(0.14, 0.20, (B, 1)) * rng.choice([-1.0, 1.0], (B, 1))
    else:
        slope = rng.uniform(-0.20, 0.20, (B, 1))
    quad = rng.uniform(-0.06, 0.06, (B, 1))
    sig += slope * (t / n) + quad * (t / n) ** 2

    # 4) elevated broadband WHITE noise — the FP-driver term. Guard band
    #    (0.10, 0.14) around the eval's fixed sigma 0.12 is excluded;
    #    band choice is width-proportional so the density stays ~uniform.
    if corr:
        sigma = rng.uniform(0.30, 0.80, (B, 1))
    else:
        lo_w, hi_w = 0.10 - 0.06, 0.80 - 0.14
        pick_hi = rng.random((B, 1)) < hi_w / (lo_w + hi_w)
        sigma = np.where(pick_hi,
                         rng.uniform(0.14, 0.80, (B, 1)),
                         rng.uniform(0.06, 0.10, (B, 1)))
    sig += sigma * rng.standard_normal((B, n))

    return sig.astype(np.float32)


def ben_fastclk(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """FAST periodic peripheral clocking — the EMI band ben_bursts never covers.

    ``ben_bursts`` draws period 20-120 with duty 0.3-0.7. A real SPI or I2C
    clock on a 100 MHz-sampled trace lands at period 5-32, and its switching
    edges are narrower than any duty that family produces. EMI_HARDENING_PLAN.md
    Gate 0 measured the consequence: benign consensus FP reaches 0.99 at period
    5-16, and the attribution splits by DUTY --

      * high duty (square-wave clocking) -> routed to UNKNOWN by the AUX GATE
      * narrow spikes  (edge transients) -> called TIMING/FAULT by the frozen
        v5 BASE, which no aux-head fine-tune can reach

    so this family targets the first, which is what an SPI/I2C *clock* actually
    looks like. Amplitude stays at or below 0.30 against the carrier's 0.35
    noise sigma: beyond that the disturbance is larger than the signal and
    calling it "benign" stops being defensible.

    NOT in BENIGN_FAMILIES_V5 -- it is opt-in via BENIGN_FAMILIES_V6_EMI so
    every v1-v5 pool stays byte-identical.

    This is a BURST family, deliberately. Widening the benign *tone* set was
    tried and it destroys PJDL detection; see redteam_v6_do_not_retry.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    period = int(rng.integers(5, 33))
    # duty spread across the square-wave regime the aux gate owns, with a
    # narrow tail so the head sees edges too even though the base owns those
    duty = float(rng.choice([rng.uniform(0.35, 0.70), rng.uniform(0.12, 0.30)],
                            p=[0.75, 0.25]))
    w = max(1, int(round(period * duty)))
    amp = rng.uniform(0.04, 0.30, (B, 1)).astype(np.float32)
    jitter = int(rng.integers(0, max(1, period)))
    sign = rng.choice([-1.0, 1.0], (B, 1)).astype(np.float32)
    for start in range(jitter, n - w, period):
        sig[:, start:start + w] += amp * sign
    return sig.astype(np.float32)


BENIGN_FAMILIES = [("benign_bursts", ben_bursts, 0.20),
                   ("benign_rounds", ben_rounds, 0.20),
                   ("benign_wander", ben_wander, 0.15)]

# V5 family list: adds ben_supply INSIDE the NO_ATTACK class budget (share
# 0.15 displaces base/other-benign draws; NO_ATTACK total count unchanged —
# §3.4). Opt-in via build_feature_pool(benign_families=...): the default list
# keeps every v1-v4 pool byte-identical.
BENIGN_FAMILIES_V5 = BENIGN_FAMILIES + [("benign_supply", ben_supply, 0.15)]

#: V6 EMI-hardening list: adds fast peripheral clocking on top of V5. Opt-in
#: only (build_v6_raw88.py --benign-families v6emi); nothing selects it by
#: default, so every existing pool is byte-identical. See EMI_HARDENING_PLAN.md.
BENIGN_FAMILIES_V6_EMI = BENIGN_FAMILIES_V5 + [("benign_fastclk", ben_fastclk, 0.15)]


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


def fam_spread_spectrum(B: int, n: int, rng: np.random.Generator,
                        pm_prob: float | None = None) -> np.ndarray:
    """Broadband spread-spectrum EM comb under coloured camouflage (V4, RC-C).

    A MULTI-TONE comb whose energy is spread thinly across many closely-spaced
    frequencies (no single bin dominates), gated by a random OOK/AM envelope,
    hidden under 1/f-ish camouflage. This is the missing morphology behind the
    SSEM-PN blind spot.

    HONESTY: parameter ranges are deliberately DIFFERENT from the eval-only
    generator ``models/robustness/spread_spectrum_eval.gen_ssem_pn`` (which stays
    eval-only), so the custom-attack gate measures GENERALISATION to a held-out
    parameterisation, not memorisation:
        eval    : K=9 fixed, periods linspace(9,21), comb_amp 0.14 fixed,
                  OOK 32 symbols, pink 0.18 fixed.
        training: K random 5..13, random period band inside U(6,30) or (35%,
                  ITER-3..6, 15%) a slow band lo U(40,60) x hi U(68,96)
                  spanning the clock bin, capped BELOW the benign ripple
                  regime (period >=120); or (ITER-7, 25%) a NON-clock PM
                  carrier at period U(20,55)|U(75,110), beta U(0.5,2.5),
                  sinusoidal message — never the clock-locked secret-keyed
                  eval PJDL carrier
                  — see inline comment for the PJDL-prior rationale, comb_amp
                  random 0.11..0.40, OOK/AM/constant envelope random symbol
                  count, coloured-noise amplitude COUPLED to the comb
                  (0.35x..1.3x of comb_amp, capped at 0.25).

    The comb amplitude floor is kept comparable to the camouflage ceiling so a
    trace of this family carries a resolvable comb (the eval SSEM-PN at comb 0.14
    / pink 0.18 sits inside this envelope). Benign specificity is protected on the
    OTHER side: the benign class now also sees 1/f capture noise, so spectral
    COLOUR alone is not the anomaly cue — the model must key on the COMB.
    """
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n)

    # ITER-7 PM-CARRIER mode (~25%): constant-amplitude carrier with sinusoidal
    # phase modulation — the PM-SIDEBAND morphology itself, taught directly.
    # Iters 3-6 proxied it with combs near the clock bin, but that knob is
    # dose-poisonous: clean traces carry legitimate clock energy, so any
    # "energy near period 64 = anomalous" prior trades acc8 against PJDL.
    # HONESTY / held-out axes vs eval PJDL (models/robustness/pjdl_eval.py):
    # carrier period drawn from U(20,55)|U(75,110) and NEVER the device clock
    # 64 (the eval carrier is exactly clock-locked); message is a plain slow
    # sinusoid vs the eval's secret-keyed phase steps. The model must key on
    # "symmetric PM sidebands around an unexplained carrier", not on period 64.
    # ITER-8: share 0.25->0.35, carrier bands moved to U(20,58)|U(70,110)
    # (closer to clock 64, still never 64), and 50% of messages are random
    # PHASE STEPS — the eval PJDL keys its secret as phase steps, so step-PM
    # at a non-clock carrier is the closest morphology that keeps the
    # clock-locked eval held out. Iter-7 (sine message, 25%) moved PJDL
    # single-trace 0.12->0.505 at the benign-clean epoch: right lever, weak dose.
    # ITER-9: share back to 0.25 — iter-8's 0.35 step-PM hit PJDL 1.0/1.0 (ep2)
    # but cost acc8 (0.9696) and high-sev VRIPPLE; iter-7's 0.25 held acc8
    # 0.9962. The clock-spanning comb band is also retired below (redundant:
    # PM mode now carries the PJDL prior; iters 5-6 showed it drags acc8).
    # ITER-10: 0.30 — dose-response is monotone (0.35: PJDL 1.0 / acc8 0.9696;
    # 0.25: acc8 0.9958 / PJDL 0.705), so split the difference.
    # ITER-11: 0.35 again, but consumed via a SHORT low-LR fine-tune from the
    # iter-7 ep1 checkpoint (not a full retrain) — the high dose supplies the
    # PJDL prior while the frozen-in benign behaviour of iter-7 ep1 + tiny LR
    # protects acc8/VRIPPLE. Step-message fraction stays 0.5 (iter-8 proven).
    # ITER-14 (§4.2 aux head): ``pm_prob`` lets the aux-label pool FORCE the
    # PM-carrier mode (pm_prob=1.0) without touching the training-pool RNG
    # stream (default None reproduces the 0.35 draw byte-identically).
    if rng.random() < (0.35 if pm_prob is None else float(pm_prob)):
        p_c = float(rng.uniform(20.0, 58.0) if rng.random() < 0.5 else rng.uniform(70.0, 110.0))
        beta = rng.uniform(0.5, 2.5, (B, 1))
        if rng.random() < 0.5:
            m_per = rng.uniform(250.0, 1200.0, (B, 1))
            msg = np.sin(2 * np.pi * t[None, :] / m_per + rng.uniform(0, 2 * np.pi, (B, 1)))
        else:
            bit_per = int(rng.integers(80, 301))
            n_bits = n // bit_per + 1
            bits = rng.integers(0, 2, (B, n_bits)).astype(np.float64) * 2.0 - 1.0
            msg = np.repeat(bits, bit_per, axis=1)[:, :n]
        comb = np.sin(2 * np.pi * t[None, :] / p_c + beta * msg
                      + rng.uniform(0, 2 * np.pi, (B, 1)))
    else:
        # spread-spectrum comb: K tones over a randomly-placed period band
        comb = None
    K = int(rng.integers(5, 14))
    # ITER-6: slow-band share 0.35 -> 0.15. Iter-5 showed the clock-spanning
    # comb is dose-dependent poison: at 35% it taught "energy near period 64 =
    # anomalous" so strongly that CLEAN benign traces (which carry legitimate
    # device-clock energy) collapsed to acc8 ~0.91 / pure-benign FP up to 0.73.
    if False:  # ITER-9: clock-spanning slow band RETIRED (see PM-mode comment)
        # ITER-3 CONTRAST band: slow combs spanning the device-clock bin
        # (period 64). ben_supply's benign sinusoids eroded the "unexplained
        # clock-band tone = anomalous" prior v4 relied on for the held-out
        # PJDL phase attack (iter-2 residual: weakest PJDL cell missed).
        # A multi-tone comb (K>=5) stays morphologically distinct from the
        # eval's single-tone PM carrier, so PJDL remains a true zero-day.
        # ITER-4 FIX: band capped at period 100 — iter-3's ceiling of 150
        # overlapped the benign supply-ripple regime (eval U(120,400)),
        # teaching "slow tone = attack" and exploding VRIPPLE FP to 0.60.
        # ITER-5 FIX: lo/hi drawn on opposite sides of the clock bin — with
        # iter-4's lo U(35,70) + width U(8,30) only ~35% of slow combs actually
        # contained period 64, and PJDL single-trace fell to 0.12. Every slow
        # comb now spans the clock bin while staying <=96 (<120 benign floor).
        lo = rng.uniform(40.0, 60.0)
        hi = rng.uniform(68.0, 96.0)
    else:
        lo = rng.uniform(6.0, 16.0)
        hi = lo + rng.uniform(4.0, 14.0)
    if comb is None:
        periods = np.linspace(lo, hi, K)
        comb = np.zeros((B, n))
        for p in periods:
            ph = rng.uniform(0, 2 * np.pi, (B, 1))
            amp_k = rng.uniform(0.6, 1.4, (B, 1))     # per-tone amplitude jitter
            comb += amp_k * np.sin(2 * np.pi * t[None, :] / p + ph)
        comb /= K

    # random gating envelope: OOK bursts / AM tone / constant-on
    kind = rng.integers(0, 3)
    if kind == 0:                                      # OOK exfil (random symbols)
        n_sym = int(rng.choice([16, 24, 48, 64]))
        seglen = max(1, n // n_sym)
        bits = rng.integers(0, 2, (B, n_sym)).astype(np.float64)
        env = np.repeat(bits, seglen, axis=1)
        if env.shape[1] < n:
            env = np.pad(env, ((0, 0), (0, n - env.shape[1])), mode="edge")
        env = env[:, :n]
        k = int(rng.choice([9, 21, 31]))
        kern = np.ones(k) / k
        env = np.apply_along_axis(lambda r: np.convolve(r, kern, mode="same"), 1, env)
    elif kind == 1:                                   # slow AM envelope
        per = rng.uniform(150.0, 600.0)
        ph = rng.uniform(0, 2 * np.pi, (B, 1))
        env = 0.5 * (1.0 + np.sin(2 * np.pi * t[None, :] / per + ph))
    else:                                             # constant-on
        env = np.ones((B, n))

    amp = rng.uniform(0.11, 0.40, (B, 1))
    sig += amp * env * comb

    # coloured (1/f) camouflage COUPLED to the comb amplitude: pink is a random
    # multiple (0.35x..1.3x) of the comb, capped at 0.25. Independently-sampled
    # amplitudes let heavy pink bury a faint comb — such samples are effectively
    # benign+pink, and labelling them UNKNOWN drags the open-set boundary into
    # benign territory (the iteration-2 NO_ATTACK->UNKNOWN regression). Coupling
    # guarantees every sample of this family carries a resolvable comb while
    # still covering the eval's comb/pink ratio 0.78 (0.14/0.18).
    pink_amp = np.minimum(amp * rng.uniform(0.35, 1.30, (B, 1)), 0.25)
    sig += pink_amp * _pink_noise(B, n, rng)
    return sig.astype(np.float32)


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


def fam_faint_timing(B: int, n: int, rng: np.random.Generator,
                     amp_band: tuple[float, float] = FAINT_TONE_AMP
                     ) -> np.ndarray:
    """Sub-attack-strength gated period-7 tone: the benign<->TIMING no-man's-land."""
    sig = _base(B, n, rng, 1.5, 0.30)          # == gen_timing base
    t = np.arange(n)
    gate = np.sign(np.sin(2 * np.pi * t / 250.0))
    jitter = np.sin(2 * np.pi * t / 7.0) * gate
    amp = (rng.uniform(*amp_band, (B, 1))
           * rng.choice([-1.0, 1.0], (B, 1))).astype(np.float32)
    return sig + (amp * jitter[None, :]).astype(np.float32)


# V6 (AMCPA_HARDENING_PLAN.md §3 Option A): the AM-CPA anomaly region — the
# device's OWN clock tone with an UNSTABLE amplitude. Depth range and carrier
# band are the dose knobs; see AMCPA_DEPTH / AMCPA_CARRIER below.
AMCPA_DEPTH = (0.02, 0.45)
AMCPA_CARRIER = (56.0, 72.0)
AMCPA_STEPS = (8, 41)                # random Hamming-weight symbols per trace
AMCPA_NOISE_MAX = 0.10               # == FAINT_NOISE_MAX rationale (faint cue)
AMCPA_SEED_OFFSET = 500              # §0.4: disjoint from the eval seed family
# Fraction of training envelopes re-centred to zero mean. The eval AM-CPA is
# DC-BIASED (envelope integers(0,9)/8, always >=0), so its dominant tell is a
# mean carrier-band energy bump. A v6 diagnostic (frozen-conv linear probe:
# 98% separable at depth 0.18) proved head capacity was NOT the blocker: the
# earlier 50%-zero-mean family had trained that dominant cue AWAY, capping
# detection at ~0.10. We keep only a small zero-mean minority (attack variety /
# G10 hedge) so the DC-bias cue the threat model actually exhibits dominates
# the gradient. See AMCPA_HARDENING_PLAN §6 + redteam_amcpa_v5.json.
AMCPA_ZEROMEAN_FRAC = 0.15


def fam_amcpa(B: int, n: int, rng: np.random.Generator,
              depth_range: tuple[float, float] = AMCPA_DEPTH,
              carrier_range: tuple[float, float] = AMCPA_CARRIER
              ) -> np.ndarray:
    """Amplitude-modulated clock tone: the AM-CPA anomaly region (V6).

    The red team's AM-CPA hides a secret-dependent envelope in the AMPLITUDE of
    the device's own period-64 clock carrier — a bin every class legitimately
    occupies. The eval attack's envelope is DC-BIASED (integers(0,9)/8, always
    >=0), so its dominant tell is a mean carrier-band ENERGY bump, reinforced by
    the envelope periodicity in the sidebands. An earlier v6 family recentred
    HALF the envelopes to zero mean to force a "clock amplitude that does not
    hold still" cue and protect the G10 specificity gate — but a diagnostic
    (frozen-conv linear probe: 98% separable at depth 0.18, so head capacity was
    NOT the blocker) showed that choice trained the dominant DC cue away and
    capped detection at ~0.10. This family therefore keeps only a small
    zero-mean minority (AMCPA_ZEROMEAN_FRAC — attack variety + G10 hedge) so the
    threat model's real DC-bias cue dominates the gradient; G10 specificity is
    re-verified in the gauntlet rather than assumed.

    HONESTY / anti-leakage vs. the eval generator
    (``models/robustness/amcpa_family.gen_amcpa``, which stays eval-only):
        eval    : depth fixed per cohort, carrier EXACTLY 64, exactly 16 steps,
                  envelope always ``integers(0,9)/8`` (non-zero mean), no aug.
        training: depth ~ U(0.02, 0.45) — the eval's 0.50/0.80/1.20 cohorts are
                  pure EXTRAPOLATION above this range; carrier ~ U(56, 72);
                  8..40 steps; half the draws use a smooth (interpolated)
                  envelope; a zero-mean minority (AMCPA_ZEROMEAN_FRAC) plus full
                  randomize_raw augmentation. The gate therefore measures
                  generalisation to a held-out parameterisation, not memorisation.
    """
    sig = _base(B, n, rng, 1.6, 0.35)          # identical benign substrate
    t = np.arange(n)
    period = rng.uniform(*carrier_range, (B, 1)).astype(np.float32)
    carrier = np.sin(2 * np.pi * t[None, :] / period).astype(np.float32)

    # secret-like envelope: random symbol count, half stepped / half smoothed
    env = np.empty((B, n), dtype=np.float32)
    steps = rng.integers(*AMCPA_STEPS, size=B)
    smooth = rng.random(B) < 0.5
    for i in range(B):
        k = int(steps[i])
        lvl = rng.integers(0, 9, size=k).astype(np.float32) / 8.0
        if smooth[i]:
            # interpolated envelope: a slowly-varying leak, no hard symbol edges
            env[i] = np.interp(np.linspace(0, k - 1, n), np.arange(k), lvl)
        else:
            env[i] = np.repeat(lvl, n // k + 1)[:n]
    # A ZERO-MEAN minority (AMCPA_ZEROMEAN_FRAC) keeps the "louder clock is not
    # sufficient" attack variety without suppressing the DC-bias cue that the
    # eval threat model actually exhibits (see AMCPA_ZEROMEAN_FRAC note above).
    zm = rng.random((B, 1)) < AMCPA_ZEROMEAN_FRAC
    env = np.where(zm, env - env.mean(axis=1, keepdims=True), env)

    depth = rng.uniform(*depth_range, (B, 1)).astype(np.float32)
    return (sig + depth * env * carrier).astype(np.float32)


# V4: the UNKNOWN open-set head owns TWO anomaly regions — the faint-TIMING
# no-man's-land (v3) AND the broadband spread-spectrum region (SSEM-PN blind
# spot). SPREAD_FRAC of the pool is drawn from fam_spread_spectrum; the rest
# from fam_faint_timing. The spread family gets full-band aug + pink camouflage
# noise so the broadband/coloured morphology survives to the feature front-end.
# V6 adds a THIRD region (fam_amcpa) carved off the top; the remaining share is
# split between spread and faint at their existing ratio.
SPREAD_FRAC = 0.5
SPREAD_COLOR_PROB = 0.6


def build_unknown_pool(count: int, seed: int, trace_len: int = TRACE_LEN,
                       batch: int = 250, augment: bool = True,
                       feature_version: int = 1, spread_frac: float = 0.0,
                       faint_noise_max: float = NOISE_SIGMA_MAX,
                       faint_amp: tuple[float, float] = FAINT_TONE_AMP,
                       amcpa_frac: float = 0.0
                       ) -> tuple[np.ndarray, np.ndarray]:
    """(X (B,D), y==UNKNOWN) pool for the open-set head (same aug path).

    Defaults reproduce the v3 pool byte-for-byte (faint-TIMING only, full noise
    ceiling, 80-dim). The v4 driver passes the V4 values explicitly:

    ``spread_frac`` (V4) routes that fraction of the pool through the broadband
    spread-spectrum family (preserve_band + pink camouflage) so the UNKNOWN head
    also covers the SSEM-PN region; the remainder is the v3 faint-TIMING band.
    ``faint_noise_max`` (V4) caps the faint-TIMING half's capture-noise sigma so
    augmentation cannot bury the faint tone (see ``randomize_raw.noise_max``).
    ``feature_version=2`` emits the 88-dim energy-preserving feature vector.

    ``amcpa_frac`` (V6) carves that fraction of the pool off the TOP for the
    AM-CPA family (unstable clock amplitude); the remaining ``1 - amcpa_frac``
    is split between spread and faint at their existing ``spread_frac`` ratio.
    Its traces are drawn from a SEPARATE rng stream (``seed +
    AMCPA_SEED_OFFSET``), so at the 0.0 default the spread/faint draws are
    bit-for-bit what every v1-v5 caller already got.
    """
    rng = np.random.default_rng(seed)
    n_amcpa = int(round(count * amcpa_frac))
    n_spread = int(round((count - n_amcpa) * spread_frac))
    rng_am = np.random.default_rng(seed + AMCPA_SEED_OFFSET)
    xs, done = [], 0
    while done < count:
        b = min(batch, count - done)
        if done < n_amcpa:
            # clamp to the family boundary so the carve is exact; the
            # spread/faint boundary keeps its historical batch quantization so
            # the amcpa_frac=0.0 path stays bit-identical to v5.
            b = min(b, n_amcpa - done)
            raw = fam_amcpa(b, trace_len, rng_am)
            if augment:
                # normal profiles (the period-~64 carrier is slow and survives
                # RESAMPLE_RANGE) with the faint-family noise ceiling: at depth
                # 0.02 the sidebands are tiny, and burying them would relabel
                # augmented benign as UNKNOWN — the contamination mechanism
                # that dragged the open-set boundary onto the benign core in
                # v4 iter-3.
                raw = randomize_raw(raw, rng_am, noise_max=AMCPA_NOISE_MAX)
            xs.append(batch_power_features(raw, feature_version))
            done += b
            continue
        use_spread = done < n_amcpa + n_spread
        if use_spread:
            raw = fam_spread_spectrum(b, trace_len, rng)
            if augment:
                # keep full capture bandwidth (comb lives in fast bins) + inject
                # coloured camouflage noise so the flat-vs-coloured cue is taught
                raw = randomize_raw(raw, rng, PROFILES_FULLBAND,
                                    preserve_band=True,
                                    color_prob=SPREAD_COLOR_PROB)
        else:
            raw = fam_faint_timing(b, trace_len, rng, amp_band=faint_amp)
            if augment:
                # normal profiles; RESAMPLE_RANGE floor 1000 keeps the period-7
                # tone alive exactly as it does for TIMING. Noise ceiling 0.15
                # (not 0.5): the faint tone (|amp| 0.06..0.10) must survive its
                # own augmentation, otherwise the sample degenerates into
                # augmented benign labelled UNKNOWN and the open-set boundary
                # swallows the benign core (v4 iter-3: NO_ATTACK recall 0.14).
                raw = randomize_raw(raw, rng, noise_max=faint_noise_max)
        xs.append(batch_power_features(raw, feature_version))
        done += b
    X = np.concatenate(xs).astype(np.float32)
    return X, np.full(len(X), UNKNOWN, dtype=np.int64)


# --------------------------------------------------------------------------- #
# feature pools
# --------------------------------------------------------------------------- #
def build_feature_pool(per_class: int, seed: int, trace_len: int = TRACE_LEN,
                       batch: int = 2000, augment: bool = True,
                       families: bool | None = None,
                       feature_version: int = 1,
                       color_prob: float = 0.0,
                       benign_lowpass_prob: float = 0.0,
                       benign_families: list | None = None
                       ) -> tuple[np.ndarray, np.ndarray, dict]:
    """(X (B,80) float32, y int64, stats) — augmented per-class feature pool.

    Attack classes that anchor an anomaly family (FAULT/EM/DPA) get that
    family's share of their traces drawn from the family instead of the base
    generator (labels unchanged -> the softmax learns the morphology class).
    ``families`` defaults to ``augment``; pass families=True with augment=False
    for a NATIVE-scale pool that still carries the family morphologies (used by
    the adversarial fine-tune so PGD pressure cannot erode family boundaries).

    ``color_prob`` (V4): fraction of KNOWN-class (benign + attack) traces whose
    capture noise is 1/f PINK. Real capture noise is often coloured and this is
    class-independent, so teaching it on benign+attacks stops the model from
    treating spectral COLOUR alone as the broadband-anomaly cue — the UNKNOWN
    spread-spectrum family must then be separated by its COMB STRUCTURE, not just
    by being coloured (which real ASCAD benign also is). Default 0.0 keeps
    v1/v2/v3 pools byte-identical.

    ``benign_lowpass_prob`` (V4): fraction of NO_ATTACK traces (base + benign
    families) additionally passed through a deep down/up resample with
    m ~ logU(BENIGN_LOWPASS_RANGE) AFTER normal augmentation. Covers real
    band-limited quiet captures (ASCAD length-normalised benign: near-DC
    spectrum, DWT detail ~0). TIMING additionally gets a cue-safe shallow
    low-pass (TIMING_LOWPASS_RANGE, half rate) so the low-pass regime has a
    labelled contrast instead of an unclaimed NO_ATTACK/TIMING boundary; all
    other attacks are excluded because this depth of low-pass erases their
    defining cues. Default 0.0 keeps v1/v2/v3 byte-identical (guarded so no
    RNG draws occur when 0.0).

    ``benign_families`` (V5): the benign family list to draw NO_ATTACK shares
    from. Default None -> BENIGN_FAMILIES (v1-v4 pools stay byte-identical);
    the v5 driver passes BENIGN_FAMILIES_V5 (adds the ben_supply
    supply-fluctuation family inside the NO_ATTACK budget).
    """
    rng = np.random.default_rng(seed)
    if families is None:
        families = augment
    if benign_families is None:
        benign_families = BENIGN_FAMILIES
    fam_by_class: dict[int, list] = {}
    for name, fn, cls, frac in ANOMALY_FAMILIES:
        fam_by_class.setdefault(cls, []).append((name, fn, frac))
    for name, fn, frac in benign_families:
        fam_by_class.setdefault(NO_ATTACK, []).append((name, fn, frac))

    xs, ys = [], []
    n_anomaly = {name: 0 for name, _, _, _ in ANOMALY_FAMILIES}
    n_anomaly.update({name: 0 for name, _, _ in benign_families})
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
                                        preserve_band=fullband,
                                        color_prob=color_prob)
                    if benign_lowpass_prob > 0.0 and cls in (NO_ATTACK, TIMING):
                        if cls == NO_ATTACK:
                            lo, hi = BENIGN_LOWPASS_RANGE
                            p_lp = benign_lowpass_prob
                        else:  # TIMING: cue-safe shallow range, half rate
                            lo, hi = TIMING_LOWPASS_RANGE
                            p_lp = 0.5 * benign_lowpass_prob
                        lp_idx = np.where(rng.random(b) < p_lp)[0]
                        # independent m per chunk for capture-depth diversity;
                        # log-uniform weights the deep (real-capture) end
                        for chunk in np.array_split(lp_idx, 4):
                            if len(chunk):
                                m_lp = int(np.exp(rng.uniform(np.log(lo),
                                                              np.log(hi))))
                                raw[chunk] = _down_up_resample(raw[chunk], m_lp)
                xs.append(batch_power_features(raw, feature_version))
                ys.extend([cls] * b)
                done += b
    X = np.concatenate(xs).astype(np.float32)
    y = np.asarray(ys, dtype=np.int64)
    perm = rng.permutation(len(y))
    stats = {"per_class": per_class, "seed": seed, "augment": augment,
             "anomaly_shares": {n: f for n, _, _, f in ANOMALY_FAMILIES},
             "benign_shares": {n: f for n, _, f in benign_families},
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
    feat_dim = X.shape[1]              # 80 (v1/v2/v3) or 88 (v4 feature_version=2)
    seqs, labels = [], []
    for cls in range(int(y.max()) + 1):    # class-count-agnostic (v3 UNKNOWN=8)
        pool = X[y == cls]
        if len(pool) == 0:
            continue
        count = int(round(per_class * (oversample or {}).get(cls, 1.0)))
        ns = rng.choice(BAG_SIZES, size=count, p=BAG_WEIGHTS)
        for n_bag in ns:
            idx = rng.integers(0, len(pool), size=int(n_bag))
            seqs.append(np.resize(pool[idx], (SEQ_LEN, feat_dim)))
            labels.append(cls)
    Xs = np.stack(seqs).astype(np.float32)
    ys = np.array(labels, dtype=np.int64)
    perm = rng.permutation(len(ys))
    return Xs[perm], ys[perm]
