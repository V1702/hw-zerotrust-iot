#!/usr/bin/env python3
"""
gen_activity.py — measure the AES working-register switching activity from the
RT-faithful model and emit it for Vivado report_power (Phase V8.1).

We drive many random back-to-back encryptions through aes_rt_model and measure
the per-cycle Hamming toggle fraction of the working-state register.  AES full
diffusion makes ~50% of the state bits flip each active cycle, for BOTH cores;
the static probability of a well-mixed state bit is ~0.5.  These two numbers are
written to reports/saif/activity.json and applied — identically — to each
synthesised core by power.tcl, so the reported dynamic-power delta is due to the
masking countermeasure's extra registers/logic, not an unfair activity setting.
"""
import json
from pathlib import Path
import numpy as np
import aes_rt_model as rt

KEY = 0x000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
POP = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)
OUT = Path(__file__).resolve().parents[1] / "reports" / "saif" / "activity.json"


def rand128(rng, n):
    hi = rng.integers(0, 1 << 32, size=(n, 4), dtype=np.uint64)
    return [int((int(r[0]) << 96) | (int(r[1]) << 64) | (int(r[2]) << 32) | int(r[3]))
            for r in hi]


def toggle_and_prob(seq):
    xor = seq[:, 1:, :] ^ seq[:, :-1, :]
    toggle = POP[xor].sum(2).mean() / 128.0           # bits flipped / 128 / cycle
    prob = np.unpackbits(seq.reshape(-1, 16), axis=1).mean()  # P(bit==1)
    return float(toggle), float(prob)


def main(n=1000):
    rng = np.random.default_rng(1)
    pts, masks = rand128(rng, n), rand128(rng, n)
    tu, pu = toggle_and_prob(rt.state_seq_unmasked(KEY, pts))
    smq, _ = rt.state_seq_masked(KEY, pts, masks)
    tm, pm = toggle_and_prob(smq)
    data = {
        "source": "aes_rt_model (RT-faithful, bit-exact vs NIST KAT)",
        "unmasked_toggle_per_cycle": round(tu, 4),
        "unmasked_static_prob": round(pu, 4),
        "masked_toggle_per_cycle": round(tm, 4),
        "masked_static_prob": round(pm, 4),
        # Vivado toggle_rate is % of clock edges with a transition; ~0.5
        # flips/bit/active-cycle -> ~50%.  static_probability ~0.5.
        "vivado_toggle_rate_pct": 50.0,
        "vivado_static_probability": 0.5,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2))
    print(json.dumps(data, indent=2))
    print(f"-> {OUT}")


if __name__ == "__main__":
    main()
