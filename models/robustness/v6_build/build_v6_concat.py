"""V6 AM-CPA aux-gate — FINAL build (Fable lever b: concat input).

Aux head input = [ Flatten(max_pooling1d_1) || GlobalAvgPool(trace_seq) ]
  = frozen conv embedding  ||  raw 88-dim contract feature (mean of the 100
    identical tiled rows). raw88 is ~1.0 separable at depth 0.10 where the conv
    embedding collapses to ~0.918; conv_emb is retained so the 9-way model's
    benign/specificity structure (G10 VRIPPLE/PJDL) still gates the FP.
Grafted as a hard OR-term -> UNKNOWN; 9-way weights byte-frozen (attack accuracy
preserved). Standardization (mu,sd) is FOLDED into aux_hidden so the saved graph
is stock Conv/LSTM/Dense/GAP/Flatten/Concatenate/Multiply/Add (plain load_model).

Config (from aux_concat_input.py sweep, the *** PASS row):
  positives fam_amcpa depth (0.05,0.30) augmented; neg = benign + 8 attacks +
  CLEAN-CARRIER (fam_amcpa depth~0); tau = 0.980 quantile of benign+cc logits.
v5.h5 READ-ONLY (md5-guarded); candidate -> _v6_auxgate.h5.
"""
import contextlib, io, hashlib
import numpy as np
with contextlib.redirect_stderr(io.StringIO()):
    from tensorflow import keras
    import tensorflow as tf
from tensorflow.keras import layers, models
import models.training_v2.data as D
from models.training_data.generate_dataset import batch_power_features
FEATURE_VERSION = 2; KNOWN_COLOR_PROB = 0.20; BENIGN_LOWPASS_PROB = 0.25
BENIGN_FAMILIES = D.BENIGN_FAMILIES_V5

V5 = "models/trained/zerotrust_ai_v5.h5"
MD5 = "ed267812f9e67ba38bb8923175a4759e"
OUT = "models/trained/_v6_auxgate.h5"
SEED = 20260720; HID = 32; TAU_Q = 0.980; BAND = (0.05, 0.30)
def md5(p): return hashlib.md5(open(p, "rb").read()).hexdigest()
assert md5(V5) == MD5, "v5 md5 pre mismatch"
print(f"v5 md5 pre = {md5(V5)} (read-only)")

m = keras.models.load_model(V5, compile=False)
embN = keras.Model(m.input, m.get_layer("max_pooling1d_1").output)
n = D.TRACE_LEN
def feat_of(raw): return batch_power_features(raw, FEATURE_VERSION).astype("float32")
def rep(feat):  # [conv_flat || raw88]
    seq = np.repeat(feat[:, None, :], D.SEQ_LEN, axis=1)
    c = embN.predict(seq, verbose=0, batch_size=512).reshape(len(feat), -1)
    return np.concatenate([c, feat], axis=1)

rga = np.random.default_rng(SEED + 5)
def pool(gen, N):
    xs, done = [], 0
    while done < N:
        b = min(500, N - done); xs.append(feat_of(gen(b))); done += b
    return np.concatenate(xs)
pos_raw = lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=BAND),
                                    rga, noise_max=D.AMCPA_NOISE_MAX)
# lever (d): concentrate half the positives at LOW depth (0.05,0.15) so the aux
# boundary sharpens at the AM-2 (depth 0.10) frontier -- cost-free vs tau/benFP.
pos_low = lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=(0.05, 0.15)),
                                    rga, noise_max=D.AMCPA_NOISE_MAX)
cc_raw = lambda b: D.randomize_raw(D.fam_amcpa(b, n, rga, depth_range=(0.0, 0.03)),
                                   rga, noise_max=D.AMCPA_NOISE_MAX)
Fpos = np.concatenate([pool(pos_raw, 8000), pool(pos_low, 8000)])
Fcc = pool(cc_raw, 8000)
Xall, yall, _ = D.build_feature_pool(3000, SEED + 6, augment=True, families=True,
                                     feature_version=FEATURE_VERSION,
                                     color_prob=KNOWN_COLOR_PROB,
                                     benign_lowpass_prob=BENIGN_LOWPASS_PROB,
                                     benign_families=BENIGN_FAMILIES)
Fbn = Xall[yall == 0].astype("float32"); Fat = Xall[(yall >= 1) & (yall <= 7)].astype("float32")
print(f"pools: pos={len(Fpos)} cc={len(Fcc)} benign={len(Fbn)} attack={len(Fat)}")

