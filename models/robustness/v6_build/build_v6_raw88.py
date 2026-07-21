"""V6 AM-CPA aux-gate — raw88 variant. Aux input = GlobalAvgPool(trace_seq) = the
raw 88-dim contract feature (mean of 100 identical tiled rows). raw88 is ~1.0
separable at depth 0.10 (vs conv_emb ~0.918), so it clears AM-2 with margin.
Fable's caution: raw88 may fire on benign spectral tones (VRIPPLE) -> the graft
KEEPS clean-carrier + benign + attacks as negatives, and this script pre-checks
specificity before the full gauntlet. Standardization folded; stock graph.
v5.h5 READ-ONLY; candidate -> _v6_auxgate_raw88.h5."""
import contextlib, io, hashlib
import numpy as np
with contextlib.redirect_stderr(io.StringIO()):
    from tensorflow import keras
    import tensorflow as tf
from tensorflow.keras import layers, models
from core.ai_defense.sg_layer import StopGradient
import models.training_v2.data as D
from models.training_data.generate_dataset import batch_power_features
FEATURE_VERSION = 2; KNOWN_COLOR_PROB = 0.20; BENIGN_LOWPASS_PROB = 0.25
BENIGN_FAMILIES = D.BENIGN_FAMILIES_V5
V5 = "models/trained/zerotrust_ai_v5.h5"; MD5 = "ed267812f9e67ba38bb8923175a4759e"
OUT = "models/trained/_v6_auxgate_raw88_sg.h5"
SEED = 20260720; HID = 32; TAU_Q = 0.980; BAND = (0.05, 0.30)
def md5(p): return hashlib.md5(open(p, "rb").read()).hexdigest()
assert md5(V5) == MD5
print(f"v5 md5 pre = {md5(V5)}")
m = keras.models.load_model(V5, compile=False)
n = D.TRACE_LEN
def feat_of(raw): return batch_power_features(raw, FEATURE_VERSION).astype("float32")

rga = np.random.default_rng(SEED + 5)
def pool(gen, N):
    xs, done = [], 0
    while done < N:
        b = min(500, N - done); xs.append(feat_of(gen(b))); done += b
    return np.concatenate(xs)
pos_raw = lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=BAND),
                                    rga, noise_max=D.AMCPA_NOISE_MAX)
cc_raw = lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=(0.0, 0.03)),
                                   rga, noise_max=D.AMCPA_NOISE_MAX)
Fpos, Fcc = pool(pos_raw, 12000), pool(cc_raw, 8000)
Xall, yall, _ = D.build_feature_pool(3000, SEED + 6, augment=True, families=True,
                                     feature_version=FEATURE_VERSION,
                                     color_prob=KNOWN_COLOR_PROB,
                                     benign_lowpass_prob=BENIGN_LOWPASS_PROB,
                                     benign_families=BENIGN_FAMILIES)
Fbn = Xall[yall == 0].astype("float32"); Fat = Xall[(yall >= 1) & (yall <= 7)].astype("float32")
# clean (un-augmented) benign: augmentation masks the spectral feature raw88 keys
# on, so clean benign must be an explicit negative or it fires ~9% (fails clean acc).
Xcl0, ycl0, _ = D.build_feature_pool(3000, SEED + 41, augment=False, families=True,
                                     feature_version=FEATURE_VERSION,
                                     benign_families=BENIGN_FAMILIES)
Fbn_clean = Xcl0[ycl0 == 0].astype("float32")
print(f"pools: pos={len(Fpos)} cc={len(Fcc)} benign_aug={len(Fbn)} "
      f"benign_clean={len(Fbn_clean)} attack={len(Fat)}")

