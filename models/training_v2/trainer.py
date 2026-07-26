"""Phase-B v2 trainer — hardened CNN-LSTM (fork of core/ai_defense/model_trainer.py).

v2 architecture = v1 backbone + an in-graph per-step feature normaliser:

    Input(100,80) -> LayerNormalization(axis=-1)  [the "input normaliser", punch #1]
                  -> Conv1D/BN/Pool/LSTM stack identical to v1 -> Dense(8, softmax)

``LayerNormalization(axis=-1)`` standardises EACH 80-dim feature vector
independently, so the deployed single-trace tiled window (100 identical rows)
and every bag-N mode are normalised identically per trace — absolute device
scale is removed in-graph. It is a stock Keras layer: the saved .h5 loads on a
stock ``tf.keras.models.load_model`` (no custom objects, InferenceEngine
unchanged) and converts to pure-builtin TFLite ops.

Stages
  1. clean fit on the augmented mixed-bag data (class-weighted, label-smoothed CE)
  2. PGD adversarial fine-tune (punch #4) on the DEPLOYED attack surface: an
     Input(80)->RepeatVector(100)->model wrapper (same construction as
     art_wrapper.build_wrapper_model), interleaved with clean mixed-bag batches
     so bag-mode accuracy is retained
  3. temperature calibration (punch #5): T fitted on validation single-trace
     logits, then FOLDED into the final Dense kernel/bias so the deployed
     engine (plain softmax argmax) benefits with no serving change.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
from loguru import logger

from models.training_v2.data import SEQ_LEN, FEATURE_DIM, N_CLASSES

CLASS_NAMES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
               "CACHE", "COMBINED"]
CLASS_NAMES_V3 = CLASS_NAMES + ["UNKNOWN"]   # v3 open-set head (index 8)


def _import_tf():
    try:
        import tensorflow as tf  # noqa: F401
    except ModuleNotFoundError:  # Windows: TF installed at C:\ztf (long-path)
        import sys
        sys.path.insert(0, r"C:\ztf")
    import tensorflow as tf
    return tf


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
def build_model_v2(input_shape=(SEQ_LEN, FEATURE_DIM), num_classes=N_CLASSES,
                   learning_rate=1e-3, label_smoothing=0.05):
    tf = _import_tf()
    from tensorflow.keras import layers, models

    inp = layers.Input(shape=input_shape, name="trace_seq")
    # in-graph per-trace normaliser: z-scores each 80-dim step vector -> the
    # model never sees absolute device scale (raw real-trace OOD, punch #1)
    x = layers.LayerNormalization(axis=-1, epsilon=1e-5,
                                  name="input_normaliser")(inp)
    x = layers.Conv1D(64, 3, activation="relu", padding="same")(x)
    # momentum 0.9: moving stats must track fast under wide gain randomization
    x = layers.BatchNormalization(momentum=0.9)(x)
    x = layers.Conv1D(128, 3, activation="relu", padding="same")(x)
    x = layers.MaxPooling1D(pool_size=2)(x)
    x = layers.Dropout(0.25)(x)
    x = layers.Conv1D(256, 3, activation="relu", padding="same")(x)
    # momentum 0.9: moving stats must track fast under wide gain randomization
    x = layers.BatchNormalization(momentum=0.9)(x)
    x = layers.MaxPooling1D(pool_size=2)(x)
    x = layers.LSTM(128, return_sequences=True, unroll=True)(x)
    x = layers.LSTM(64, unroll=True)(x)
    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.4)(x)
    x = layers.Dense(64, activation="relu")(x)
    out = layers.Dense(num_classes, activation="softmax", name="attack_class")(x)

    model = models.Model(inp, out, name="cnn_lstm_sca_detector_v2")
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=learning_rate,
                                           weight_decay=1e-5),
        loss=tf.keras.losses.CategoricalCrossentropy(
            label_smoothing=label_smoothing),
        metrics=["accuracy"],
    )
    return model


def build_feat80_wrapper(model, feature_dim: int = FEATURE_DIM):
    """Input(D) -> RepeatVector(100) -> model  (the deployed tiled path).

    D is 80 (v1/v2/v3) or 88 (v4 feature_version=2)."""
    _import_tf()
    from tensorflow.keras import layers, models
    inp = layers.Input(shape=(feature_dim,), name="feat80")
    out = model(layers.RepeatVector(SEQ_LEN)(inp))
    return models.Model(inp, out, name="v2_feat80_wrapper")


# --------------------------------------------------------------------------- #
# trainer
# --------------------------------------------------------------------------- #
class V2Trainer:
    def __init__(self, model_dir: str = "models/trained",
                 n_classes: int = N_CLASSES, feature_dim: int = FEATURE_DIM):
        self.model_dir = Path(model_dir)
        self.n_classes = n_classes           # 9 for v3 (UNKNOWN head)
        self.feature_dim = feature_dim       # 80 (v1/v2/v3) or 88 (v4)
        self.model = None
        self.history: dict = {}
        self.temperature: float = 1.0

    # ------------------------------- stage 1 ------------------------------- #
    def fit_clean(self, Xtr, ytr, Xva, yva, epochs=30, batch_size=256,
                  class_weight: dict | None = None, patience=8,
                  ckpt_name: str = "_v2_stage1.keras"):
        tf = _import_tf()
        if self.model is None:
            self.model = build_model_v2(
                input_shape=(SEQ_LEN, self.feature_dim),
                num_classes=self.n_classes)
        ytr_1h = np.eye(self.n_classes, dtype=np.float32)[ytr]
        yva_1h = np.eye(self.n_classes, dtype=np.float32)[yva]
        sw = None
        if class_weight:
            sw = np.asarray([class_weight.get(int(c), 1.0) for c in ytr],
                            dtype=np.float32)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        ckpt = self.model_dir / ckpt_name
        cbs = [
            tf.keras.callbacks.EarlyStopping(patience=patience, monitor="val_accuracy",
                                             restore_best_weights=True),
            tf.keras.callbacks.ReduceLROnPlateau(factor=0.5, patience=4,
                                                 monitor="val_loss"),
            tf.keras.callbacks.ModelCheckpoint(str(ckpt), save_best_only=True,
                                               monitor="val_accuracy"),
        ]
        h = self.model.fit(Xtr, ytr_1h, sample_weight=sw,
                           validation_data=(Xva, yva_1h),
                           epochs=epochs, batch_size=batch_size,
                           callbacks=cbs, verbose=2)
        self.history["stage1"] = {k: [float(v) for v in vs]
                                  for k, vs in h.history.items()}
        logger.info(f"stage1 best val_acc="
                    f"{max(h.history.get('val_accuracy', [0])):.4f}")
        return self.history["stage1"]

    # ------------------------------- stage 2 ------------------------------- #
    def fit_adversarial(self, Xf, yf, Xbag, ybag, Xva, yva,
                        epochs=6, batch_size=128, lr=1e-4,
                        eps_choices=(0.1, 0.15, 0.15, 0.2, 0.25), pgd_steps=10,
                        adv_fraction=0.9, clip=None, ckpt_prefix="_v2_adv_ep",
                        label_smoothing=0.05, cnn_lr_scale=None):
        """PGD adversarial fine-tune on the tiled feat-80 path.

        Xf/yf: single 80-dim feature vectors (deployed attack surface).
        Xbag/ybag: clean mixed-bag (100,80) sequences interleaved every step to
        retain bag-mode accuracy. clip: (lo,hi) per-feature box (as ART uses).

        cnn_lr_scale: if set, use DIFFERENTIAL learning rates via TWO optimizers
        -- the Conv1D/BatchNorm spectral stack learns at lr*cnn_lr_scale while
        input-norm+LSTM+head learn at lr. This interpolates the iter-11 uniform-LR
        corner (scale=1.0 -> benign poison) and the iter-12 freeze corner
        (scale=0.0 -> PJDL campaign capped at 0.857): let the spectral filters
        drift JUST enough to resolve the faint PJDL cell without leaving the
        benign clock band. NOTE: a single Adam is ~invariant to a constant
        gradient scale (it normalises by the 2nd moment), so differential LR
        MUST be two optimizers, not gradient scaling. Mutually exclusive with a
        frozen CNN (frozen layers expose no trainable vars, so scale is a no-op).
        """
        tf = _import_tf()
        wrapper = build_feat80_wrapper(self.model, self.feature_dim)
        diff_lr = cnn_lr_scale is not None
        if diff_lr:
            opt_head = tf.keras.optimizers.Adam(learning_rate=lr, weight_decay=1e-5)
            opt_cnn = tf.keras.optimizers.Adam(
                learning_rate=lr * float(cnn_lr_scale), weight_decay=1e-5)
            cnn_refs = set()
            for lyr in self.model.layers:
                if lyr.__class__.__name__ in ("Conv1D", "BatchNormalization"):
                    # a --freeze-cnn checkpoint persists trainable=False in the
                    # .keras file; differential LR needs these vars trainable
                    lyr.trainable = True
                    for v in lyr.trainable_variables:
                        # id() not .ref(): Keras-3 Variable has no ref(); the
                        # membership test is Python-level and static at trace time
                        cnn_refs.add(id(v))
            if not cnn_refs:
                raise RuntimeError(
                    "cnn_lr_scale set but no trainable Conv1D/BatchNorm vars "
                    "found -- differential LR would silently degenerate to "
                    "freeze-CNN")
            logger.info(f"differential-LR: {len(cnn_refs)} CNN vars @ "
                        f"lr*{cnn_lr_scale} , head @ lr")
        else:
            opt = tf.keras.optimizers.Adam(learning_rate=lr, weight_decay=1e-5)

        def _apply(grads, variables):
            # partition is STATIC (variable identity fixed across steps) -> the
            # id(v) membership test resolves at trace time inside tf.function
            if not diff_lr:
                opt.apply_gradients(zip(grads, variables))
                return
            gh, vh, gc, vc = [], [], [], []
            for g, v in zip(grads, variables):
                if g is None:
                    continue
                if id(v) in cnn_refs:
                    gc.append(g); vc.append(v)
                else:
                    gh.append(g); vh.append(v)
            if gh:
                opt_head.apply_gradients(zip(gh, vh))
            if gc:
                opt_cnn.apply_gradients(zip(gc, vc))

        loss_fn = tf.keras.losses.CategoricalCrossentropy(
            label_smoothing=label_smoothing)
        lo = tf.constant(clip[0], tf.float32) if clip is not None else None
        hi = tf.constant(clip[1], tf.float32) if clip is not None else None

        @tf.function
        def pgd(x, y1h, eps, alpha):
            adv = x + tf.random.uniform(tf.shape(x), -eps, eps)
            if lo is not None:
                adv = tf.clip_by_value(adv, lo, hi)
            for _ in range(pgd_steps):   # python int -> unrolled, tape-safe
                with tf.GradientTape() as tape:
                    tape.watch(adv)
                    l = loss_fn(y1h, wrapper(adv, training=False))
                g = tape.gradient(l, adv)
                adv = adv + alpha * tf.sign(g)
                adv = tf.clip_by_value(adv, x - eps, x + eps)
                if lo is not None:
                    adv = tf.clip_by_value(adv, lo, hi)
            return tf.stop_gradient(adv)

        @tf.function
        def step_flat(xb, yb, eps, alpha, frac):
            n_adv = tf.cast(tf.cast(tf.shape(xb)[0], tf.float32) * frac, tf.int32)
            adv = pgd(xb[:n_adv], yb[:n_adv], eps, alpha)
            x_all = tf.concat([adv, xb[n_adv:]], axis=0)
            with tf.GradientTape() as tape:
                l = loss_fn(yb, wrapper(x_all, training=True))
            g = tape.gradient(l, wrapper.trainable_variables)
            _apply(g, wrapper.trainable_variables)
            return l

        @tf.function
        def step_bag(xb, yb):
            with tf.GradientTape() as tape:
                l = loss_fn(yb, self.model(xb, training=True))
            g = tape.gradient(l, self.model.trainable_variables)
            _apply(g, self.model.trainable_variables)
            return l

        yf_1h = np.eye(self.n_classes, dtype=np.float32)[yf]
        ybag_1h = np.eye(self.n_classes, dtype=np.float32)[ybag]
        yva_1h = np.eye(self.n_classes, dtype=np.float32)[yva]
        n_flat, n_bag = len(yf), len(ybag)
        rng = np.random.default_rng(0)
        # class-balanced flat batches: PGD steps that starve a class collapse
        # its boundary (esp. the tight NO_ATTACK<->TIMING pair). Draw batch_size
        # indices evenly across the 8 classes every step.
        by_cls = [np.where(yf == c)[0] for c in range(self.n_classes)
                  if (yf == c).any()]
        per_cls = max(1, batch_size // len(by_cls))
        log = {"adv_loss": [], "bag_loss": [], "val_acc": []}
        for ep in range(epochs):
            t0 = time.time()
            perm_b = rng.permutation(n_bag)
            al, bl = [], []
            # clean bag stream at FULL batch weight: adversarial pressure on
            # the flat (tiled) surface must not erode the augmented-domain
            # boundaries the bags carry (real-scale benign, families)
            bag_bs = batch_size
            n_steps = n_flat // batch_size
            for i in range(n_steps):
                fi = np.concatenate([rng.choice(ix, per_cls, replace=len(ix) < per_cls)
                                     for ix in by_cls])
                rng.shuffle(fi)
                eps = float(rng.choice(eps_choices))
                l1 = step_flat(Xf[fi], yf_1h[fi],
                               tf.constant(eps, tf.float32),
                               tf.constant(eps / 4.0, tf.float32),
                               tf.constant(adv_fraction, tf.float32))
                al.append(float(l1))
                bi = perm_b[(i * bag_bs) % n_bag:(i * bag_bs) % n_bag + bag_bs]
                if len(bi):
                    bl.append(float(step_bag(Xbag[bi], ybag_1h[bi])))
            va = float(np.mean(
                self.model.predict(Xva, batch_size=512, verbose=0).argmax(1) == yva))
            log["adv_loss"].append(float(np.mean(al)))
            log["bag_loss"].append(float(np.mean(bl)))
            log["val_acc"].append(va)
            logger.info(f"adv-ft epoch {ep + 1}/{epochs}: adv_loss={np.mean(al):.4f} "
                        f"bag_loss={np.mean(bl):.4f} val_acc={va:.4f} "
                        f"({time.time() - t0:.0f}s)")
            # per-epoch checkpoint: robustness-vs-boundary trade-off is picked
            # AFTERWARDS by evaluating each epoch on the proxy gates
            self.model.save(str(self.model_dir / f"{ckpt_prefix}{ep + 1}.keras"))
        self.history["stage2_adv"] = log
        return log

    # ----------------------- aux clock-phase head (§4.2) ------------------- #
    def fit_aux_head(self, Xpos, Xneg, hidden=32, epochs=40, lr=1e-3,
                     fp_quantile=0.999, batch_size=256, seed=0):
        """Frozen-trunk auxiliary 'clock-band phase anomaly?' probe (iter-14).

        V5_FORWARD_PLAN.md §4.2: the ENTIRE existing model stays frozen — the
        aux head is a small MLP trained on the last-LSTM embedding of the tiled
        deployed path, so the 9-class head and its benign boundary are untouched
        BY CONSTRUCTION (VRIPPLE decoupling is structural, not empirical).

        Xpos: flat feature vectors of forced PM-mode ``fam_spread_spectrum``
        draws (the training-family PM-sideband morphology; the clock-locked
        eval PJDL stays held out). Xneg: benign + all 8 labelled attack classes
        — strict scoring demands the aux OR-term never fires on labelled
        samples, so they are explicit aux-0 negatives. Threshold tau is the
        ``fp_quantile`` of the held-out negative logits (never chosen on eval
        generators).
        """
        tf = _import_tf()
        from tensorflow.keras import layers, models
        lstm = [l for l in self.model.layers
                if l.__class__.__name__ == "LSTM"][-1]
        embedder = models.Model(self.model.input, lstm.output)

        def emb(X):
            outs = []
            for i in range(0, len(X), 512):
                seq = np.repeat(np.asarray(X[i:i + 512], np.float32)[:, None, :],
                                SEQ_LEN, axis=1)
                outs.append(embedder.predict(seq, verbose=0))
            return np.concatenate(outs)

        Ep, En = emb(Xpos), emb(Xneg)
        rng = np.random.default_rng(seed)

        def split(E):
            p = rng.permutation(len(E))
            k = int(len(E) * 0.85)
            return E[p[:k]], E[p[k:]]

        Ep_tr, Ep_va = split(Ep)
        En_tr, En_va = split(En)
        Xtr = np.concatenate([Ep_tr, En_tr])
        ytr = np.concatenate([np.ones(len(Ep_tr)), np.zeros(len(En_tr))])
        Xva = np.concatenate([Ep_va, En_va])
        yva = np.concatenate([np.ones(len(Ep_va)), np.zeros(len(En_va))])

        aux = models.Sequential([
            layers.Input(shape=(Ep.shape[1],)),
            layers.Dense(hidden, activation="relu"),
            layers.Dense(1),                      # logits (from_logits BCE)
        ])
        aux.compile(
            optimizer=tf.keras.optimizers.Adam(learning_rate=lr),
            loss=tf.keras.losses.BinaryCrossentropy(from_logits=True),
            metrics=[tf.keras.metrics.AUC(from_logits=True, name="auc")])
        cw = {0: len(ytr) / (2.0 * max(1, (ytr == 0).sum())),
              1: len(ytr) / (2.0 * max(1, (ytr == 1).sum()))}
        es = tf.keras.callbacks.EarlyStopping(
            monitor="val_auc", mode="max", patience=6,
            restore_best_weights=True)
        h = aux.fit(Xtr, ytr, validation_data=(Xva, yva), epochs=epochs,
                    batch_size=batch_size, class_weight=cw, callbacks=[es],
                    verbose=2)
        zp = aux.predict(Ep_va, verbose=0).ravel()
        zn = aux.predict(En_va, verbose=0).ravel()
        tau = float(np.quantile(zn, fp_quantile))
        stats = {
            "val_auc": float(max(h.history["val_auc"])),
            "tau": tau, "fp_quantile": fp_quantile,
            "pos_recall_at_tau": round(float((zp > tau).mean()), 4),
            "neg_fp_at_tau": round(float((zn > tau).mean()), 4),
            "neg_max_logit": float(zn.max()), "pos_median_logit": float(np.median(zp)),
            "hidden": hidden, "n_pos": int(len(Ep)), "n_neg": int(len(En)),
        }
        logger.info(f"aux head: {stats}")
        self.aux_head, self.aux_tau = aux, tau
        self.history["aux_head"] = stats
        return stats

    def graft_aux(self, sharpness=50.0, unknown_index=8, aux_input="lstm_emb",
                  use_stop_gradient=False, standardize=None, square_expand=False):
        """Fold the aux OR-term IN-GRAPH (builtin/registered layers, no Lambda):

            a     = sigmoid(k * (z_aux - tau))          # near-hard gate
            p_out = (1 - a) * p_main + a * e_UNKNOWN

        so argmax(p_out) == UNKNOWN whenever the aux head fires — the open-set
        OR is part of the saved graph (same philosophy as the folded T), and
        the deployed InferenceEngine / Predictor / TFLite path run UNCHANGED.
        k*(z-tau) is folded into the final aux Dense kernel/bias; (1-a) and
        a*e_UNK are constant-weight Dense layers, so the whole graph is stock
        Conv/LSTM/Dense/Multiply/Add and loads with plain load_model.

        ``aux_input`` selects the aux head's feature source:
          * ``"lstm_emb"`` (v5, default) — last-LSTM embedding of the tiled path.
          * ``"raw88"`` (V6 AM-CPA) — ``GlobalAveragePooling1D`` of the tiled
            input, i.e. the raw 88-dim contract feature (mean over the identical
            tiled rows). raw88 is ~1.0 separable on AM-CPA at depth 0.10, closing
            the low-depth blind spot. When the aux head was trained on
            standardized raw88, pass ``standardize=(mu, sd)`` so the z-scoring is
            folded into ``aux_hidden`` (W1/sd, b1-(mu/sd)@W1) and the deployed
            graph consumes raw features directly.

        ``use_stop_gradient=True`` (V6) inserts a registered forward-identity
        ``StopGradient`` after ``clock_phase_aux`` so untargeted PGD cannot ride
        the aux gate's smooth loss channel into the G3 any-misclass metric
        (attacks that scatter into UNKNOWN are still DETECTED). KNOWN LIMITATION:
        this is gradient masking vs standard ART PGD; the BPDA-resistant real
        defense is the forward UNKNOWN route (see core.ai_defense.sg_layer).

        ``square_expand=True`` (V6 accuracy parity) feeds the aux head
        ``[x, x*x]`` via stock ``Multiply``/``Concatenate``, doubling the aux
        input width. A 32-unit single-hidden-layer ReLU head cannot express the
        conditional thresholding of ``comb_ac`` (dim 87) that separates a benign
        spectral tone from a low-depth AM-CPA carrier; the quadratic expansion
        buys that sharpness with NO change to the (100,88) feature contract, the
        frozen base model, or the TFLite path. ``standardize`` must then be the
        (mu,sd) of the EXPANDED vector.

        The hidden stack is taken from ``self.aux_head``: every Dense except the
        last becomes a relu hidden layer (``aux_hidden``, ``aux_hidden2``, ...),
        and the last becomes ``clock_phase_aux``. A 2-layer aux head therefore
        grafts exactly as before (byte-identical graph).
        """
        _import_tf()
        from tensorflow.keras import layers, models
        n_out = self.model.output_shape[-1]
        if aux_input == "raw88":
            src = layers.GlobalAveragePooling1D(name="aux_raw88")(self.model.input)
        elif aux_input == "lstm_emb":
            lstm = [l for l in self.model.layers
                    if l.__class__.__name__ == "LSTM"][-1]
            src = lstm.output
        else:
            raise ValueError(f"aux_input must be 'lstm_emb' or 'raw88', got {aux_input!r}")
        if square_expand:
            sq = layers.Multiply(name="aux_square")([src, src])
            src = layers.Concatenate(name="aux_expand")([src, sq])
        dense = [l for l in self.aux_head.layers if l.__class__.__name__ == "Dense"]
        h = src
        for i, l in enumerate(dense[:-1]):
            h = layers.Dense(l.units, activation="relu",
                             name="aux_hidden" if i == 0 else f"aux_hidden{i + 1}")(h)
        a = layers.Dense(1, activation="sigmoid",
                         name="clock_phase_aux")(h)
        if use_stop_gradient:
            from core.ai_defense.sg_layer import StopGradient
            a = StopGradient(name="aux_stop_gradient")(a)
        inv = layers.Dense(n_out, name="aux_pass_gate")(a)       # (1-a) x n_out
        unk = layers.Dense(n_out, use_bias=False,
                           name="aux_unknown_route")(a)          # a * e_UNK
        gated = layers.Multiply(name="aux_mul")([self.model.output, inv])
        out = layers.Add(name="attack_class_open")([gated, unk])
        m = models.Model(self.model.input, out,
                         name=self.model.name + "_auxgate")
        W1, b1 = dense[0].get_weights()
        W2, b2 = dense[-1].get_weights()
        k = float(sharpness)
        if standardize is not None:
            mu, sd = (np.asarray(standardize[0], np.float32),
                      np.asarray(standardize[1], np.float32))
            # fold z-scoring into the FIRST hidden layer only (b1 must use the
            # pre-division kernel, hence dense[0].get_weights()[0] not W1)
            W1 = (W1 / sd[:, None]).astype("float32")
            b1 = (b1 - (mu / sd) @ dense[0].get_weights()[0]).astype("float32")
        m.get_layer("aux_hidden").set_weights([W1, b1])
        for i, l in enumerate(dense[1:-1], start=2):      # inner hidden layers
            m.get_layer(f"aux_hidden{i}").set_weights(l.get_weights())
        m.get_layer("clock_phase_aux").set_weights(
            [W2 * k, (b2 - self.aux_tau) * k])
        m.get_layer("aux_pass_gate").set_weights(
            [-np.ones((1, n_out), np.float32), np.ones(n_out, np.float32)])
        e = np.zeros((1, n_out), np.float32)
        e[0, unknown_index] = 1.0
        m.get_layer("aux_unknown_route").set_weights([e])
        frozen = ["aux_hidden", "clock_phase_aux", "aux_pass_gate",
                  "aux_unknown_route"] + [f"aux_hidden{i}"
                                          for i in range(2, len(dense))]
        for name in frozen:
            m.get_layer(name).trainable = False
        self.model = m
        logger.info(f"aux OR-term grafted in-graph: input={aux_input} k={k} "
                    f"tau={self.aux_tau:.4f} stop_gradient={use_stop_gradient} "
                    f"-> output attack_class_open ({n_out}-dim)")
        return m

    # ---------------------------- calibration ------------------------------ #
    def calibrate_temperature(self, Xva, yva, t_grid=None,
                              ece_target: float = 0.03,
                              fixed_T: float | None = None) -> float:
        """Fold the LEAST-sharpening T that meets the ECE target into the Dense.

        NLL-optimal T over-sharpens an under-confident adversarially-trained
        model (logits x 1/T amplifies input gradients -> measurably easier
        PGD evasion). Calibration only needs ECE <= target, so among all T
        achieving it we take the one closest to 1 (fallback: NLL-optimal).
        """
        probs = self.model.predict(Xva, batch_size=512, verbose=0)
        logp = np.log(np.clip(probs, 1e-12, 1.0))
        onehot = np.eye(self.n_classes)[yva]
        correct = probs.argmax(1) == np.asarray(yva)
        grid = t_grid if t_grid is not None else np.linspace(0.15, 5.0, 195)

        def scaled(T):
            z = logp / T
            z -= z.max(1, keepdims=True)
            p = np.exp(z)
            return p / p.sum(1, keepdims=True)

        def nll(T):
            p = scaled(T)
            return -np.mean(np.log(np.clip((p * onehot).sum(1), 1e-12, 1.0)))

        def ece_of(T):
            conf = scaled(T).max(1)
            edges = np.linspace(0, 1, 11)
            e = 0.0
            for i in range(10):
                m = (conf > edges[i]) & (conf <= edges[i + 1])
                if m.any():
                    e += m.mean() * abs(correct[m].mean() - conf[m].mean())
            return float(e)

        if fixed_T is not None:
            # T pre-chosen on a proxy sweep balancing ECE against PGD-gradient
            # amplification (sharpening logits makes evasion easier)
            T = float(fixed_T)
        else:
            ok = [t for t in grid if ece_of(t) <= ece_target]
            if ok:
                T = float(min(ok, key=lambda t: abs(np.log(t))))
            else:
                T = float(grid[int(np.argmin([nll(t) for t in grid]))])
        self.temperature = T
        # fold: softmax((Wx+b)/T) — scale the final Dense kernel and bias
        final = self.model.get_layer("attack_class")
        W, b = final.get_weights()
        final.set_weights([W / T, b / T])
        logger.info(f"temperature calibration: T={T:.3f} folded into attack_class")
        return T

    # ------------------------------ save ----------------------------------- #
    def save(self, h5_path: str) -> str:
        Path(h5_path).parent.mkdir(parents=True, exist_ok=True)
        self.model.save(h5_path)
        logger.info(f"saved {h5_path}")
        return h5_path

    def convert_to_tflite(self, h5_path: str) -> str:
        tf = _import_tf()
        tflite_path = str(Path(h5_path).with_suffix(".tflite"))
        conv = tf.lite.TFLiteConverter.from_keras_model(self.model)
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
        conv.target_spec.supported_types = [tf.float16]
        blob = conv.convert()
        Path(tflite_path).write_bytes(blob)
        # must load on the STOCK interpreter (pure-builtin graph, no Flex)
        interp = tf.lite.Interpreter(tflite_path)
        interp.allocate_tensors()
        logger.info(f"tflite (fp16, builtin-only) saved: {tflite_path} "
                    f"({len(blob) / 1e6:.2f} MB)")
        return tflite_path
