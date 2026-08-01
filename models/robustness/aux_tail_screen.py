"""T4 — the cheap screen for FUTURE_WORK §3.1 aux-head candidates.

Scores a trained aux head (an ``--aux-ckpt`` .npz from ``build_v6_raw88.py``)
against the pre-registered grid in ``AUX_TAIL_OBJECTIVE_PLAN.md`` §3-T4, so that
a full ``deployment_readiness`` run is spent only on a candidate that already
looks like it clears the promotion criteria.

WHY SCREENING ON THE AUX HEAD ALONE IS SOUND HERE (and where it is not)
----------------------------------------------------------------------
The grafted model ORs the aux gate with the frozen v5 CNN's own decision, so an
aux-only fire rate is a strict LOWER bound on the grafted flag rate. On AM-CPA
that bound is tight: the frozen v5 CNN is measurably blind across the entire
depth range (0.0005-0.0063 at every depth including 0.20, statistically
indistinguishable from its own 0.0026 benign floor -- ``AMCPA_LOW_DEPTH_
FRONTIER_RESULT.md`` §2 "v5 contrast"). On the benign floor the graft can only
ADD fires, so aux-only is again the optimistic side. **This is a screen, not a
measurement of the bars.** Every bar is scored on the real grafted model at T6.

All data here is SYNTHETIC. Eval-side generators are used for MEASUREMENT ONLY
and are never fitted against.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np

from models.robustness.amcpa_family import gen_amcpa          # MEASUREMENT ONLY
from models.robustness.pjdl_eval import gen_pjdl              # MEASUREMENT ONLY
from models.robustness.triage_band_verify import sliding_rate, tumbling_rate
from models.robustness.vripple_specificity import gen_vripple  # MEASUREMENT ONLY
from models.training_data.generate_dataset import batch_power_features

REPORT = Path("models/robustness/reports/aux_tail_screen.json")
FEATURE_VERSION = 2
N = 2000
SEED = 20260720            # the AM-CPA probe seed the published gate uses
SPEC_SEED = 20260801       # this study's own seed for the specificity cohorts

# ---- PRE-REGISTERED GRID (fixed before any candidate was trained) -----------
DEPTHS = (0.05, 0.06, 0.07, 0.08, 0.10, 0.14, 0.18, 0.22, 0.50)
B_DEPTH = 2048
B_BENIGN = 8192            # ledger trap P3: a tail rate needs B >= 4096
# 0.036 is not a round number and is not a choice: it is where the DEPLOYED v6
# gate actually sits. Its tau=1.9369 is the 0.980 quantile of the legacy
# benign+clean-carrier pool, which is 57% near-positives (ledger P2), so the
# deployed benign FP budget is 0.03600 [0.03190, 0.04047], not 0.02. Comparing
# candidates at any other budget compares them against a v6 that does not exist.
FP_BUDGETS = (0.036, 0.020, 0.010, 0.005)
DEPLOYED_TAU = 1.9369          # anchor: reproduces the published v6 aux numbers
WIN_SIZE, WIN_THRESH = 10, 3          # the deployed ZT_WINDOW_ALERT=10:3


def cp_interval(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Clopper-Pearson exact 95% interval for k/n."""
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def load_head(ckpt_path: str):
    """Rebuild the aux score function from a build_v6_raw88 checkpoint.

    Capacity and the F1a square expansion are INFERRED from the stored weights
    (ledger trap: a probe that hardcodes Dense(32) silently mis-screens a
    different head). Returns (score_fn_on_raw88, cal_pool).
    """
    import contextlib, io
    with contextlib.redirect_stderr(io.StringIO()):
        from tensorflow.keras import layers, models

    ck = np.load(ckpt_path)
    mu, sd = ck["mu"], ck["sd"]
    n_w = sum(1 for f in ck.files if f.startswith("w"))
    ws = [ck[f"w{i}"] for i in range(n_w)]
    aux_dim = int(ws[0].shape[0])
    square = aux_dim == 176
    hidden = [int(w.shape[1]) for w in ws[0::2][:-1]]
    ls = [layers.Input((aux_dim,))]
    ls += [layers.Dense(h, activation="relu") for h in hidden]
    ls += [layers.Dense(1)]
    aux = models.Sequential(ls)
    aux.set_weights(ws)
    cal = ck["cal_pool"] if "cal_pool" in ck.files else None

    def expand(F):
        F = np.asarray(F, "float32")
        return np.concatenate([F, F * F], axis=1).astype("float32") if square else F

    def score(F):
        return aux.predict((expand(F) - mu) / sd, verbose=0).ravel().astype("float64")

    meta = {"aux_dim": aux_dim, "square": square, "hidden": hidden}
    return score, cal, meta


def feats(raw):
    return batch_power_features(raw, FEATURE_VERSION).astype("float32")


