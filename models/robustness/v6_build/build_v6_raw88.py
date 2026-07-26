"""V6 AM-CPA aux-gate — raw88 variant. Aux input = GlobalAvgPool(trace_seq) = the
raw 88-dim contract feature (mean of 100 identical tiled rows). raw88 is ~1.0
separable at depth 0.10 (vs conv_emb ~0.918), so it clears AM-2 with margin.
Fable's caution: raw88 may fire on benign spectral tones (VRIPPLE) -> the graft
KEEPS clean-carrier + benign + attacks as negatives, and this script pre-checks
specificity before the full gauntlet. Standardization folded; stock graph.
v5.h5 READ-ONLY; candidate -> _v6_auxgate_raw88.h5."""
import argparse, contextlib, io, hashlib, os
import numpy as np
with contextlib.redirect_stderr(io.StringIO()):
    from tensorflow import keras
    import tensorflow as tf
from tensorflow.keras import layers, models
from core.ai_defense.sg_layer import StopGradient
import models.training_v2.data as D
from models.training_data.generate_dataset import batch_power_features, _base
FEATURE_VERSION = 2; KNOWN_COLOR_PROB = 0.20; BENIGN_LOWPASS_PROB = 0.25
BENIGN_FAMILIES = D.BENIGN_FAMILIES_V5
V5 = "models/trained/zerotrust_ai_v5.h5"; MD5 = "ed267812f9e67ba38bb8923175a4759e"
OUT = "models/trained/_v6_auxgate_raw88_sg.h5"
SEED = 20260720; HID = 32; TAU_Q = 0.980; BAND = (0.05, 0.30)
# Optional CLI (defaults preserve the original hardcoded behaviour exactly).
# --aux-ckpt saves/reuses the trained aux head + (mu,sd) + tau pool so a TAU_Q
# sweep never retrains (tau is a post-training quantile of fixed logits).
_ap = argparse.ArgumentParser()
_ap.add_argument("--tau-q", type=float, default=TAU_Q)
_ap.add_argument("--out", default=OUT)
_ap.add_argument("--aux-ckpt", default=None)
_ap.add_argument("--hard-neg", default=None,
                 help="comma-separated BENIGN_FAMILIES_V5 names to oversample as aux-0 negatives")
_ap.add_argument("--hard-neg-mult", type=int, default=4)
_ap.add_argument("--hid", type=int, default=HID, help="aux hidden units (capacity lever)")
# ---- V6 accuracy-parity levers (all default OFF -> original behaviour) ------
_ap.add_argument("--hid2", type=int, default=0,
                 help="F1b: units in a SECOND aux hidden layer (0 = single layer)")
_ap.add_argument("--square", action="store_true",
                 help="F1a: feed the aux head [x, x*x] (in-graph, contract unchanged)")
_ap.add_argument("--tail-w", type=float, default=1.0,
                 help="F1c: extra weight on low-depth positives (band 0.05-0.12)")
_ap.add_argument("--tau-benign-fp", type=float, default=None,
                 help="F2: set tau for this FP budget on a HELD-OUT benign-only pool "
                      "(replaces the --tau-q quantile of the cc-dominated pool)")
_args = _ap.parse_args()
HID = _args.hid; HID2 = _args.hid2; SQUARE = _args.square
TAIL_W = _args.tail_w; TAU_BEN_FP = _args.tau_benign_fp
TAU_Q = _args.tau_q; OUT = _args.out; AUX_CKPT = _args.aux_ckpt
HARD_NEG = [s for s in (_args.hard_neg or "").split(",") if s]
HARD_NEG_MULT = _args.hard_neg_mult
LOW_BAND = (0.05, 0.12)          # F1c tail band (inside BAND, not a new bar)
def _cp_interval(k, n, alpha=0.05):
    """Clopper-Pearson 95% interval for a rate k/n (the benign fire rate is a TAIL
    rate ~0.005; point estimates on 400 traces are ~1.5-sigma noise)."""
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi

def md5(p): return hashlib.md5(open(p, "rb").read()).hexdigest()
assert md5(V5) == MD5
print(f"v5 md5 pre = {md5(V5)}")
m = keras.models.load_model(V5, compile=False)
n = D.TRACE_LEN
def feat_of(raw): return batch_power_features(raw, FEATURE_VERSION).astype("float32")

AUX_DIM = 176 if SQUARE else 88          # F1a doubles the aux input width
def expand(F):
    """F1a: [x, x*x]. Mirrors the in-graph Multiply/Concatenate in graft_aux."""
    return np.concatenate([F, F * F], axis=1).astype("float32") if SQUARE else F

