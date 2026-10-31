import json, numpy as np, glob
from vlsi.r3.host import cm_check_d as D, rule_v2, cm_model
recs=[json.loads(l) for l in open("vlsi/reports/r3_cm_check_d_calib_6698a72d47d453be_20261031T065348Z.jsonl")]
bs=[r for r in recs if r["kind"]=="con_boot"]
print("window keys",list(bs[0]["windows"][0]), "t_last sample",bs[0]["windows"][0]["t_last"])
all_ops=[];rows=[]
for z in bs:
    r=D.ops_of(z["windows"],True,2); r["ops"]=r["ops"][:4096]
    for o in r["ops"]: o["boot"]=z["boot"]
    all_ops+=r["ops"]
f=rule_v2.con_fit(all_ops); print("reproduced",f["c_on"],f["worst_bin_residual"],[round(b["residual"],4) for b in f["residual_by_t_bin"]])
b0=np.array([o["b0"] for o in all_ops],float);T=np.array([o["t"] for o in all_ops]);B=np.array([o["boot"] for o in all_ops])
edges=[(0,16),(17,20),(21,22),(23,26),(27,42)]
def res(b,t,e): 
    m=(t>=e[0])&(t<=e[1]); return b[m].mean()-b.mean()
per=np.array([[res(b0[B==k],T[B==k],e) for e in edges] for k in range(24)])
print("per-boot bin0 residual: mean %.3f sd %.3f min %.3f max %.3f; boots |r|>0.5: %d/24"%(per[:,0].mean(),per[:,0].std(ddof=1),per[:,0].min(),per[:,0].max(),(abs(per[:,0])>.5).sum()))
rng=np.random.default_rng(1702);bb=[]
for _ in range(4000):
    pick=rng.integers(0,24,24); bb.append([np.mean([per[k,j] for k in pick]) for j in range(5)])
bb=np.array(bb);print("boot-bootstrap CI per bin",[tuple(np.round(np.percentile(bb[:,j],[2.5,97.5]),3)) for j in range(5)])
print("within-boot OLS slope b0~T counts/T:",round(float(np.polyfit(T-T.mean(),b0-np.array([b0[B==k].mean() for k in B]),1)[0]),4))
# lags: within a window
X=[];Y=[]
for z in bs:
    r=D.ops_of(z["windows"],True,2)
    g=r["g"]
    for w in z["windows"]:
        c=np.array(w["cyc"]);ts=np.rint((np.diff(c)-D.PERIOD_BASE-g)/8)
        for i in range(2,len(c)-3):
            X.append([ts[i-1],ts[i-2],ts[i]]);Y.append(w["b0"][i]-z["mean"])
X=np.array(X);Y=np.array(Y);A=np.c_[X-X.mean(0),np.ones(len(X))];co=np.linalg.lstsq(A,Y,rcond=None)[0]
print("OLS own T %.4f, prev T %.4f, next T %.4f (n %d)"%(co[0],co[1],co[2],len(Y)))
# trend over the session
m=np.array([z["mean"] for z in bs]);i=np.arange(24);p=np.polyfit(i,m,1);print("boot mean trend counts/boot %.4f; first6 %.3f last6 %.3f; wall per boot %.1fs"%(p[0],m[:6].mean(),m[-6:].mean(),np.mean([z["wall_s"] for z in bs])))
# Phase A Dp, same derivation, if available
for fn in glob.glob("vlsi/reports/r3_regime_char_6698a72d47d453be_*.jsonl"):
    rr=[json.loads(l) for l in open(fn)]
    from collections import Counter
    print(fn[-30:],Counter(r.get("kind") for r in rr).most_common(8)); s=next((r for r in rr if r.get("kind") in("block","cell")),None); print({k:(type(v).__name__) for k,v in (s or {}).items()})