_LOCAL_CAL = None
def local_cal_pool():
    """The F2 held-out benign-only calibration pool, rebuilt here for checkpoints
    that predate ``--tau-benign-fp`` (the deployed ``_v6_auxhead_det.npz`` is one).

    Deliberately a re-derivation, not a second definition: it uses the same seeds
    as ``build_v6_raw88.build_cal_pool`` and ``screen()`` asserts it is
    bit-identical to the stored pool whenever a checkpoint carries one. It is
    TRAINING-side data (the gen_normal substrate plus the benign families) and is
    never fitted against -- it only sets tau."""
    global _LOCAL_CAL
    if _LOCAL_CAL is None:
        from models.training_data.generate_dataset import _base
        import models.training_v2.data as D
        rcal = np.random.default_rng(SEED + 90001)
        chunks, done = [], 0
        while done < 6000:
            b = min(500, 6000 - done)
            chunks.append(feats(_base(b, N, rcal, 1.6, 0.35))); done += b
        Xcal, ycal, _ = D.build_feature_pool(1500, SEED + 90002, augment=False,
                                             families=True,
                                             feature_version=FEATURE_VERSION,
                                             benign_families=D.BENIGN_FAMILIES_V5)
        _LOCAL_CAL = np.concatenate(
            [np.concatenate(chunks), Xcal[ycal == 0].astype("float32")])
    return _LOCAL_CAL


def build_cohorts() -> dict[str, np.ndarray]:
    """Eval-side measurement cohorts. Fixed seeds, so every candidate in a run
    is scored on byte-identical data."""
    out = {}
    for d in DEPTHS:
        out[f"amcpa_d{d:.2f}"] = feats(
            gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), d))
    # depth 0.0 degenerates to a pure benign control while consuming the same
    # RNG draws -- this is the AM-5 population.
    out["benign_d0.00"] = feats(
        gen_amcpa(B_BENIGN, N, np.random.default_rng(SEED), 0.0))
    rv = np.random.default_rng(SPEC_SEED)
    for sev in (0.5, 1.0, 1.5, 2.0):
        out[f"vripple_sev{sev}"] = feats(gen_vripple(1024, N, rv, severity=sev))
    out["pjdl"] = feats(gen_pjdl(1024, N, rv))
    from models.training_v2.data import ben_supply
    out["ben_supply"] = feats(ben_supply(1024, N, rv))
    return out


def screen(ckpt_path: str, tag: str, cohorts: dict[str, np.ndarray]) -> dict:
    score, cal, meta = load_head(ckpt_path)
    if cal is None:
        cal = local_cal_pool()          # pre-F2 checkpoint (e.g. the deployed det head)
        meta["cal_pool"] = "rebuilt locally (ckpt predates --tau-benign-fp)"
    else:
        same = np.array_equal(cal, local_cal_pool())
        meta["cal_pool"] = f"from ckpt; matches local rebuild: {same}"
        assert same, "stored and rebuilt calibration pools differ -- seeds drifted"
    s_cal = score(cal)
    scored = {k: score(v) for k, v in cohorts.items()}

    rows = {}
    # The anchor row is the DEPLOYED tau, not an FP budget. For the deployed head
    # it must reproduce the published aux numbers (d0.10 0.9570 / d0.05 0.3330);
    # that is the gate proving this screen is a faithful proxy, not a new metric.
    for fp in ("anchor_deployed_tau",) + FP_BUDGETS:
        anchor = fp == "anchor_deployed_tau"
        tau = DEPLOYED_TAU if anchor else float(np.quantile(s_cal, 1.0 - fp))
        per = {}
        for name, s in scored.items():
            mask = s > tau
            k, n = int(mask.sum()), int(mask.size)
            lo, hi = cp_interval(k, n)
            per[name] = {
                "rate": k / n, "k": k, "n": n, "ci95": [lo, hi],
                "win_sliding": sliding_rate(mask, WIN_SIZE, WIN_THRESH),
                "win_tumbling": tumbling_rate(mask, WIN_SIZE, WIN_THRESH),
            }
        kc = int((s_cal > tau).sum())
        rows[fp if anchor else f"{fp:.3f}"] = {
            "tau": tau,
            "heldout_benign_fp": kc / len(s_cal),
            "heldout_benign_ci95": list(cp_interval(kc, len(s_cal))),
            "cohorts": per,
        }
    return {"tag": tag, "ckpt": ckpt_path, "head": meta, "fp_budgets": rows}


def fmt(res: dict) -> str:
    """One block per FP budget. d0.10 and d0.05 carry the bars; d0.05-0.08 is
    the steep region AMCPA_LOW_DEPTH_FRONTIER_RESULT.md §6 says to aim at."""
    out = [f"\n=== {res['tag']}  head={res['head']}"]
    for fp, r in res["fp_budgets"].items():
        out.append(f"\n  FP budget {fp}  tau={r['tau']:.4f}  "
                   f"held-out benign FP={r['heldout_benign_fp']:.5f}")
        out.append(f"    {'cohort':<18}{'rate':>9}{'95% CI':>20}{'win10:3':>10}")
        for name, c in r["cohorts"].items():
            lo, hi = c["ci95"]
            ci = "[%.4f, %.4f]" % (lo, hi)
            out.append(f"    {name:<18}{c['rate']:>9.4f}{ci:>20}"
                       f"{c['win_sliding']:>10.4f}")
    return "\n".join(out)


