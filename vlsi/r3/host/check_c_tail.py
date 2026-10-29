"""What check C's provenance ring can say about the CM-on block mean (Phase A2 STEP 1). Offline.

The ring logs a CM-on block only when it fired rung 1 (r3_core.sv:366, ev_hit), so the logged S/11 are
the tail above each block's own threshold, not the block distribution. On chip a block hits iff
|S| > thr sqrt(V / var_off), V = its 11 ops' v(T) sum; with sigma_b = sqrt(V) / 11 that is
S/11 > m + sigma_b (z0 - 11 m / sqrt(V)), z0 = thr / sqrt(var_off), the same z for every V.
Two estimates of the block mean m (counts per op above c_on), both MODEL-BASED (Gaussian block sum with
variance V, independent ops, upper tail only):
  rate    the fraction of CM-on blocks that hit (ev_cnt deltas over CM-on blocks / (ops // 11)),
          averaged over the V distribution of 11-op blocks drawn from Phase A's measured T schedule
  excess  the mean logged S/11 above its own threshold, each event at its own V (truncated normal)
ev_cnt also counts per-op gate hits (op_det); a CM-on op_hit suppresses its ciphertext, so the CM-on
`suppressed` total bounds them (reported).

    python -m vlsi.r3.host.check_c_tail            # prints JSON
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm

from vlsi.r3.host import r3_ref

REPO = Path(__file__).resolve().parents[3]
REC = REPO / "vlsi/reports/r3_cm_check_c_6698a72d47d453be.jsonl"
CAL = REPO / "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json"
PHASE_A = REPO / "vlsi/reports/r3_regime_char_6698a72d47d453be_20261029T073112Z.jsonl"
N_BLK = r3_ref.N_BLK


def block_v(cal: dict, ts: np.ndarray, n: int = 200_000, seed: int = 7) -> np.ndarray:
    """V (counts^2) of n 11-op blocks with T drawn from `ts`, as the chip sums v(T) (Q8.8)."""
    se2, sr2 = cal["se2_q"] or 1, cal["sr2_q"] or 1
    vq = sr2 + (np.array(r3_ref.EM_Q)[np.random.default_rng(seed).choice(ts, (n, N_BLK))] * se2 >> 8)
    return vq.sum(1) / 256


def estimate(blocks: list[dict], cal: dict, v_blocks: np.ndarray) -> dict:
    var_off = ((cal["sr2_q"] or 1) + 2 * (cal["se2_q"] or 1)) / 256
    z0 = cal["k1"] * max(cal["mad"], 1) / np.sqrt(var_off)
    ev = [e for b in blocks for e in b["events"] if e.get("blk") and e.get("r1")]
    v = np.array([e["v_q8"] for e in ev]) / 256
    s = np.array([e["s_q8"] for e in ev]) / 256 / N_BLK
    sig, a = np.sqrt(v) / N_BLK, z0 * np.sqrt(v) / N_BLK
    hits = sum(b["ev_cnt"] - p["ev_cnt"] for p, b in zip([{"ev_cnt": 0}] + blocks, blocks) if b["cm"])
    on = [b for b in blocks if b["cm"]]
    n_blocks = sum(b["ops"] // N_BLK for b in on)
    p = hits / n_blocks
    rate = lambda m: norm.sf(z0 - N_BLK * m / np.sqrt(v_blocks)).mean() - p
    ex = float((s - a).mean())
    tail = lambda m: (sig * norm.pdf((a - m) / sig) / norm.sf((a - m) / sig) - (a - m)).mean() - ex
    return {"logged": len(ev), "hits": hits, "cm_on_blocks": n_blocks, "hit_fraction": p,
            "per_op_hits_bound": sum(b["suppressed"] for b in on),
            "logged_S_over_11": [round(float(s.min()), 3), round(float(s.max()), 3), round(float(s.mean()), 3)],
            "excess_over_own_threshold": [round(float((s - a).min()), 3), round(float((s - a).max()), 3), round(ex, 3)],
            "z0": float(z0), "sigma_b_all_blocks_median": float(np.median(np.sqrt(v_blocks)) / N_BLK),
            "m_from_rate": float(brentq(rate, -20, 30)), "m_from_excess": float(brentq(tail, -20, 30)),
            "label": "MODEL-BASED estimate from MEASURED-HW check C records"}


def main() -> int:
    recs = [json.loads(line) for line in REC.read_text().splitlines()]
    ts = np.array([t for line in PHASE_A.read_text().splitlines() for r in [json.loads(line)]
                   if r.get("kind") == "block" and r.get("cell") == "C" for t in r.get("t") or []])
    cal = json.loads(CAL.read_text())
    print(json.dumps(estimate([r for r in recs if r["kind"] == "block"], cal, block_v(cal, ts)), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