def _mk_aux():
    ls = [layers.Input((AUX_DIM,)), layers.Dense(HID, activation="relu")]
    if HID2:
        ls.append(layers.Dense(HID2, activation="relu"))
    ls.append(layers.Dense(1))
    return models.Sequential(ls)

def train_aux():
    """Build the pools and train the aux head. Returns (aux, mu, sd, tau_pool).
    Pool composition is byte-identical to the original module-level code when
    HARD_NEG is empty.

    DETERMINISM (fixed 2026-07-23): SEED only ever fed numpy's default_rng (pools +
    the train/val permutation). Keras Dense init and the fit-time shuffle draw from
    TF's GLOBAL RNG, which this script never seeded -> every run produced a
    DIFFERENT aux head. Measured effect: benign->UNKNOWN eval fires varied 3 (the
    promoted v6) vs 1 (rebuild) from the same code and seeds. set_random_seed pins
    python/numpy/TF so retrains are comparable and the build is reproducible."""
    tf.keras.utils.set_random_seed(SEED)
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
    Fbn = Xall[yall == 0].astype("float32")
    Fat = Xall[(yall >= 1) & (yall <= 7)].astype("float32")
    # clean (un-augmented) benign: augmentation masks the spectral feature raw88 keys
    # on, so clean benign must be an explicit negative or it fires ~9% (fails clean acc).
    Xcl0, ycl0, _ = D.build_feature_pool(3000, SEED + 41, augment=False, families=True,
                                         feature_version=FEATURE_VERSION,
                                         benign_families=BENIGN_FAMILIES)
    Fbn_clean = Xcl0[ycl0 == 0].astype("float32")
    print(f"pools: pos={len(Fpos)} cc={len(Fcc)} benign_aug={len(Fbn)} "
          f"benign_clean={len(Fbn_clean)} attack={len(Fat)}")

    Ebn = np.concatenate([Fbn, Fbn_clean])
    # LEVER 2 — benign hard-negative mining: oversample the named benign families
    # in the aux-0 pool only (training-side negatives; no eval generator touched).
    Fhn = None
    if HARD_NEG:
        fams = [f for f in BENIGN_FAMILIES if f[0] in HARD_NEG]
        assert len(fams) == len(HARD_NEG), f"unknown family in {HARD_NEG}"
        hs = []
        for j in range(HARD_NEG_MULT):
            for aug in (False, True):
                Xh, yh, _ = D.build_feature_pool(300, SEED + 700 + 7 * j + int(aug),
                                                 augment=aug, families=True,
                                                 feature_version=FEATURE_VERSION,
                                                 benign_lowpass_prob=(BENIGN_LOWPASS_PROB
                                                                      if aug else 0.0),
                                                 benign_families=fams)
                hs.append(Xh[yh == 0].astype("float32"))
        Fhn = np.concatenate(hs)
        print(f"hard-neg pool [{','.join(HARD_NEG)}] x{HARD_NEG_MULT}: {len(Fhn)}")
        Ebn = np.concatenate([Ebn, Fhn])
    Ep, Ecc, Eat = Fpos, Fcc, Fat            # raw88 == the feature itself
    # F1c — tail weighting: plain band-mixed BCE is dominated by easy d~0.25
    # positives, so the head never sharpens where the bars are (0.05/0.10). Add a
    # low-band positive pool carrying weight TAIL_W. Training-side only.
    tw_pos = np.ones(len(Ep), "float32")
    if TAIL_W != 1.0:
        low_raw = lambda b: D.randomize_raw(
            D.fam_amcpa(b, n, rga, depth_range=LOW_BAND), rga,
            noise_max=D.AMCPA_NOISE_MAX)
        Flow = pool(low_raw, 6000)
        print(f"F1c low-band {LOW_BAND} positives: {len(Flow)} @ weight {TAIL_W}")
        Ep = np.concatenate([Ep, Flow])
        tw_pos = np.r_[tw_pos, np.full(len(Flow), TAIL_W, "float32")]
    Eneg = np.concatenate([Ebn, Eat, Ecc])
    X = np.concatenate([Ep, Eneg]); y = np.r_[np.ones(len(Ep)), np.zeros(len(Eneg))]
    X = expand(X)                            # F1a: [x, x*x] (no-op when off)
    mu, sd = X.mean(0), X.std(0) + 1e-9
    zf = lambda E: (E - mu) / sd
    rng = np.random.default_rng(SEED + 8); p = rng.permutation(len(X)); k = int(0.85 * len(X))
    aux = _mk_aux()
    aux.compile(optimizer=tf.keras.optimizers.Adam(1e-3),
                loss=tf.keras.losses.BinaryCrossentropy(from_logits=True),
                metrics=[tf.keras.metrics.AUC(from_logits=True, name="auc")])
    cw = {0: len(y) / (2 * (y == 0).sum()), 1: len(y) / (2 * (y == 1).sum())}
    es = tf.keras.callbacks.EarlyStopping(monitor="val_auc", mode="max", patience=6,
                                          restore_best_weights=True)
    fit_kw = {}
    if TAIL_W == 1.0:
        fit_kw["class_weight"] = cw          # unchanged default path
    else:
        sw = np.where(y == 1, cw[1], cw[0]).astype("float32")
        sw[:len(Ep)] *= tw_pos
        fit_kw["sample_weight"] = sw[p[:k]]
    aux.fit(zf(X)[p[:k]], y[p[:k]], validation_data=(zf(X)[p[k:]], y[p[k:]]), epochs=60,
            batch_size=256, callbacks=[es], verbose=0, **fit_kw)
    # F2 — HELD-OUT benign-only calibration pool (never used for fitting). The
    # legacy tau_pool is 57% clean-carrier NEAR-POSITIVES, so its "0.980 quantile"
    # is NOT a benign FP budget; this pool makes the budget mean what it says.
    rcal = np.random.default_rng(SEED + 90001)
    Fcal_base = pool(lambda b: _base(b, n, rcal, 1.6, 0.35), 6000)   # gen_normal substrate
    Xcal, ycal, _ = D.build_feature_pool(1500, SEED + 90002, augment=False, families=True,
                                         feature_version=FEATURE_VERSION,
                                         benign_families=BENIGN_FAMILIES)
    cal_pool = np.concatenate([Fcal_base, Xcal[ycal == 0].astype("float32")])
    print(f"F2 held-out benign calibration pool: {len(cal_pool)}")
    # tau pool keeps the ORIGINAL benign+cc composition (hard-neg oversampling must
    # not silently redefine the quantile the threshold is read off).
    return aux, mu, sd, np.concatenate([Fbn, Fbn_clean, Ecc]), cal_pool

