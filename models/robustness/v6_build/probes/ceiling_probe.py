"""READ-ONLY separability-ceiling probe for the v6 aux gate.

Question: is the benign-FP vs depth-0.10 AM-CPA frontier a property of the
88-dim FEATURE SPACE (Bayes-limited), or of the HID=32 MLP + band-mixed BCE
objective the v6 build happens to use?

Method: fit strong learners on TRAINING-SIDE generators only (benign _base vs
fam_amcpa at FIXED depth), measure TPR at benign FPR budgets on a held-out
split. No eval generator is fitted; nothing is written to the repo.
"""
import numpy as np, sys
from models.training_data.generate_dataset import _base, batch_power_features
import models.training_v2.data as D

N = 6000
n = D.TRACE_LEN
FV = 2
rng = np.random.default_rng(20260723)


def feats(raw):
    return batch_power_features(raw, FV).astype("float32")


def pool(fn, N, bs=500):
    out = []
    done = 0
    while done < N:
        b = min(bs, N - done)
        out.append(feats(fn(b)))
        done += b
    return np.concatenate(out)


ben = pool(lambda b: _base(b, n, rng, 1.6, 0.35), N)
pos = {d: pool(lambda b, d=d: D.fam_amcpa(b, n, rng, depth_range=(d, d)), N)
       for d in (0.05, 0.10)}

# also: aug-free "clean carrier" 0.0-0.03 not needed; keep the probe minimal.

from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.preprocessing import StandardScaler

half = N // 2


def evaluate(name, clf, d, extra=None):
    Xtr = np.concatenate([ben[:half], pos[d][:half]])
    ytr = np.r_[np.zeros(half), np.ones(half)]
    Xte_b, Xte_p = ben[half:], pos[d][half:]
    sc = StandardScaler().fit(Xtr)
    clf.fit(sc.transform(Xtr), ytr)
    sb = clf.decision_function(sc.transform(Xte_b))
    sp = clf.decision_function(sc.transform(Xte_p))
    row = [name, f"d={d:.2f}"]
    for fpr in (0.01, 0.005, 0.002, 0.001):
        tau = np.quantile(sb, 1 - fpr)
        row.append(f"TPR@FPR{fpr:g}={float((sp > tau).mean()):.3f}")
    # AUC
    from sklearn.metrics import roc_auc_score
    auc = roc_auc_score(np.r_[np.zeros(len(sb)), np.ones(len(sp))], np.r_[sb, sp])
    row.append(f"AUC={auc:.5f}")
    print("  " + "  ".join(row))


print(f"pools: benign={len(ben)}  pos={ {k: len(v) for k, v in pos.items()} }")
for d in (0.10, 0.05):
    evaluate("logreg  ", LogisticRegression(max_iter=5000, C=1.0), d)
    evaluate("hgb     ", HistGradientBoostingClassifier(max_iter=300,
                                                        learning_rate=0.1), d)

# --- single-descriptor baselines: which raw dims carry the signal? ---
from sklearn.metrics import roc_auc_score
d = 0.10
lab = np.r_[np.zeros(N), np.ones(N)]
X = np.concatenate([ben, pos[d]])
aucs = np.array([roc_auc_score(lab, X[:, j]) for j in range(X.shape[1])])
order = np.argsort(-np.abs(aucs - 0.5))[:10]
print("\ntop-10 single-feature AUCs vs depth-0.10 (dim: auc)")
names = ([f"fft{j}" for j in range(64)] + [f"dwt{j}" for j in range(8)]
         + ["mean", "std", "skew", "kurt", "rms", "peak", "crest", "shape"]
         + ["tot_log_e", "flatness", "slope", "centroid", "spread", "low",
            "high", "comb_ac"])
for j in order:
    print(f"  {j:3d} {names[j]:<10} {aucs[j]:.4f}")
