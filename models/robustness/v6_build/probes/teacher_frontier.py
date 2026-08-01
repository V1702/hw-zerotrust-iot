"""Is the gap the STUDENT's or was the TEACHER never that good on this axis?

`V6_AUX_GATE_LEDGER.md` §2.4 records an HGB tree ensemble reaching d0.05 0.3232 /
d0.10 0.9761 at eval-benign 0.0000 and 0.6167 / 0.9976 at eval-benign 0.0059 --
far above every dense head. `aux_tail_screen.py --frontier` shows the distilled
head landing on the SAME frontier as the deployed 32-unit head, i.e. the
distillation transferred nothing.

Two very different explanations, and the plan's stuck protocol forbids picking
one without measuring:
  (a) the teacher reproduces here -> distillation failed to transfer -> the
      head class is the limit (the ledger's pre-registered KILL), or
  (b) the teacher does NOT reproduce on this pool -> the §2.4 counterexample is
      pool-specific and the "provably reachable" claim needs qualifying.

So: fit HGB on EXACTLY the pool build_v6_raw88.train_aux() builds, and read it
out on EXACTLY the axis aux_tail_screen.frontier() uses. Training-side data only
for the fit; eval-side used for measurement only. SYNTHETIC throughout.

    python -m models.robustness.v6_build.probes.teacher_frontier
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

import models.training_v2.data as D
from models.robustness.amcpa_family import gen_amcpa          # MEASUREMENT ONLY
from models.robustness.aux_tail_screen import local_cal_pool, sliding_rate
from models.robustness.pjdl_eval import gen_pjdl              # MEASUREMENT ONLY
from models.training_data.generate_dataset import batch_power_features

FV = 2
SEED = 20260720                     # build_v6_raw88.SEED
BAND = (0.05, 0.30)
N = D.TRACE_LEN
B_BENIGN, B_DEPTH = 8192, 2048
TARGETS = (0.0200, 0.0100, 0.0055, 0.0030, 0.0011, 0.0005, 0.0000)
OUT = Path("models/robustness/reports/aux_teacher_frontier.json")

feats = lambda raw: batch_power_features(raw, FV).astype("float32")


def pool(gen, N_):
    xs, done = [], 0
    while done < N_:
        b = min(500, N_ - done); xs.append(feats(gen(b))); done += b
    return np.concatenate(xs)


def build_training_pool():
    """Byte-identical to build_v6_raw88.train_aux()'s default pool."""
    rga = np.random.default_rng(SEED + 5)
    pos = lambda b: D.randomize_raw(D.fam_amcpa(b, N, rga, depth_range=BAND),
                                    rga, noise_max=D.AMCPA_NOISE_MAX)
    cc = lambda b: D.randomize_raw(D.fam_amcpa(b, N, rga, depth_range=(0.0, 0.03)),
                                   rga, noise_max=D.AMCPA_NOISE_MAX)
    Fpos, Fcc = pool(pos, 12000), pool(cc, 8000)
    Xall, yall, _ = D.build_feature_pool(3000, SEED + 6, augment=True, families=True,
                                         feature_version=FV, color_prob=0.20,
                                         benign_lowpass_prob=0.25,
                                         benign_families=D.BENIGN_FAMILIES_V5)
    Fbn = Xall[yall == 0].astype("float32")
    Fat = Xall[(yall >= 1) & (yall <= 7)].astype("float32")
    Xcl, ycl, _ = D.build_feature_pool(3000, SEED + 41, augment=False, families=True,
                                       feature_version=FV,
                                       benign_families=D.BENIGN_FAMILIES_V5)
    Fbnc = Xcl[ycl == 0].astype("float32")
    Eneg = np.concatenate([Fbn, Fbnc, Fat, Fcc])
    X = np.concatenate([Fpos, Eneg])
    y = np.r_[np.ones(len(Fpos)), np.zeros(len(Eneg))]
    return X, y


def main() -> int:
    from sklearn.ensemble import HistGradientBoostingClassifier

    print("building the training pool (identical to build_v6_raw88) ...")
    X, y = build_training_pool()
    mu, sd = X.mean(0), X.std(0) + 1e-9
    zf = lambda E: (E - mu) / sd
    # Same 85/15 split the build script uses, so the teacher sees the same rows
    # the student's teacher-signal was fitted on.
    rng = np.random.default_rng(SEED + 8)
    p = rng.permutation(len(X)); k = int(0.85 * len(X))
    print(f"fitting HGB(400) on {k} rows ...")
    hgb = HistGradientBoostingClassifier(
        max_iter=400, random_state=SEED % (2 ** 31)).fit(zf(X)[p[:k]], y[p[:k]])
    sco = lambda F: hgb.decision_function(zf(F)).ravel()

    rv = np.random.default_rng(20260801)
    coh = {
        "benign_d0.00": feats(gen_amcpa(B_BENIGN, N, np.random.default_rng(SEED), 0.0)),
        "amcpa_d0.05": feats(gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), 0.05)),
        "amcpa_d0.08": feats(gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), 0.08)),
        "amcpa_d0.10": feats(gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), 0.10)),
        "pjdl": feats(gen_pjdl(1024, N, rv)),
    }
    s = {c: sco(v) for c, v in coh.items()}
    s_cal = sco(local_cal_pool())          # the held-out benign axis, for contrast

    sb = np.sort(s["benign_d0.00"])[::-1]
    rows = []
    print(f"\n=== HGB TEACHER (400 trees)  detection vs EVAL benign control ===")
    print(f"{'benign':>9}{'tau':>9}{'d0.05':>9}{'d0.08':>9}{'d0.10':>9}"
          f"{'d0.05win':>10}{'pjdl':>9}{'heldout':>9}")
    for t in TARGETS:
        kk = int(round(t * len(sb)))
        tau = float(sb[0] + 1e-6) if kk == 0 else float(sb[kk - 1])
        r = {"target_benign": t, "tau": tau,
             "benign_actual": float((s["benign_d0.00"] > tau).mean()),
             "heldout_benign": float((s_cal > tau).mean())}
        for c in ("amcpa_d0.05", "amcpa_d0.08", "amcpa_d0.10", "pjdl"):
            m = s[c] > tau
            r[c] = float(m.mean()); r[c + "_win"] = sliding_rate(m, 10, 3)
        rows.append(r)
        print(f"{r['benign_actual']:>9.4f}{tau:>9.3f}{r['amcpa_d0.05']:>9.4f}"
              f"{r['amcpa_d0.08']:>9.4f}{r['amcpa_d0.10']:>9.4f}"
              f"{r['amcpa_d0.05_win']:>10.4f}{r['pjdl']:>9.4f}"
              f"{r['heldout_benign']:>9.4f}")

    OUT.write_text(json.dumps({"teacher": "HistGradientBoosting(max_iter=400)",
                               "pool": "build_v6_raw88.train_aux default",
                               "data_provenance": "synthetic",
                               "b_benign": B_BENIGN, "b_depth": B_DEPTH,
                               "rows": rows}, indent=2), encoding="utf-8")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
