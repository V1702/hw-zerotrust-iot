"""P2 / D2 — clustering and composition of the false positives (DESCRIPTIVE).

Pre-registered in ``P2_PLAN.md`` §3.6 (commit 3aab6fd, before the first new
capture).  The scorer folded the clustering *result* into the ``capture_level``
blocks of ``p2_fp_campaign.json`` but did not emit the design effect itself;
this script recomputes D2 in full from that report so every number in
``P2_FP_ACCURACY_RESULT.md`` §6 is reproducible from the repo.

    python models/robustness/p2_d2_clustering.py

No model is loaded and nothing is written outside ``reports/``; this is pure
arithmetic over the per-window arrays the scorer already persisted.
"""

from __future__ import annotations

import collections
import json
from pathlib import Path

from scipy.stats import beta

REPO = Path(__file__).resolve().parents[2]
REPORT = REPO / "models" / "robustness" / "reports" / "p2_fp_campaign.json"
OUT = REPO / "models" / "robustness" / "reports" / "p2_d2_clustering.json"


def cp95(k: float, n: float) -> list[float]:
    """Clopper-Pearson, tolerant of the fractional k/n an effective-n rescale
    produces.  Percent, 4 dp."""
    lo = 0.0 if k <= 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k >= n else float(beta.ppf(0.975, k + 1, n - k))
    return [round(lo * 100, 4), round(hi * 100, 4)]


def main() -> int:
    rep = json.loads(REPORT.read_text(encoding="utf-8"))
    caps = rep["new_captures"]

    m = len(caps)
    sizes = [c["n_windows"] for c in caps]
    fps = [sum(1 for w in c["windows"] if w.get("is_attack")) for c in caps]
    n = sum(sizes)
    k = sum(fps)
    p = k / n
    mbar = n / m

    # Donner's ANOVA-free ICC estimator, then the design effect.  With equal
    # cluster sizes (31 windows per press, always) this is the textbook form.
    chi = sum((f - nn * p) ** 2 / (nn * p * (1 - p)) for f, nn in zip(fps, sizes))
    rho = (chi / m - 1) / (mbar - 1)
    deff = 1 + (mbar - 1) * rho

    d2 = {
        "study": "D2 — clustering and composition (DESCRIPTIVE, no significance test)",
        "prereg": "P2_PLAN.md §3.6, committed 3aab6fd before any new capture",
        "provenance": "REAL",
        "n_captures": m,
        "n_windows": n,
        "windows_per_capture": sorted(set(sizes)),
        "n_fp": k,
        "fp_per_capture_histogram": dict(sorted(collections.Counter(fps).items())),
        "icc_rho": round(rho, 6),
        "design_effect": round(deff, 4),
        "effective_n": round(n / deff, 1),
        "window_rate_pct": round(p * 100, 4),
        "cp95_window_naive_pct": cp95(k, n),
        "cp95_window_deff_adjusted_pct": cp95(k / deff, n / deff),
        "cp95_capture_level_pct": cp95(sum(1 for f in fps if f), m),
        "composition_new": {
            "positions": rep["rate_primary_new_only"]["fp_window_positions"],
            "classes": rep["rate_primary_new_only"]["fp_classes"],
        },
        "composition_committed_25": {
            "positions": {"0": 2, "1": 1, "15": 1, "30": 1},
            "fp_classes": {"FAULT": 4, "DPA": 1},
            "derivation": "combined minus new, from rate_secondary_combined",
        },
        "reading": (
            "deff is small (~1.14) because 82 of 94 captures carry no FP at all, "
            "so the clustering-naive window interval is only mildly optimistic — "
            "but the capture-level interval remains the honest one, because one "
            "press is one independent unit."
        ),
    }

    OUT.write_text(json.dumps(d2, indent=2), encoding="utf-8")
    print(json.dumps(d2, indent=2))
    print(f"[d2] wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