if AUX_CKPT and os.path.exists(AUX_CKPT):
    ck = np.load(AUX_CKPT)
    mu, sd, tau_pool = ck["mu"], ck["sd"], ck["tau_pool"]
    cal_pool = ck["cal_pool"] if "cal_pool" in ck.files else None
    aux = _mk_aux(); aux.set_weights([ck[f"w{i}"] for i in range(len(aux.get_weights()))])
    print(f"aux head loaded from {AUX_CKPT} (NO retrain); tau_pool={len(tau_pool)}")
else:
    aux, mu, sd, tau_pool, cal_pool = train_aux()
    if AUX_CKPT:
        np.savez(AUX_CKPT, mu=mu, sd=sd, tau_pool=tau_pool, cal_pool=cal_pool,
                 **{f"w{i}": w for i, w in enumerate(aux.get_weights())})
        print(f"aux ckpt saved: {AUX_CKPT}")

def z(E): return (E - mu) / sd
def score(F): return aux.predict(z(expand(F)), verbose=0).ravel()
zt = score(tau_pool)
if TAU_BEN_FP is not None:
    # F2: tau = smallest threshold meeting an explicit FP budget on HELD-OUT benign
    assert cal_pool is not None, "ckpt predates --tau-benign-fp; retrain or drop the flag"
    zc = score(cal_pool)
    tau = float(np.quantile(zc, 1.0 - TAU_BEN_FP)) if TAU_BEN_FP > 0 else float(zc.max())
    lo, hi = _cp_interval((zc > tau).sum(), len(zc))
    print(f"tau(benign_fp<={TAU_BEN_FP})={tau:.4f}  held-out benign FP@tau="
          f"{(zc>tau).mean():.5f} [{lo:.5f},{hi:.5f}] 95% CP  n={len(zc)}")
else:
    tau = float(np.quantile(zt, TAU_Q))
    print(f"tau({TAU_Q})={tau:.4f}  benign+cc FP@tau={(zt>tau).mean():.4f}")
print(f"  (legacy benign+cc pool FP@tau = {(zt>tau).mean():.4f})")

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
                   use_stop_gradient=True, standardize=(mu, sd),
                   square_expand=SQUARE)
mv6.save(OUT)
assert md5(V5) == MD5, "v5 CHANGED"
print(f"v5 md5 post = {md5(V5)} (unchanged)\nCANDIDATE saved: {OUT}")

# ---- SPECIFICITY pre-check (aux firing = FP on benign; recall on attacks) ----
from models.robustness.vripple_specificity import gen_vripple
from models.robustness.pjdl_eval import gen_pjdl
from models.training_v2.data import ben_supply
rv = np.random.default_rng(SEED + 321)
def aux_fire(feat): return float((score(feat) > tau).mean())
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
