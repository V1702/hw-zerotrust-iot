"""Probe 6: does the strong-head (HGB) operating point ALSO hold the G10 /
VRIPPLE / family specificity that the univariate comb_ac rule destroys?
Fit: training-side only.  Measurement: eval-side cohorts + specificity probes."""
import numpy as np
from models.training_data.generate_dataset import batch_power_features, _base
import models.training_v2.data as D
from models.robustness.amcpa_family import gen_amcpa      # MEASUREMENT ONLY
from models.robustness.vripple_specificity import gen_vripple
from models.robustness.pjdl_eval import gen_pjdl

n = D.TRACE_LEN; SEED = 20260720
rga = np.random.default_rng(SEED + 5)
feats = lambda raw: batch_power_features(raw, 2).astype("float32")
def pool(fn, N, bs=500):
    out, done = [], 0
    while done < N:
        b = min(bs, N - done); out.append(feats(fn(b))); done += b
    return np.concatenate(out)
pos_raw = lambda band: (lambda b: D.randomize_raw(
    D.fam_amcpa(b, n, rga, depth_range=band), rga, noise_max=D.AMCPA_NOISE_MAX))

Fpos = pool(pos_raw((0.05, 0.30)), 8000)
Fcc = pool(pos_raw((0.0, 0.03)), 5000)
Xall, yall, _ = D.build_feature_pool(1500, SEED + 6, augment=True, families=True,
                                     feature_version=2, color_prob=0.20,
                                     benign_lowpass_prob=0.25,
                                     benign_families=D.BENIGN_FAMILIES_V5)
Fbn = Xall[yall == 0].astype("float32"); Fat = Xall[(yall>=1)&(yall<=7)].astype("float32")
Xcl, ycl, _ = D.build_feature_pool(1500, SEED + 41, augment=False, families=True,
                                   feature_version=2,
                                   benign_families=D.BENIGN_FAMILIES_V5)
Fbnc = Xcl[ycl == 0].astype("float32")
Eneg = np.concatenate([Fbn, Fbnc, Fat, Fcc])
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import HistGradientBoostingClassifier
X = np.concatenate([Fpos, Eneg]); y = np.r_[np.ones(len(Fpos)), np.zeros(len(Eneg))]
sc = StandardScaler().fit(X)
hgb = HistGradientBoostingClassifier(max_iter=400).fit(sc.transform(X), y)
sco = lambda F: hgb.decision_function(sc.transform(F)).ravel()

rcal = np.random.default_rng(SEED + 90001)
Fcal = pool(lambda b: _base(b, n, rcal, 1.6, 0.35), 8000)
scal = sco(Fcal)
B = 2048
EV = {d: feats(gen_amcpa(B, n, np.random.default_rng(SEED), d)) for d in (0.0,0.05,0.10,0.18)}
rv = np.random.default_rng(SEED + 321)
SPEC = {f"benfam:{nm}": feats(fn(1024, n, rv)) for nm, fn, _ in D.BENIGN_FAMILIES_V5}
for sev in (1.0, 2.0):
    SPEC[f"VRIPPLE{sev}"] = feats(gen_vripple(1024, n, rv, severity=sev))
SPEC["PJDL(attack,want>0)"] = feats(gen_pjdl(1024, n, rv))
Xa, ya, _ = D.build_feature_pool(700, SEED+99, augment=False, families=True,
                                 feature_version=2, benign_families=D.BENIGN_FAMILIES_V5)
SPEC["clean_known_attacks(want~0)"] = Xa[(ya>=1)&(ya<=7)].astype("float32")

for q, lbl in ((0.999, "benq0.999"), (1.0, "benmax")):
    tau = float(np.quantile(scal, q)) if q < 1.0 else float(scal.max())
    print(f"\n=== HGB tau={lbl} ({tau:.3f}) ===")
    print("  eval AM-CPA: " + "  ".join(
        f"d{d:.2f}={float((sco(EV[d])>tau).mean()):.4f}" for d in (0.0,0.05,0.10,0.18)))
    for k, F in SPEC.items():
        print(f"  {k:<30} fire={float((sco(F)>tau).mean()):.4f}")
