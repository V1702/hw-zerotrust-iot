"""TRUE ART-PGD G3 scorer for checkpoint selection (proxy PGD under-attacks).

ENG_NOTES Phase-B: the manual PGD proxy in quick_gates/select_adv_ckpt is
measurably WEAKER than ART's ProjectedGradientDescent and is unreliable for the
G3 gate. This scorer runs the REAL ART attack (same construction as the A.1
harness fgsm_pgd_sweep) at the PROXY seed (never the eval seed) and reports the
strict evasion rate, attack-hiding rate and flip destinations per checkpoint.

Usage:
    python -m models.training_v2.art_pgd_score --pattern "models/trained/_v3_adv_ep*.keras"
"""
from __future__ import annotations

import argparse
import glob
import json

import numpy as np

from models.training_v2.quick_gates import PROXY_SEED, tiled, _tf


def score(path: str, seed: int = PROXY_SEED, per_class: int = 150,
          eps: float = 0.1, cap: int = 300) -> dict:
    tf = _tf()  # noqa: F841
    from art.attacks.evasion import ProjectedGradientDescent
    from models.robustness.art_wrapper import (make_eval_set,
                                               feature_clip_values,
                                               build_art_classifier,
                                               ATTACK_CLASSES)
    X, y = make_eval_set(per_class=per_class, seed=seed)
    clf, wrapper = build_art_classifier(path, clip_values=feature_clip_values(X))
    pred = clf.predict(X).argmax(1)
    correct = pred == y
    Xc, yc = X[correct][:cap], y[correct][:cap]
    pgd = ProjectedGradientDescent(estimator=clf, eps=eps, eps_step=eps / 4,
                                   max_iter=10, norm=np.inf,
                                   batch_size=256, verbose=False)
    ap = clf.predict(pgd.generate(x=Xc)).argmax(1)
    flip = ap != yc
    names = ATTACK_CLASSES + ["UNKNOWN"] * (clf.nb_classes - len(ATTACK_CLASSES))
    dest = {}
    for a, b in zip(yc[flip], ap[flip]):
        k = f"{names[a]}->{names[b]}"
        dest[k] = dest.get(k, 0) + 1
    atk = yc >= 1
    return {"ckpt": path, "n": int(len(yc)),
            "art_pgd01_evasion": round(float(flip.mean()), 4),
            "art_pgd01_hidden": round(float(np.mean(ap[atk] == 0)), 4),
            "flip_destinations": dict(sorted(dest.items(),
                                             key=lambda kv: -kv[1]))}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pattern", default="models/trained/_v3_adv_ep*.keras")
    ap.add_argument("--eps", type=float, default=0.1)
    args = ap.parse_args()
    for p in sorted(glob.glob(args.pattern)):
        print(json.dumps(score(p, eps=args.eps)), flush=True)