Ebn = np.concatenate([Fbn, Fbn_clean])
Ep, Ecc, Eat = Fpos, Fcc, Fat            # raw88 == the feature itself
Eneg = np.concatenate([Ebn, Eat, Ecc])
X = np.concatenate([Ep, Eneg]); y = np.r_[np.ones(len(Ep)), np.zeros(len(Eneg))]
mu, sd = X.mean(0), X.std(0) + 1e-9
def z(E): return (E - mu) / sd
rng = np.random.default_rng(SEED + 8); p = rng.permutation(len(X)); k = int(0.85 * len(X))
aux = models.Sequential([layers.Input((88,)), layers.Dense(HID, activation="relu"),
                         layers.Dense(1)])
aux.compile(optimizer=tf.keras.optimizers.Adam(1e-3),
            loss=tf.keras.losses.BinaryCrossentropy(from_logits=True),
            metrics=[tf.keras.metrics.AUC(from_logits=True, name="auc")])
cw = {0: len(y) / (2 * (y == 0).sum()), 1: len(y) / (2 * (y == 1).sum())}
es = tf.keras.callbacks.EarlyStopping(monitor="val_auc", mode="max", patience=6,
                                      restore_best_weights=True)
aux.fit(z(X)[p[:k]], y[p[:k]], validation_data=(z(X)[p[k:]], y[p[k:]]), epochs=60,
        batch_size=256, class_weight=cw, callbacks=[es], verbose=0)
tau_pool = np.concatenate([Ebn, Ecc])
zt = aux.predict(z(tau_pool), verbose=0).ravel(); tau = float(np.quantile(zt, TAU_Q))
print(f"tau({TAU_Q})={tau:.4f}  benign+cc FP@tau={(zt>tau).mean():.4f}")

n_out = m.output_shape[-1]
# Graph construction is PRODUCTIONIZED in V2Trainer.graft_aux (single source of
# truth). raw88 aux input + StopGradient (G3 fix) + folded z-scoring are trainer
# options; forward-equivalence to the earlier manual graft is verified exactly.
# stop_gradient: forward-identical, blocks PGD from riding the aux gate's smooth
# loss channel (G3). Known limitation: gradient masking vs standard ART PGD; the
# BPDA-resistant real defense is the forward UNKNOWN route (core.ai_defense.sg_layer).
from models.training_v2.trainer import V2Trainer
tr = V2Trainer(n_classes=n_out)
tr.model = m; tr.aux_head = aux; tr.aux_tau = tau
mv6 = tr.graft_aux(sharpness=50.0, unknown_index=8, aux_input="raw88",
                   use_stop_gradient=True, standardize=(mu, sd))
mv6.save(OUT)
assert md5(V5) == MD5, "v5 CHANGED"
print(f"v5 md5 post = {md5(V5)} (unchanged)\nCANDIDATE saved: {OUT}")

# ---- SPECIFICITY pre-check (aux firing = FP on benign; recall on attacks) ----
from models.robustness.vripple_specificity import gen_vripple
from models.robustness.pjdl_eval import gen_pjdl
from models.training_v2.data import ben_supply
rv = np.random.default_rng(SEED + 321)
def aux_fire(feat): return float((aux.predict(z(feat), verbose=0).ravel() > tau).mean())
print("\n=== raw88 aux specificity pre-check (fire rate = FP for benign) ===")
for sev in (0.5, 1.0, 1.5, 2.0):
    print(f"  VRIPPLE sev={sev}: fire={aux_fire(feat_of(gen_vripple(512, n, rv, severity=sev))):.4f}")
print(f"  ben_supply    : fire={aux_fire(feat_of(ben_supply(512, n, rv))):.4f}")
print(f"  PJDL (attack) : aux-fire={aux_fire(feat_of(gen_pjdl(512, n, rv))):.4f}  (aux firing OK; still flagged)")
Xcl, ycl, _ = D.build_feature_pool(700, SEED + 99, augment=False, families=True,
                                   feature_version=FEATURE_VERSION,
                                   benign_families=BENIGN_FAMILIES)
print(f"  clean attacks : aux-fire={aux_fire(Xcl[(ycl>=1)&(ycl<=7)].astype('float32')):.4f}  (want ~0: 8-class safety)")
print(f"  general benign: aux-fire={aux_fire(Xcl[ycl==0].astype('float32')):.4f}")
