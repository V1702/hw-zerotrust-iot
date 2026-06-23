#!/usr/bin/env python3
"""
hw_feature_model.py — faithful Python model of the on-chip HW feature extractor
(vlsi/rtl/sca_monitor/feature_extractor_hw.sv + power_proxy_sensor.sv +
timing_counter.sv), Phase V8.3.

Reproduces the EXACT integer datapath of feature_extractor_hw over one
FEATURE_WINDOW=32 sample window:
  [0]power_mean  [1]power_var  [2]min [3]max [4]range
  [5]timing_last [6]timing_jitter [7]timing_violation
  [8..15] 8 Walsh-Hadamard (sequency) spectral-proxy bins.

The power-proxy sensor's small 0..3 LSB dither (a deterministic LFSR in RTL) is
modelled here as its uniform distribution — it only perturbs min/max/range by a
couple of LSBs.  validate_against_rtl() checks this model reproduces the V4/V5
RTL centroids (reports/sim_sca.json) within tolerance, i.e. the reimplementation
is faithful to the silicon feature extractor.

Used by hw_ai_crosscheck.py to turn power-side-channel activity regimes into the
16-dim HW feature vectors the AI defense consumes.
"""
import numpy as np

FEATURE_WINDOW = 32
NUM_WHT        = 8
VAR_SHIFT      = 12
WHT_MAG_SHIFT  = 4
LOGWIN         = 5          # log2(32)
LOGHALF        = 4          # log2(32/2)
DROOP_SHIFT    = 2


def _wht_sign(kbin, idx):
    """RTL wht_sign: bit LOGHALF of ((kbin+1)*idx)."""
    return ((((kbin + 1) * idx) >> LOGHALF) & 1)

# precompute sign matrix (NUM_WHT x FEATURE_WINDOW): +1 / -1
_WSIGN = np.array([[(-1 if _wht_sign(k, i) else 1) for i in range(FEATURE_WINDOW)]
                   for k in range(NUM_WHT)], dtype=np.int64)


def _clamp16(v):
    return np.minimum(v, 0xFFFF).astype(np.int64)


def features_from_window(samples, t_last=0, t_jitter=0, t_viol=0):
    """Exact feature_extractor_hw math for one (W,) or (B,W) integer sample window.
       samples are unsigned power-proxy readings (already incl. droop+dither)."""
    s = np.atleast_2d(samples).astype(np.int64)          # (B,W)
    B = s.shape[0]
    ssum   = s.sum(1)
    ssq    = (s * s).sum(1)
    smin   = s.min(1)
    smax   = s.max(1)
    mean32 = ssum >> LOGWIN
    ex2    = ssq >> LOGWIN
    var32  = np.maximum(ex2 - mean32 * mean32, 0)
    wht    = (s[:, None, :] * _WSIGN[None, :, :]).sum(2)  # (B,NUM_WHT)
    wmag   = _clamp16(np.abs(wht) >> WHT_MAG_SHIFT)

    f = np.zeros((B, 16), dtype=np.int64)
    f[:, 0] = mean32 & 0xFFFF
    f[:, 1] = _clamp16(var32 >> VAR_SHIFT)
    f[:, 2] = smin
    f[:, 3] = smax
    f[:, 4] = smax - smin
    f[:, 5] = t_last
    f[:, 6] = t_jitter
    f[:, 7] = t_viol & 1
    f[:, 8:16] = wmag
    return f if samples.ndim == 2 else f[0]


def proxy_window(activity, rng, dither=True):
    """Power-proxy sensor model: sample = (activity>>DROOP_SHIFT) + dither(0..3).
       `activity` is a (W,) or (B,W) per-sample switching-activity proxy."""
    a = np.atleast_2d(activity).astype(np.int64)
    s = a >> DROOP_SHIFT
    if dither:
        s = s + rng.integers(0, 4, size=s.shape)
    return np.clip(s, 0, 0xFFFF)


# --------------------------------------------------------------------------
def validate_against_rtl(sim_sca_json):
    """Reproduce the V4/V5 stimulus and check features match the RTL centroids."""
    import json
    d = json.loads(open(sim_sca_json).read())["metrics"]
    c_norm = np.array(d["normal_centroid"])
    c_atk  = np.array(d["attack_centroid"])
    rng = np.random.default_rng(0)

    # normal: steady activity 400 -> sample window all ~100; 50-cycle ops
    norm_act = np.full((4000, FEATURE_WINDOW), 400)
    nf = features_from_window(proxy_window(norm_act, rng),
                              t_last=50, t_jitter=0, t_viol=0).mean(0)

    # attack: square wave period 8 samples between 100 and 900; jittered timing
    idx = np.arange(FEATURE_WINDOW)
    sq = np.where(((idx >> 2) & 1) == 0, 100, 900)        # period-8 sample wave
    atk_act = np.tile(sq, (4000, 1))
    durs = 30 + (np.arange(6) % 6) * 15
    af = features_from_window(proxy_window(atk_act, rng),
                              t_last=60, t_jitter=int(durs.max()-durs.min()),
                              t_viol=1).mean(0)

    # compare the structural (non-dither-sensitive) features
    def close(a, b, atol):
        return bool(np.all(np.abs(np.array(a) - np.array(b)) <= atol))
    ok_norm = close([nf[0], nf[1], nf[5]], [c_norm[0], c_norm[1], c_norm[5]], 3)
    # attack: mean, lit WHT bin (idx 11), range all large
    ok_atk = (abs(af[0] - c_atk[0]) <= 4) and (af[11] > 100) and (af[4] > 150)
    return ok_norm, ok_atk, nf, af


if __name__ == "__main__":
    from pathlib import Path
    j = Path(__file__).resolve().parents[1] / "reports" / "sim_sca.json"
    okn, oka, nf, af = validate_against_rtl(j)
    print("normal features:", nf.tolist())
    print("attack features:", af.tolist())
    print(f"normal centroid match: {okn}   attack signature match: {oka}")
    assert okn and oka, "feature extractor model does NOT match RTL centroids"
    print("hw_feature_model validated against RTL V4/V5 centroids — faithful")
