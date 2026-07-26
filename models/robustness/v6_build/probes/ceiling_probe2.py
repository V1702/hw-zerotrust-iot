"""Probe 2: does the benign-FP / depth-0.10 frontier move with a BETTER SCORE
FUNCTION on the same 88 dims?

Protocol mirrors the v6 build exactly: fit on TRAINING-SIDE generators only
(fam_amcpa positives + benign/clean-carrier/attack negatives), then MEASURE on
the eval-side gen_amcpa cohorts (same protocol eval_amcpa_gate uses). Nothing
is fitted on eval data; nothing is written to the repo.

Levers isolated:
  band (0.05,0.30)  vs  low-band (0.05,0.12)      <- training-band mismatch
  linear / MLP32 / MLP128 / HGB                   <- capacity + objective
"""
import numpy as np
from models.training_data.generate_dataset import batch_power_features
import models.training_v2.data as D
from models.robustness.amcpa_family import gen_amcpa   # MEASUREMENT ONLY

n = D.TRACE_LEN
FV = 2
SEED = 20260720
rga = np.random.default_rng(SEED + 5)


def feats(raw):
    return batch_power_features(raw, FV).astype("float32")


def pool(fn, N, bs=500):
    out, done = [], 0
    while done < N:
        b = min(bs, N - done)
        out.append(feats(fn(b)))
        done += b
    return np.concatenate(out)


def pos_raw(band):
    return lambda b: D.randomize_raw(
        D.fam_amcpa(b, n, rga, depth_range=band), rga,
        noise_max=D.AMCPA_NOISE_MAX)


print("building training-side pools ...")
Fpos_band = pool(pos_raw((0.05, 0.30)), 8000)
Fpos_low = pool(pos_raw((0.05, 0.12)), 8000)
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
print(f"  pos_band={len(Fpos_band)} pos_low={len(Fpos_low)} neg={len(Eneg)}")

# ---- eval-side measurement cohorts (measurement only, never fitted) ----
B = 2048
PROBE_SEED = 20260720
EV = {}
for d in (0.0, 0.05, 0.10, 0.18):
    r = np.random.default_rng(PROBE_SEED)
    EV[d] = feats(gen_amcpa(B, n, r, d))

from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.ensemble import HistGradientBoostingClassifier


def run(name, mk, Fpos):
    X = np.concatenate([Fpos, Eneg])
    y = np.r_[np.ones(len(Fpos)), np.zeros(len(Eneg))]
    sc = StandardScaler().fit(X)
    clf = mk()
    clf.fit(sc.transform(X), y)

    def sco(F):
        Z = sc.transform(F)
        if hasattr(clf, "decision_function"):
            return clf.decision_function(Z).ravel()
        return clf.predict_proba(Z)[:, 1]

    s0 = sco(EV[0.0])
    out = [f"{name:<22}"]
    for budget in (0.005, 0.002, 0.0):
        # tau chosen on the EVAL BENIGN CONTROL at the stated fire budget
        k = int(np.floor(budget * len(s0)))
        tau = np.sort(s0)[len(s0) - 1 - k] + 1e-9 if k >= 0 else s0.max()
        tau = np.partition(s0, len(s0) - 1 - k)[len(s0) - 1 - k] + 1e-9
        r10 = float((sco(EV[0.10]) > tau).mean())
        r05 = float((sco(EV[0.05]) > tau).mean())
        r18 = float((sco(EV[0.18]) > tau).mean())
        out.append(f"| fire<={budget:<5g} d18={r18:.3f} d10={r10:.3f} d05={r05:.3f}")
    print("  ".join(out))


print("\nMEASURED ON EVAL-SIDE gen_amcpa (B=2048); tau set on the depth-0 benign control")
print("target: d10 >= 0.90 with 0 benign fires\n")
for label, Fp in (("band(.05,.30)", Fpos_band), ("low(.05,.12)", Fpos_low)):
    run(f"logreg {label}", lambda: LogisticRegression(max_iter=8000, C=1.0), Fp)
    run(f"mlp32 {label}",
        lambda: MLPClassifier((32,), max_iter=400, random_state=0), Fp)
    run(f"mlp128x2 {label}",
        lambda: MLPClassifier((128, 64), max_iter=400, random_state=0), Fp)
    run(f"hgb {label}",
        lambda: HistGradientBoostingClassifier(max_iter=400), Fp)
