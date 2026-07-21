"""Fable lever (b): aux input = [conv_emb || raw_88] (raw feature is contract-legal
and ~1.0 separable at 0.10, vs conv-emb ~0.918). Keep CLEAN-CARRIER anchor negative.
Goal: AM-1(0.18)>=0.90, AM-2(0.10)>=0.50, AM-4a>=0.70, AM-4b>=0.40, benFP<=0.02, atkFP~0.
Compare input = conv-only | concat | raw88-only."""
import contextlib, io, numpy as np
with contextlib.redirect_stderr(io.StringIO()):
    from tensorflow import keras
    import tensorflow as tf
from tensorflow.keras import layers, models
import models.training_v2.data as D
from models.training_data.generate_dataset import batch_power_features
from models.robustness.amcpa_family import gen_amcpa, PROBE_SEED, TRACE_LEN
FEATURE_VERSION = 2; KNOWN_COLOR_PROB = 0.20; BENIGN_LOWPASS_PROB = 0.25
BENIGN_FAMILIES = D.BENIGN_FAMILIES_V5

m = keras.models.load_model("models/trained/zerotrust_ai_v5.h5", compile=False)
embN = keras.Model(m.input, m.get_layer("max_pooling1d_1").output)
n = TRACE_LEN
def feat_of(raw): return batch_power_features(raw, FEATURE_VERSION).astype("float32")
def conv_emb(feat):
    seq = np.repeat(feat[:, None, :], D.SEQ_LEN, axis=1)
    return embN.predict(seq, verbose=0, batch_size=512).reshape(len(feat), -1)
# returns dict of the three input representations for a feature block
def reps(feat):
    c = conv_emb(feat)
    return {"conv": c, "concat": np.concatenate([c, feat], axis=1), "raw88": feat}

rga = np.random.default_rng(20260720 + 5)
def pool(gen, N, batch=500):
    xs, done = [], 0
    while done < N:
        b = min(batch, N-done); xs.append(feat_of(gen(b))); done += b
    return np.concatenate(xs)
def pos_gen(band):
    return lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=band),
                                     rga, noise_max=D.AMCPA_NOISE_MAX)
cc_raw = lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=(0.0, 0.03)),
                                   rga, noise_max=D.AMCPA_NOISE_MAX)
F_cc = pool(cc_raw, 8000)
Xall, yall, _ = D.build_feature_pool(2500, 20260720+6, augment=True, families=True,
                                     feature_version=FEATURE_VERSION,
                                     color_prob=KNOWN_COLOR_PROB,
                                     benign_lowpass_prob=BENIGN_LOWPASS_PROB,
                                     benign_families=BENIGN_FAMILIES)
F_bn = Xall[yall == 0].astype("float32"); F_at = Xall[(yall>=1)&(yall<=7)].astype("float32")
rev = np.random.default_rng(PROBE_SEED)
F_eval = {d: feat_of(gen_amcpa(512, n, rev, d)) for d in (0.22, 0.18, 0.14, 0.10)}
F_ben_eval = feat_of(gen_amcpa(1500, n, rev, 0.0))
Xcl, ycl, _ = D.build_feature_pool(700, 20260720+99, augment=False, families=True,
                                   feature_version=FEATURE_VERSION,
                                   benign_families=BENIGN_FAMILIES)
F_atk_eval = Xcl[(ycl>=1)&(ycl<=7)].astype("float32")

# precompute reps for the fixed (feature-independent-of-band) pools
R_cc, R_bn, R_at = reps(F_cc), reps(F_bn), reps(F_at)
R_eval = {d: reps(F_eval[d]) for d in F_eval}
R_ben_eval, R_atk_eval = reps(F_ben_eval), reps(F_atk_eval)

def train_aux(Xp, Xn, seed=0, hidden=32):
    X = np.concatenate([Xp, Xn]); y = np.r_[np.ones(len(Xp)), np.zeros(len(Xn))]
    mu, sd = X.mean(0), X.std(0)+1e-9; Xz=(X-mu)/sd
    rng=np.random.default_rng(seed); p=rng.permutation(len(X)); k=int(0.85*len(X))
    aux=models.Sequential([layers.Input((X.shape[1],)),
                           layers.Dense(hidden,activation="relu"),layers.Dense(1)])
    aux.compile(optimizer=tf.keras.optimizers.Adam(1e-3),
                loss=tf.keras.losses.BinaryCrossentropy(from_logits=True),
                metrics=[tf.keras.metrics.AUC(from_logits=True,name="auc")])
    cw={0:len(y)/(2*(y==0).sum()),1:len(y)/(2*(y==1).sum())}
    es=tf.keras.callbacks.EarlyStopping(monitor="val_auc",mode="max",patience=6,
                                        restore_best_weights=True)
    aux.fit(Xz[p[:k]],y[p[:k]],validation_data=(Xz[p[k:]],y[p[k:]]),epochs=60,
            batch_size=256,class_weight=cw,callbacks=[es],verbose=0)
    return aux,mu,sd
def sc(aux,mu,sd,X): return aux.predict((X-mu)/sd,verbose=0).ravel()

print(f"{'input':8} {'band':12} {'tauQ':>5} {'benFP':>6} {'atkFP':>6} "
      f"{'d.22':>6} {'d.18':>6} {'d.14':>6} {'d.10':>6}  verdict")
for band in ((0.05,0.30),(0.04,0.22)):
    Fp = pool(pos_gen(band), 10000)
    Rp = reps(Fp)
    for inp in ("conv","concat","raw88"):
        aux,mu,sd = train_aux(Rp[inp], np.concatenate([R_bn[inp],R_at[inp],R_cc[inp]]))
        taub = np.concatenate([R_bn[inp], R_cc[inp]])
        for q in (0.98, 0.965, 0.95):
            tau=float(np.quantile(sc(aux,mu,sd,taub),q))
            b=float((sc(aux,mu,sd,R_ben_eval[inp])>tau).mean())
            a=float((sc(aux,mu,sd,R_atk_eval[inp])>tau).mean())
            r={d:float((sc(aux,mu,sd,R_eval[d][inp])>tau).mean()) for d in F_eval}
            ok=(r[0.18]>=0.90 and r[0.10]>=0.50 and b<=0.02 and a<=0.01
                and r[0.22]>=0.70 and r[0.14]>=0.40)
            print(f"{inp:8} {str(band):12} {q:5.3f} {b:6.3f} {a:6.3f} "
                  f"{r[0.22]:6.3f} {r[0.18]:6.3f} {r[0.14]:6.3f} {r[0.10]:6.3f}  "
                  f"{'*** PASS' if ok else ''}")
