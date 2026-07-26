"""Probe 5: specificity risk of the comb_ac (dim 87) axis — does it fire on the
named benign families / VRIPPLE / clean known attacks?  tau = max of the plain
gen_normal benign calibration pool (probe 4's operating point)."""
import numpy as np
from models.training_data.generate_dataset import batch_power_features, _base
import models.training_v2.data as D
from models.robustness.vripple_specificity import gen_vripple
from models.robustness.pjdl_eval import gen_pjdl

n = D.TRACE_LEN; SEED = 20260720
feats = lambda raw: batch_power_features(raw, 2).astype("float32")
rcal = np.random.default_rng(SEED + 90001)
cal = np.concatenate([feats(_base(500, n, rcal, 1.6, 0.35)) for _ in range(16)])
tau = cal[:, 87].max()
print(f"tau(comb_ac) = {tau:.5f}  (max over {len(cal)} plain-benign)")
rv = np.random.default_rng(SEED + 321)
fire = lambda F: float((F[:, 87] > tau).mean())
for fam_name, fn, _w in D.BENIGN_FAMILIES_V5:
    print(f"  benign family {fam_name:<16} fire={fire(feats(fn(1024, n, rv))):.4f}")
for sev in (0.5, 1.0, 1.5, 2.0):
    print(f"  VRIPPLE sev={sev:<4}          fire={fire(feats(gen_vripple(1024, n, rv, severity=sev))):.4f}")
print(f"  PJDL (attack)                fire={fire(feats(gen_pjdl(1024, n, rv))):.4f}")
Xcl, ycl, _ = D.build_feature_pool(700, SEED + 99, augment=False, families=True,
                                   feature_version=2,
                                   benign_families=D.BENIGN_FAMILIES_V5)
print(f"  clean benign (families)      fire={fire(Xcl[ycl == 0].astype('float32')):.4f}")
print(f"  clean known attacks          fire={fire(Xcl[(ycl>=1)&(ycl<=7)].astype('float32')):.4f}")
Xa, ya, _ = D.build_feature_pool(700, SEED + 6, augment=True, families=True,
                                 feature_version=2, color_prob=0.20,
                                 benign_lowpass_prob=0.25,
                                 benign_families=D.BENIGN_FAMILIES_V5)
print(f"  AUGMENTED benign             fire={fire(Xa[ya == 0].astype('float32')):.4f}")