def frontier(ckpts: list[str], out_path: str) -> dict:
    """The decisive comparison: detection vs the EVAL benign control rate.

    A comparison at matched *held-out training-side* benign FP is NOT a valid
    ROC comparison for these bars, because the bar (AM-5) and the readiness
    benign fires are measured on a DIFFERENT population -- the gen_amcpa
    depth-0.0 control, i.e. the plain gen_normal substrate without the benign
    families. The two populations rank heads differently, so a head can look
    much better on one axis and identical on the other. This sweeps tau finely
    and reports detection as a function of the eval benign rate, which is the
    axis the bars are written on.

    Calibrating tau on eval data would be eval peeking and is NOT what this is:
    no candidate is selected or thresholded for promotion here. This is a
    read-out of an ROC that already exists, used to answer "does head A dominate
    head B" -- the deployable tau still comes from the held-out benign pool.
    """
    rv = np.random.default_rng(SPEC_SEED)
    coh = {
        "benign_d0.00": feats(gen_amcpa(B_BENIGN, N, np.random.default_rng(SEED), 0.0)),
        "amcpa_d0.05": feats(gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), 0.05)),
        "amcpa_d0.08": feats(gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), 0.08)),
        "amcpa_d0.10": feats(gen_amcpa(B_DEPTH, N, np.random.default_rng(SEED), 0.10)),
        "pjdl": feats(gen_pjdl(1024, N, rv)),
    }
    # Read tau off the eval benign scores themselves so the grid lands on exact
    # benign rates -- the same operating points for every head, by construction.
    targets = (0.0200, 0.0100, 0.0055, 0.0030, 0.0011, 0.0005, 0.0000)
    out = []
    for spec in ckpts:
        tag, _, path = spec.partition("=")
        score, _, meta = load_head(path)
        s = {k: score(v) for k, v in coh.items()}
        sb = np.sort(s["benign_d0.00"])[::-1]
        rows = []
        for t in targets:
            k = int(round(t * len(sb)))
            tau = float(sb[0] + 1e-6) if k == 0 else float(sb[k - 1])
            r = {"target_benign": t,
                 "benign_actual": float((s["benign_d0.00"] > tau).mean()),
                 "tau": tau}
            for c in ("amcpa_d0.05", "amcpa_d0.08", "amcpa_d0.10", "pjdl"):
                mask = s[c] > tau
                r[c] = float(mask.mean())
                r[c + "_win"] = sliding_rate(mask, WIN_SIZE, WIN_THRESH)
            rows.append(r)
        out.append({"tag": tag, "head": meta, "rows": rows})
        print(f"\n=== {tag}   (detection vs EVAL benign control rate) ===")
        print(f"{'benign':>9}{'tau':>9}{'d0.05':>9}{'d0.08':>9}{'d0.10':>9}"
              f"{'d0.05win':>10}{'d0.10win':>10}{'pjdl':>9}")
        for r in rows:
            print(f"{r['benign_actual']:>9.4f}{r['tau']:>9.3f}"
                  f"{r['amcpa_d0.05']:>9.4f}{r['amcpa_d0.08']:>9.4f}"
                  f"{r['amcpa_d0.10']:>9.4f}{r['amcpa_d0.05_win']:>10.4f}"
                  f"{r['amcpa_d0.10_win']:>10.4f}{r['pjdl']:>9.4f}")
    Path(out_path).write_text(json.dumps(
        {"note": frontier.__doc__, "b_benign": B_BENIGN, "b_depth": B_DEPTH,
         "window": [WIN_SIZE, WIN_THRESH], "results": out}, indent=2),
        encoding="utf-8")
    print(f"\nwrote {out_path}")
    return {"results": out}


def main() -> int:
    assert not os.environ.get("ZT_TRIAGE_BAND"), "ZT_TRIAGE_BAND must be unset"
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", action="append", required=True,
                    help="tag=path/to/aux_ckpt.npz (repeatable)")
    ap.add_argument("--out", default=str(REPORT))
    ap.add_argument("--frontier", action="store_true",
                    help="sweep tau against the EVAL benign control rate instead "
                         "of the held-out budget grid (the ROC comparison)")
    args = ap.parse_args()

    if args.frontier:
        frontier(args.ckpt, args.out)
        return 0

    print("building measurement cohorts (SYNTHETIC) ...")
    cohorts = build_cohorts()
    results = []
    for spec in args.ckpt:
        tag, _, path = spec.partition("=")
        res = screen(path, tag, cohorts)
        results.append(res)
        print(fmt(res))
    Path(args.out).write_text(json.dumps(
        {"grid": {"depths": list(DEPTHS), "b_depth": B_DEPTH,
                  "b_benign": B_BENIGN, "fp_budgets": list(FP_BUDGETS),
                  "window": [WIN_SIZE, WIN_THRESH], "seed": SEED},
         "results": results}, indent=2), encoding="utf-8")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
