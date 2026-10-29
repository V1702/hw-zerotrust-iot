"""Snapshot-interval bias study (config/r3_snapshot_bias.json): cell list + analysis.

    python vlsi/r3/tb/cdc/snap_bias.py cells      # writes build/bias/cells.txt for run_snap_bias.sh
    python vlsi/r3/tb/cdc/snap_bias.py analyze    # parses build/bias/*.log -> results/r3/<sha>_<ts>_snapshot_bias.json

Measure (pre-registered): per op, B0 - (112*S - C); per sampled interval, x[r] - (8*S - C/14)
(S = counts per clk over the 16 rings, C = the static end-clip of the bench's fixed request/gate
crossing skews, both printed by the bench; C = 0 in the noskew reference). Ops with any 16'hFFFF window (fail closed) are counted
and excluded from the means. SE = the larger of the plain and the batch-means (batches of 50) SE.
"""
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
CFG = ROOT / "config" / "r3_snapshot_bias.json"
B = Path(__file__).resolve().parent / "build" / "bias"


def cells(cfg):
    out = []
    g = cfg["grid"]
    for rtl, ratios, sp_names, ops in (
            ("fixed", g["ratios"], list(g["spacings"]), g["ops_main"]),
            ("noskew", cfg["reference"]["ratios"], list(g["spacings"]), cfg["reference"]["ops"]),
            *[(m, cfg["mutation_controls"]["ratios"], list(g["spacings"]), cfg["mutation_controls"]["ops"])
              for m in cfg["mutation_controls"]["variants"]]):
        for r in ratios:
            for cm in (0, 1):
                for sp in sp_names:
                    s = g["spacings"][sp]
                    out.append((f"{rtl}_{sp}_cm{cm}_r{r}", rtl, r, cm, s["sched"], s["gap"], ops))
    for r in g["ratios"]:
        for cm in (0, 1):
            for gap in g["gap_sweep"]["gaps"]:
                out.append((f"fixed_gap{gap}_cm{cm}_r{r}", "fixed", r, cm, 0, gap, g["gap_sweep"]["ops"]))
    seed0 = cfg["grid"]["seed0"]
    return [(n, rtl, r, cm, sch, gap, ops, seed0 + i) for i, (n, rtl, r, cm, sch, gap, ops) in enumerate(out)]


def stats(v, batch=50):
    n = len(v)
    if n < 2:
        return {"n": n, "mean": v[0] if v else None, "se": None}
    m = sum(v) / n
    sd = math.sqrt(sum((a - m) ** 2 for a in v) / (n - 1))
    se = sd / math.sqrt(n)
    bm = [sum(v[i:i + batch]) / batch for i in range(0, n - batch + 1, batch)]
    if len(bm) >= 2:
        mb = sum(bm) / len(bm)
        se = max(se, math.sqrt(sum((a - mb) ** 2 for a in bm) / (len(bm) - 1)) / math.sqrt(len(bm)))
    return {"n": n, "mean": m, "sd": sd, "se": se, "ci95": [m - 1.96 * se, m + 1.96 * se]}


def parse(log):
    ops, meta, hist = [], None, {}
    for line in log.read_text().splitlines():
        if line.startswith("OPV "):
            ops.append([int(t) for t in line.split()[1:]])
        elif line.startswith("BIAS_CELL "):
            meta = dict(kv.split("=", 1) for kv in line.split()[1:])
        elif line.startswith("GATE_HIST"):
            hist = {int(a): int(b) for a, b in (t.split(":") for t in line.split()[1:])}
    if meta is None:
        raise SystemExit(f"{log.name}: no BIAS_CELL line (run incomplete or BIAS_TIMEOUT)")
    S, C = float(meta["S"]), float(meta["C"])
    good = [o for o in ops if 0xFFFF not in o]
    b0 = [sum(o) - (112 * S - C) for o in good]
    b0_raw = [sum(o) - 112 * S for o in good]
    win = [a - (8 * S - C / 14) for o in good for a in o]
    per_idx = [stats([o[r] - 8 * S for o in good])["mean"] for r in range(14)]
    return {"meta": meta, "ops": len(ops), "fail_closed_ops": len(ops) - len(good),
            "b0_bias": stats(b0), "b0_bias_uncorrected_mean": stats(b0_raw)["mean"], "end_clip_C": C,
            "window_bias": stats(win, batch=50 * 14),
            "window_bias_per_idx": per_idx, "gate_clks_hist": hist,
            "hs_max_clks": int(meta["hs_max_clks"]), "rings_stopped_gaps": int(meta["rings_stopped_gaps"])}