Ep = rep(Fpos)
Ecc, Ebn, Eat = rep(Fcc), rep(Fbn), rep(Fat)
Eneg = np.concatenate([Ebn, Eat, Ecc])
Xtr = np.concatenate([Ep, Eneg]); ytr = np.r_[np.ones(len(Ep)), np.zeros(len(Eneg))]
mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
def z(E): return (E - mu) / sd
rng = np.random.default_rng(SEED + 8); p = rng.permutation(len(Xtr)); k = int(0.85 * len(Xtr))
aux = models.Sequential([layers.Input((Xtr.shape[1],)),
                         layers.Dense(HID, activation="relu"), layers.Dense(1)])
aux.compile(optimizer=tf.keras.optimizers.Adam(1e-3),
            loss=tf.keras.losses.BinaryCrossentropy(from_logits=True),
            metrics=[tf.keras.metrics.AUC(from_logits=True, name="auc")])
cw = {0: len(ytr) / (2 * (ytr == 0).sum()), 1: len(ytr) / (2 * (ytr == 1).sum())}
es = tf.keras.callbacks.EarlyStopping(monitor="val_auc", mode="max", patience=6,
                                      restore_best_weights=True)
aux.fit(z(Xtr)[p[:k]], ytr[p[:k]], validation_data=(z(Xtr)[p[k:]], ytr[p[k:]]),
        epochs=60, batch_size=256, class_weight=cw, callbacks=[es], verbose=0)
# tau on benign + clean-carrier logits (NOT attacks) at the winning quantile
tau_pool = np.concatenate([Ebn, Ecc])
zt = aux.predict(z(tau_pool), verbose=0).ravel()
tau = float(np.quantile(zt, TAU_Q))
print(f"aux trained. tau({TAU_Q})={tau:.4f}  benign+cc FP@tau={(zt>tau).mean():.4f}")

# ---- fold standardization + graft the OR-term in-graph -----------------------
W1, b1 = aux.layers[0].get_weights()   # (D,H),(H,)
W2, b2 = aux.layers[1].get_weights()   # (H,1),(1,)
kf = 50.0
W1f = (W1 / sd[:, None]).astype("float32")
b1f = (b1 - (mu / sd) @ W1).astype("float32")
n_out = m.output_shape[-1]
conv_flat = layers.Flatten(name="aux_conv_flat")(m.get_layer("max_pooling1d_1").output)
raw88 = layers.GlobalAveragePooling1D(name="aux_raw88")(m.input)
aux_in = layers.Concatenate(name="aux_concat")([conv_flat, raw88])
h = layers.Dense(HID, activation="relu", name="aux_hidden")(aux_in)
a = layers.Dense(1, activation="sigmoid", name="clock_phase_aux")(h)
inv = layers.Dense(n_out, name="aux_pass_gate")(a)
unk = layers.Dense(n_out, use_bias=False, name="aux_unknown_route")(a)
gated = layers.Multiply(name="aux_mul")([m.output, inv])
out = layers.Add(name="attack_class_open")([gated, unk])
mv6 = models.Model(m.input, out, name=m.name + "_auxconcat")
mv6.get_layer("aux_hidden").set_weights([W1f, b1f])
mv6.get_layer("clock_phase_aux").set_weights([(W2 * kf).astype("float32"),
                                              ((b2 - tau) * kf).astype("float32")])
mv6.get_layer("aux_pass_gate").set_weights(
    [-np.ones((1, n_out), np.float32), np.ones(n_out, np.float32)])
e = np.zeros((1, n_out), np.float32); e[0, 8] = 1.0
mv6.get_layer("aux_unknown_route").set_weights([e])
for nm in ("aux_hidden", "clock_phase_aux", "aux_pass_gate", "aux_unknown_route"):
    mv6.get_layer(nm).trainable = False

mv6.save(OUT)
assert md5(V5) == MD5, "v5 md5 CHANGED post-build"
print(f"v5 md5 post = {md5(V5)} (unchanged)")
print(f"CANDIDATE saved: {OUT}")

# ---- self-verify the graft reproduces the standalone aux decision -----------
cand = keras.models.load_model(OUT, compile=False)
def gate_flag(feat):  # candidate: flagged = argmax != NO_ATTACK(0)
    seq = np.repeat(feat[:, None, :], D.SEQ_LEN, axis=1)
    return (cand.predict(seq, verbose=0, batch_size=512).argmax(1) != 0)
def aux_flag(feat):   # standalone aux decision (should match the OR effect)
    return (aux.predict(z(rep(feat)), verbose=0).ravel() > tau)
chk = pool(pos_raw, 512)
gf, af = gate_flag(chk), aux_flag(chk)
print(f"graft self-check: grafted-flag vs standalone-aux agreement on aux-positive "
      f"region = {(gf | ~af).mean():.3f} (grafted flags >= aux fires)")
print("candidate layers:", [l.name for l in cand.layers][-8:])
