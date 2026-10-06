# TVLA acquisition-order check incl. "fixed minus first 128 vs random".
# Provenance (R1 close-out 2, item B6): copied unchanged from the gitignored
# patent_extraction/appendix/A13_extractor_checks/tvla_order_check.py.
# ORIGINAL RUN DATE NOT ESTABLISHED: the file and its output both carry mtime
# 2026-10-02 11:15:53 IST, the time the dossier appendix was written, so that is
# the latest possible date, not a proven run date. Re-run results and the
# re-run date are in tvla_first128_removed.json.
# Data: vlsi/reports/factor3_runs/run{01,02,03,06,08,11}.csv, captured on
# vlsi/syn/vivado/v84_ila.bit (SHA-256 f0e5d376...e10e, config/boards.yaml).
# Run from the repo root: python vlsi/reports/tvla_first128_removed.py
"""Extractor-side READ-ONLY check: is the V8.4 fixed-vs-random TVLA confounded by
acquisition order? In v84_fpga_top.sv the first 512 encryptions of each phase are
the FIXED group and the next 512 the RANDOM group (group = enc_id >= N_FIXED).
Test: split the FIXED group itself into its first and second halves (both fixed
plaintext) and compute Welch t between them, with the same per-campaign DC removal
the project used. A large |t| between two halves of the SAME group indicates a
time-order (drift/transient) effect of the size of the published leakage."""
import csv, numpy as np, json, sys
from scipy import stats
RUNS=["run01","run02","run03","run06","run08","run11"]
def load(r):
    rows=[x for x in csv.DictReader(open(f"vlsi/reports/factor3_runs/{r}.csv")) if x.get("dbg_strobe")=="1"]
    s=np.array([int(x["dbg_sample[15:0]"]) for x in rows],float)
    p=np.array([int(x["dbg_phase"]) for x in rows]); g=np.array([int(x["dbg_group"]) for x in rows])
    return s,p,g
out={}
pool={0:{"f":[],"r":[],"fa":[],"fb":[],"ra":[],"rb":[],"f_drop":[]},1:{"f":[],"r":[],"fa":[],"fb":[],"ra":[],"rb":[],"f_drop":[]}}
for r in RUNS:
    s,p,g=load(r)
    for ph in (0,1):
        m=p==ph; x=s[m]; gg=g[m]
        dc=np.mean(x)  # per-campaign-phase DC removal (project removes per-capture DC)
        f=x[gg==0]-dc; rr=x[gg==1]-dc
        h=len(f)//2; hr=len(rr)//2
        pool[ph]["f"]+=list(f); pool[ph]["r"]+=list(rr)
        pool[ph]["fa"]+=list(f[:h]); pool[ph]["fb"]+=list(f[h:])
        pool[ph]["ra"]+=list(rr[:hr]); pool[ph]["rb"]+=list(rr[hr:])
        pool[ph]["f_drop"]+=list(f[128:])
for ph in (0,1):
    P=pool[ph]
    t_fr=stats.ttest_ind(P["f"],P["r"],equal_var=False).statistic
    t_ff=stats.ttest_ind(P["fa"],P["fb"],equal_var=False).statistic
    t_rr=stats.ttest_ind(P["ra"],P["rb"],equal_var=False).statistic
    t_drop=stats.ttest_ind(P["f_drop"],P["r"],equal_var=False).statistic
    out[f"phase{ph}"]={"t_fixed_vs_random":round(float(t_fr),3),
        "t_fixed_firsthalf_vs_fixed_secondhalf":round(float(t_ff),3),
        "t_random_firsthalf_vs_random_secondhalf":round(float(t_rr),3),
        "t_fixed_minus_first128_vs_random":round(float(t_drop),3),
        "n_fixed":len(P["f"]),"n_random":len(P["r"])}
print(json.dumps(out,indent=1))
