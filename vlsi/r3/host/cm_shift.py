"""STEP A (A-R3-4 gate): CM-on minus CM-off B0 mean shift from the committed cm_model capture,
and the per-window margin probability it implies under the A-R3-3b detector. Read-only, no board.

    python -m vlsi.r3.host.cm_shift

Tier: analysis of existing MEASURED-HW data (prod 9594f021, loaded dev host). Not a new measurement.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
from scipy.stats import binom, norm

from vlsi.r3.host import hw_stages

SRC = hw_stages.REPO / "vlsi" / "reports" / "r3_cm_model_9594f02138ed4b99.json"
CAL = hw_stages.REPO / "vlsi" / "reports" / "r3_rule_v2_calibration_5dc0b8f937c7f1de.json"
OUT = hw_stages.REPO / "vlsi" / "reports" / "r3_cm_shift_9594f02138ed4b99.json"
SEED, BOOT_N, BLOCKS = 21299, 4000, (1, 16, 64, 256)
T_BINS = ((3, 16), (17, 20), (21, 22), (23, 26), (27, 40))      # the cm_model Test B bins
N_BLK, W, Q, N_RUNG2 = 11, 16, 3, 4
LAMBDA_M, OPS_24H = 0.1850259919114684, 17.56e9                  # edb7b68 thr 9 row; rule v2 requirement


def block_boot(off: np.ndarray, on: np.ndarray, blk: int, rng: np.random.Generator) -> list[float]:
    """Moving-block bootstrap (circular start positions) of mean(on) - mean(off); 95% percentile CI."""
    def rs(a: np.ndarray) -> np.ndarray:
        st = rng.integers(0, len(a) - blk + 1, -(-len(a) // blk))
        return np.concatenate([a[s:s + blk] for s in st])[:len(a)]
    d = [rs(on).mean() - rs(off).mean() for _ in range(BOOT_N)]
    return [float(x) for x in np.percentile(d, [2.5, 97.5])]


def mean_ci(x: np.ndarray, rng: np.random.Generator, n_boot: int = BOOT_N) -> dict:
    """Mean of x with a moving-block bootstrap 95% CI per block length; the WIDEST is the one used
    (autocorrelation unknown). Resamples in chunks to bound memory."""
    out = {}
    for blk in BLOCKS:
        nb, means = -(-len(x) // blk), []
        idx = np.arange(blk)
        for c in range(0, n_boot, 200):
            st = rng.integers(0, len(x) - blk + 1, size=(min(200, n_boot - c), nb))
            means.append(x[(st[:, :, None] + idx).reshape(st.shape[0], -1)[:, :len(x)]].mean(axis=1))
        lo, hi = np.percentile(np.concatenate(means), [2.5, 97.5])
        out[str(blk)] = [float(lo), float(hi)]
    lo, hi = min(v[0] for v in out.values()), max(v[1] for v in out.values())
    return {"mean": float(x.mean()), "ci95_by_block": out, "ci95": [lo, hi], "half_width": (hi - lo) / 2}


def margin_per_window(shift: float, se2: float, sr2: float, thr: int, rng: np.random.Generator) -> dict:
    """Block rung-1 probability for a per-op mean shift (Gaussian, T drawn from the exact schedule
    distribution), then P(margin window) = P(0 < hits < n of W) and the rate of a new Q-run entry."""
    m = json.loads((hw_stages.REPO / "config" / "r3_cm_model.json").read_text())["derivation"]
    ts = sorted(int(k) for k in m["p_t"])
    p = np.array([m["p_t"][str(t)] for t in ts]); p /= p.sum()
    em = np.array([m["e_m_given_t"][str(t)] for t in ts])
    voff = sr2 + 2 * se2
    v = (sr2 + em[rng.choice(len(ts), size=(1_000_000, N_BLK), p=p)] * se2).sum(1)
    c, sd = thr * np.sqrt(v / voff), np.sqrt(v)
    pb = float(np.mean(norm.sf((c - N_BLK * shift) / sd) + norm.sf((c + N_BLK * shift) / sd)))
    pw = float(binom.cdf(N_RUNG2 - 1, W, pb) - binom.pmf(0, W, pb))
    return {"shift_per_op": shift, "p_block_rung1": pb, "p_margin_window": pw,
            "margin_q_per_window": (1 - pw) * pw ** Q}


def main() -> int:
    r = json.loads(SRC.read_text())
    off = np.array([o["b0"] for o in r["ops_off"]], float)
    on = np.array([o["b0"] for o in r["ops_on"]], float)
    t_on = np.array([o["t"] for o in r["ops_on"]])
    rng = np.random.default_rng(SEED)
    ci = {str(b): block_boot(off, on, b, rng) for b in BLOCKS}
    bins = []
    for lo, hi in T_BINS:
        s = on[(t_on >= lo) & (t_on <= hi)]
        se = float(np.sqrt(s.var() / len(s) + off.var() / len(off)))
        d = float(s.mean() - off.mean())
        bins.append({"t_range": [lo, hi], "n": len(s), "shift": d, "ci95_normal": [d - 1.96 * se, d + 1.96 * se]})
    shift = float(on.mean() - off.mean())
    hi = max(abs(x) for x in ci[str(BLOCKS[-1])])
    c = json.loads(CAL.read_text())
    se2, sr2, thr = c["se2_q"] / 256, c["sr2_q"] / 256, c["k1"] * c["mad"]
    budget = LAMBDA_M / (OPS_24H / W)
    pred = {k: margin_per_window(s, se2, sr2, thr, np.random.default_rng(SEED))
            for k, s in (("zero", 0.0), ("point", shift), ("ci_upper_abs", -hi))}
    out = {"analysis": "STEP A: CM-on minus CM-off B0 mean shift (read-only, existing data)",
           "tier": "analysis of existing MEASURED-HW data (prod 9594f021, loaded dev host)",
           "source": SRC.name, "source_sha256": hashlib.sha256(SRC.read_bytes()).hexdigest(),
           "detector_scale_from": CAL.name, "thr": thr, "sigma_e2": se2, "sigma_real2": sr2,
           "n_off": len(off), "n_on": len(on), "mean_off": float(off.mean()), "mean_on": float(on.mean()),
           "median_off": float(np.median(off)), "median_on": float(np.median(on)), "shift": shift,
           "lag1_acf": {"off": float(np.corrcoef(off[:-1], off[1:])[0, 1]),
                        "on": float(np.corrcoef(on[:-1], on[1:])[0, 1])},
           "ci95_block_bootstrap": ci, "ci_used": f"block {BLOCKS[-1]} (widest)", "abs_shift_ci_upper": hi,
           "per_t_bin": bins, "budget_per_window": budget, "predicted": pred,
           "gate_f": "ABOVE BUDGET: stop, do not build" if pred["ci_upper_abs"]["margin_q_per_window"] > budget
                     else "within budget: continue",
           "limits": ["capture is on 9594f021, not 5dc0b8f9 (same sensor RTL, different place-and-route)",
                      "the detector compares to the CALIBRATED median, not this capture's CM-off mean",
                      "Gaussian block sum; margin rate = fresh Q-run entry, windows independent"]}
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: out[k] for k in ("shift", "ci95_block_bootstrap", "abs_shift_ci_upper", "gate_f")}))
    for k, v in pred.items():
        print(k, v)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
