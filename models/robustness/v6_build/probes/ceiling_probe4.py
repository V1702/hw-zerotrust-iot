"""Probe 4: univariate operating points. tau per-feature set at the MAX of a
held-out training-side benign pool (= 0 benign fires by construction), then
measured on eval-side cohorts. No fitting at all."""
import numpy as np
from models.training_data.generate_dataset import batch_power_features, _base
import models.training_v2.data as D
from models.robustness.amcpa_family import gen_amcpa   # MEASUREMENT ONLY

n = D.TRACE_LEN; SEED = 20260720
feats = lambda raw: batch_power_features(raw, 2).astype("float32")
names = ([f"fft{j}" for j in range(64)] + [f"dwt{j}" for j in range(8)]
         + ["mean", "std", "skew", "kurt", "rms", "peak", "crest", "shape"]
         + ["tot_log_e", "flatness", "slope", "centroid", "spread", "low",
            "high", "comb_ac"])

rcal = np.random.default_rng(SEED + 90001)
cal = np.concatenate([feats(_base(500, n, rcal, 1.6, 0.35)) for _ in range(16)])
B = 2048
EV = {d: feats(gen_amcpa(B, n, np.random.default_rng(SEED), d))
      for d in (0.0, 0.05, 0.10, 0.18, 0.30)}
print(f"calib benign pool = {len(cal)}  (tau = max -> 0 fires by construction)")
print(f"{'feature':>12}{'tau':>12}{'evalben':>9}{'d0.05':>8}{'d0.10':>8}{'d0.18':>8}{'d0.30':>8}")
for j in (87, 1, 2, 73, 79, 81, 82):
    for sgn in (1, -1):
        s_cal = sgn * cal[:, j]
        tau = s_cal.max()
        r = [f"{(sgn*EV[d][:, j] > tau).mean():.4f}" for d in (0.0, 0.05, 0.10, 0.18, 0.30)]
        if float(r[2]) < 0.05 and float(r[3]) < 0.05:
            continue
        print(f"{names[j]+('' if sgn>0 else '(-)'):>12}{tau:>12.4f}"
              f"{r[0]:>9}{r[1]:>8}{r[2]:>8}{r[3]:>8}{r[4]:>8}")
# joint 2-D: comb_ac AND fft1
for q in (1.0, 0.999):
    t87 = np.quantile(cal[:, 87], q); t1 = np.quantile(cal[:, 1], q)
    r = [f"{((EV[d][:,87]>t87)|(EV[d][:,1]>t1)).mean():.4f}" for d in (0.0,0.05,0.10,0.18,0.30)]
    print(f"{'OR(87,1)@'+str(q):>12}{'-':>12}{r[0]:>9}{r[1]:>8}{r[2]:>8}{r[3]:>8}{r[4]:>8}")
