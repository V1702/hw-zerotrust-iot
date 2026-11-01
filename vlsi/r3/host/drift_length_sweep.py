"""DRY, not stamped: does lengthening the legs at a fixed 90-min window raise P(PASS | flat)? Seed 9001 (dry only).

    PYTHONPATH=. python vlsi/r3/host/drift_length_sweep.py RUNS OUT.json

Base seeds go through Python's salted hash, so a re-run gives the same distribution, not the same bytes.
"""
import copy, json, multiprocessing as mp, os, sys, time
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
from vlsi.r3.host import drift_joint as J, drift_legs as L

N = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
OUT = sys.argv[2]
CELLS = [("1", "off", "mbb_256"), ("1", "off", "mbb_64"), ("1", "on", "mbb_16"), ("2", "off", "mbb_256")]
GRID = [(4.0, 90), (5.0, 90), (6.0, 90), (8.0, 90), (12.0, 90), (4.0, 105), (4.0, 120)]

if __name__ == "__main__":
    base = json.loads(L.CFG_PATH.read_text())
    on, off, stats = J.load(base)
    res = {"tier": "DRY, not stamped, not a result of record; analysis of check D MEASURED-HW data, loaded dev host; simulated", "seed": 9001, "runs": N, "rows": []}
    for h, w in GRID:
        cfg = copy.deepcopy(base)
        for k in cfg["legs"]:
            cfg["legs"][k].update(duration_h=h, window_min=w)
        t0 = time.time()
        jobs = [(leg, src, m, list(range(a, min(a + J.CHUNK, N))), abs(hash((9001, leg, src, m, 0))) % 2**31 + 9001 * 10**6) for leg, src, m in CELLS for a in range(0, N, J.CHUNK)]
        counts = {}
        with mp.Pool(7, J._init, (cfg, on, off, stats)) as pool:
            for r in pool.imap_unordered(J._chunk, jobs):
                k = r.pop("key")
                tot = counts.setdefault(k, dict.fromkeys(r, 0))
                for f, v in r.items():
                    tot[f] += v
        for (leg, src, m), c in sorted(counts.items()):
            row = J._table(c, leg == "1")
            r = row["rule"]["ci_and_spread"]
            res["rows"].append({"duration_h": h, "window_min": w, "leg": leg, "noise": f"{src}:{m}", "p0": r["p_leg_pass_flat"], "p2": r["p_leg_pass_slope_0.2"], "inc": r["false_inconclusive"], "stat_sd": row["stat_sd"], "settle_miss": row["p_settle_miss_flat"], "ci_miss": row.get("p_ci_miss_stable")})
            print(json.dumps(res["rows"][-1]), flush=True)
        print(f"# {h} h / {w} min took {time.time() - t0:.0f} s", flush=True)
        json.dump(res, open(OUT, "w"), indent=1)
