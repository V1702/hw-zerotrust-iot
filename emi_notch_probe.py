#!/usr/bin/env python3
"""emi_notch_probe.py -- G3 feasibility: can a FAST-BAND comb notch remove the
EMI aggressor without touching the leakage the detector must keep?

Gate 0 inverted the plan's expectation. G1 (aux-head-only fine-tune, frozen
base) cannot close this gap: in the fastest and most SPI-realistic cells the
false alarm is 100 % BASE-attributed (benign EMI classified TIMING or FAULT by
the frozen v5 CNN), and retraining that base is forbidden by standing
constraint. So the front-end -- the option EMI_HARDENING_PLAN.md G3 wrote down
in order to reject it -- is the only lever that reaches BOTH heads.

The separation Gate 0 exposed:
  * EMI aggressor comb   : period 5-32 samples      (fs/32 .. fs/5)
  * AES leakage comb     : 880 samples between bytes (cyc_per_byte 110, clk 8x)
They are two decades apart. A notch confined to the FAST band should erase the
aggressor and leave the leakage untouched -- and if it does not, that is the
finding and the plan stops.

This probe measures OFFLINE only. Nothing is armed, nothing is trained. A
front-end that ever ships must land on BOTH FeatureExtractor.extract() and
batch_power_features() in one commit or it is train/serve skew.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import gen_normal, gen_dpa, gen_em
from gemini_claim_recheck import H, add_spi_emi
from red_team_v6_audit2 import pin

OUT = REPO / "emi_notch_probe_results.json"

#: Only periods at or below this are candidates for notching. 48 sits above the
#: measured FP band (<=32) and two decades below the 880-sample AES byte comb.
MAX_NOTCH_PERIOD = 48
MIN_NOTCH_PERIOD = 4
#: A harmonic must exceed this multiple of the LOCAL spectral median to be
#: called an aggressor line. Deliberately high: a notch that fires on ordinary
#: spectrum is a filter that destroys signal.
PEAK_RATIO = 8.0


def comb_notch(x: np.ndarray, max_period: int = MAX_NOTCH_PERIOD,
               min_period: int = MIN_NOTCH_PERIOD,
               ratio: float = PEAK_RATIO) -> tuple[np.ndarray, list]:
    """Attenuate FAST narrowband lines that stand far above the local spectrum.

    Returns the repaired traces and a per-trace count of notched bins, so a
    zero can be told apart from a no-op. Dtype-preserving on the untouched path.
    """
    orig = np.asarray(x)
    flat = orig.ndim == 1
    a = orig.astype(np.float64)
    if flat:
        a = a[None, :]
    B, n = a.shape
    X = np.fft.rfft(a, axis=1)
    mag = np.abs(X)
    freqs = np.arange(X.shape[1])
    # bin index k corresponds to period n/k; restrict to the fast band
    lo_k = int(np.ceil(n / max_period))
    hi_k = int(np.floor(n / min_period))
    hi_k = min(hi_k, X.shape[1] - 1)
    counts = []
    for b in range(B):
        band = slice(lo_k, hi_k + 1)
        m = mag[b, band]
        if m.size == 0:
            counts.append(0)
            continue
        med = np.median(m)
        if med <= 0:
            counts.append(0)
            continue
        hit = m > ratio * med
        counts.append(int(hit.sum()))
        if hit.any():
            idx = freqs[band][hit]
            # replace the offending line with the local median magnitude,
            # phase preserved -- attenuation, not a hole
            scale = med / mag[b, idx]
            X[b, idx] *= scale
    out = np.fft.irfft(X, n=n, axis=1)
    out = out.astype(orig.dtype, copy=False)
    return (out[0] if flat else out), counts


def main():
    R = {"pin": pin(), "params": {"max_notch_period": MAX_NOTCH_PERIOD,
                                  "min_notch_period": MIN_NOTCH_PERIOD,
                                  "peak_ratio": PEAK_RATIO},
         "note": "SYNTHETIC. Offline probe; nothing armed, nothing trained.",
         "cohorts": {}}
    h = H(); rng = np.random.default_rng(20260907); N, n = 300, 2000

    def score(tag, traces, benign):
        raw = h.run(f"{tag} RAW", traces, benign=benign)
        fix, cnt = comb_notch(traces)
        got = h.run(f"{tag} NOTCH", fix, benign=benign)
        R["cohorts"][tag] = {
            "benign_ground_truth": benign,
            "raw_consensus": raw["consensus_10_3_rate"],
            "notch_consensus": got["consensus_10_3_rate"],
            "raw_per_trace": raw["per_trace_attack_rate"],
            "notch_per_trace": got["per_trace_attack_rate"],
            "raw_classes": raw["class_counts"], "notch_classes": got["class_counts"],
            "mean_bins_notched": round(float(np.mean(cnt)), 3),
            "traces_untouched": int(sum(1 for c in cnt if c == 0)),
        }

    print("\n== CONTROLS: the notch must be ~inert on clean traces ==")
    score("clean_benign", gen_normal(N, n, rng), True)
    score("clean_dpa", gen_dpa(N, n, rng), False)
    score("clean_em", gen_em(N, n, rng), False)

    print("\n== BENIGN + EMI: the cells the notch must fix ==")
    for per, amp, w in [(5, 0.35, 3), (7, 0.35, 3), (7, 0.60, 1), (9, 0.35, 3),
                        (12, 0.20, 3), (12, 0.60, 1), (16, 0.35, 3),
                        (32, 0.35, 6), (32, 0.60, 3), (12, 0.20, 6)]:
        score(f"benign_emi_p{per}_a{amp}_w{w}",
              add_spi_emi(gen_normal(N, n, rng), rng, amp=amp, period=per, width=w), True)

    print("\n== ATTACK + EMI: recall must SURVIVE the notch (positive control) ==")
    for per, amp, w in [(7, 0.35, 3), (12, 0.20, 3), (32, 0.35, 6)]:
        score(f"dpa_emi_p{per}_a{amp}_w{w}",
              add_spi_emi(gen_dpa(N, n, rng), rng, amp=amp, period=per, width=w), False)

    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
