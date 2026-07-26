"""Probe 3: (a) does the HGB win survive tau calibrated WITHOUT touching eval
data, and (b) can a GRAFTABLE differentiable head (1-2 hidden Dense layers,
i.e. what V2Trainer.graft_aux can fold) reach the same operating point via
distillation?  Fit = training-side only. Eval-side used for MEASUREMENT only.
"""
import numpy as np
from models.training_data.generate_dataset import batch_power_features, _base
import models.training_v2.data as D
from models.robustness.amcpa_family import gen_amcpa   # MEASUREMENT ONLY

n = D.TRACE_LEN; FV = 2; SEED = 20260720
rga = np.random.default_rng(SEED + 5)
feats = lambda raw: batch_power_features(raw, FV).astype("float32")


def pool(fn, N, bs=500):
    out, done = [], 0
    while done < N:
        b = min(bs, N - done); out.append(feats(fn(b))); done += b
    return np.concatenate(out)


pos_raw = lambda band: (lambda b: D.randomize_raw(
    D.fam_amcpa(b, n, rga, depth_range=band), rga, noise_max=D.AMCPA_NOISE_MAX))

print("pools ...")
Fpos = pool(pos_raw((0.05, 0.30)), 8000)
Fcc = pool(pos_raw((0.0, 0.03)), 5000)
Xall, yall, _ = D.build_feature_pool(1500, SEED + 6, augment=True, families=True,
                                     feature_version=FV, color_prob=0.20,
                                     benign_lowpass_prob=0.25,
                                     benign_families=D.BENIGN_FAMILIES_V5)
Fbn = Xall[yall == 0].astype("float32")
Fat = Xall[(yall >= 1) & (yall <= 7)].astype("float32")
Xcl, ycl, _ = D.build_feature_pool(1500, SEED + 41, augment=False, families=True,
                                   feature_version=FV,
                                   benign_families=D.BENIGN_FAMILIES_V5)
Fbnc = Xcl[ycl == 0].astype("float32")
Eneg = np.concatenate([Fbn, Fbnc, Fat, Fcc])

# HELD-OUT training-side benign calibration pool (plain gen_normal substrate,
# same thing deployment_readiness's benign class is) — never used for fitting.
rcal = np.random.default_rng(SEED + 90001)
Fcal = pool(lambda b: _base(b, n, rcal, 1.6, 0.35), 8000)

B = 2048
EV = {d: feats(gen_amcpa(B, n, np.random.default_rng(SEED), d))
      for d in (0.0, 0.05, 0.10, 0.18, 0.50)}

from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.neural_network import MLPRegressor

X = np.concatenate([Fpos, Eneg]); y = np.r_[np.ones(len(Fpos)), np.zeros(len(Eneg))]
sc = StandardScaler().fit(X); Z = sc.transform(X)
hgb = HistGradientBoostingClassifier(max_iter=400).fit(Z, y)


def report(name, sco):
    scal = sco(Fcal)
    print(f"\n{name}")
    print(f"{'calib':>14}{'tau':>9}{'evalben':>9}{'d0.05':>8}{'d0.10':>8}{'d0.18':>8}{'d0.50':>8}")
    for q in (0.980, 0.990, 0.995, 0.999, 1.0):
        tau = float(np.quantile(scal, q)) if q < 1.0 else float(scal.max())
        row = [f"{(sco(EV[d]) > tau).mean():.4f}" for d in (0.0, 0.05, 0.10, 0.18, 0.50)]
        lbl = f"benq{q}" if q < 1.0 else "benmax"
        print(f"{lbl:>14}{tau:>9.3f}{row[0]:>9}{row[1]:>8}{row[2]:>8}{row[3]:>8}{row[4]:>8}")


report("HGB (400 trees) — tau on HELD-OUT training-side benign",
       lambda F: hgb.decision_function(sc.transform(F)).ravel())

# ---- distill HGB into graftable dense heads ----
t = hgb.decision_function(Z)
for hid in [(32,), (64, 32)]:
    reg = MLPRegressor(hid, max_iter=600, random_state=0, early_stopping=True)
    reg.fit(Z, t)
    r2 = reg.score(Z, t)
    report(f"distilled MLP{hid} (graftable)  R2={r2:.4f}",
           lambda F, reg=reg: reg.predict(sc.transform(F)).ravel())
