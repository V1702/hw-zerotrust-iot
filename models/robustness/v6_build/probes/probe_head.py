"""READ-ONLY probe: benign-eval aux logits for a given aux checkpoint, and the
TAU_Q needed to clear every benign fire. No generator/metric is touched."""
import contextlib, io, sys, json
import numpy as np
with contextlib.redirect_stderr(io.StringIO()):
    from tensorflow.keras import layers, models
from models.robustness.art_wrapper import EVAL_SEED, TRACE_LEN, CLASS_GENERATORS
from models.training_data.generate_dataset import batch_power_features

CK = sys.argv[1]
ck = np.load(CK)
mu, sd, tau_pool = ck["mu"], ck["sd"], ck["tau_pool"]
hid = int(ck["w0"].shape[1])          # infer aux capacity from the checkpoint
aux = models.Sequential([layers.Input((88,)), layers.Dense(hid, activation="relu"),
                         layers.Dense(1)])
aux.set_weights([ck[f"w{i}"] for i in range(len(aux.get_weights()))])
zt = aux.predict((tau_pool - mu) / sd, verbose=0).ravel()

rng = np.random.default_rng(EVAL_SEED)
raw = CLASS_GENERATORS[0](400, TRACE_LEN, rng)
F = batch_power_features(raw, 2).astype("float32")
lg = aux.predict((F - mu) / sd, verbose=0).ravel()

print(f"ckpt={CK}")
top = np.argsort(lg)[::-1][:8]
print("top-8 benign aux logits: " + ", ".join(f"#{i}={lg[i]:.4f}" for i in top))
for q in (0.980, 0.982, 0.985, 0.988, 0.990):
    tau = float(np.quantile(zt, q))
    fires = np.where(lg > tau)[0]
    print(f"  TAU_Q={q:.3f} tau={tau:7.4f}  hard-fires={len(fires)} {fires.tolist()}")
# smallest TAU_Q that clears ALL benign hard-fires
need = lg.max()
q_need = float((zt <= need).mean())
print(f"\nmax benign logit = {need:.4f}  -> TAU_Q must exceed {q_need:.5f} "
      f"(tau > {need:.4f}) to clear every benign fire")
print(f"tau(0.980) = {np.quantile(zt,0.980):.4f}; required headroom = "
      f"{need - np.quantile(zt,0.980):+.4f}")