def judge(cfg, res):
    c = cfg["criterion"]
    r = c["ratio"]
    def b(name):
        m = res[name]["b0_bias"]["mean"]
        return float("nan") if m is None else m
    on_b2b = b(f"fixed_back_to_back_cm1_r{r}")
    others = {n: b(n) for n in (f"fixed_back_to_back_cm0_r{r}", f"fixed_single_op_cm0_r{r}",
                                 f"fixed_single_op_cm1_r{r}")}
    confirmed = on_b2b >= c["confirm_min_counts_per_op"] and all(
        abs(v) <= c["control_within_counts_per_op"] for v in others.values())
    mut = {}
    for m, rule in cfg["mutation_controls"]["detected_if"].items():
        cellv = {n: v["b0_bias"]["mean"] for n, v in res.items() if n.startswith(m + "_")
                 and (rule["cm"] is None or f"_cm{rule['cm']}_" in n)}
        mut[m] = {"cells": cellv, "detected": bool(cellv) and all(abs(v) >= rule["min_abs_counts_per_op"]
                                                                 for v in cellv.values())}
    void = not all(v["detected"] for v in mut.values())
    crit = [f"fixed_back_to_back_cm1_r{r}", *others]
    hw = {n: 1.96 * (res[n]["b0_bias"]["se"] or float("inf")) for n in crit}
    wide = [n for n, h in hw.items() if not h <= c["max_ci_half_width_counts_per_op"]]
    collided = {n: res[n]["fail_closed_ops"] for n in crit if res[n]["fail_closed_ops"]}
    ref = {n: v["b0_bias"]["mean"] for n, v in res.items() if n.startswith("noskew_")}
    ref_bad = [n for n, m in ref.items() if m is None or abs(m) > c["control_within_counts_per_op"]]
    verdict = ("VOID (a mutation was not detected)" if void else
               f"VOID (noskew reference not within +-{c['control_within_counts_per_op']}: {ref_bad})" if ref_bad else
               f"INCONCLUSIVE (fail-closed ops in criterion cells: {collided})" if collided else
               f"INCONCLUSIVE (CI too wide: {wide})" if wide else
               "CONFIRMED" if confirmed else "REFUTED")
    return {"ratio": r, "cm_on_back_to_back": on_b2b, "controls": others, "ci_half_widths": hw,
            "fail_closed_in_criterion_cells": collided, "noskew_reference": ref,
            "verdict": verdict, "mutation_controls": mut}


def main():
    cfg = json.loads(CFG.read_text())
    if sys.argv[1] == "cells":
        B.mkdir(parents=True, exist_ok=True)
        with open(B / "cells.txt", "w", newline="\n") as f:
            for n, rtl, r, cm, sch, gap, ops, seed in cells(cfg):
                f.write(f"{n} {rtl} +ratio={r} +cm={cm} +sched={sch} +gap={gap} +ops={ops} "
                        f"+warm={cfg['grid']['warm']} +seed={seed}\n")
        print(len(cells(cfg)), "cells")
        return
    res = {n: parse(B / f"{n}.log") for n, *_ in cells(cfg)}
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True).stdout.strip()
    out = {"check": "r3_snapshot_bias", "config": "config/r3_snapshot_bias.json", "git_sha": sha,
           "tier": cfg["tier"], "judgement": judge(cfg, res), "cells": res}
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    p = ROOT / "results" / "r3" / f"{sha}_{ts}_snapshot_bias.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    def fmt(x, f):                            # None: every op of the cell failed closed
        return "--" if x is None else format(x, f)
    for n, v in res.items():
        s = v["b0_bias"]
        print(f"{n:34s} ops {v['ops']:5d} bad {v['fail_closed_ops']:5d} B0 bias {fmt(s['mean'], '+9.3f')} "
              f"+-{1.96 * (s['se'] or 0):.3f}  win {fmt(v['window_bias']['mean'], '+7.3f')}  hs_max {v['hs_max_clks']} "
              f"stopped {v['rings_stopped_gaps']} gate {v['gate_clks_hist']}")
    print(json.dumps(out["judgement"], indent=1))
    print(p.relative_to(ROOT))


if __name__ == "__main__":
    main()
