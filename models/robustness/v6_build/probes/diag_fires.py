"""A3.1 diagnostic probe (READ-ONLY): identify which benign eval traces the raw88
aux gate routes to UNKNOWN. Reproduces the deployment_readiness benign pool exactly
(rng=default_rng(EVAL_SEED), gen_normal first in CLASS_GENERATORS), scores it with
the trained aux head from the checkpoint AND with the real grafted candidate model
(the actual decision path). Touches no generator, no metric."""
import contextlib, io, json
import numpy as np
with contextlib.redirect_stderr(io.StringIO()):
    from tensorflow import keras
    from tensorflow.keras import layers, models
from core.ai_defense import sg_layer  # noqa: F401  (registers StopGradient)
from models.robustness.art_wrapper import EVAL_SEED, TRACE_LEN, CLASS_GENERATORS
from models.training_data.generate_dataset import batch_power_features

FEATURE_VERSION = 2
CK = "models/trained/_v6_auxhead.npz"
ck = np.load(CK)
mu, sd, tau_pool = ck["mu"], ck["sd"], ck["tau_pool"]
aux = models.Sequential([layers.Input((88,)), layers.Dense(32, activation="relu"),
                         layers.Dense(1)])
aux.set_weights([ck[f"w{i}"] for i in range(len(aux.get_weights()))])
zt = aux.predict((tau_pool - mu) / sd, verbose=0).ravel()

# exact reproduction of the eval benign pool: cls 0 = gen_normal, drawn FIRST
rng = np.random.default_rng(EVAL_SEED)
raw = CLASS_GENERATORS[0](400, TRACE_LEN, rng)
F = batch_power_features(raw, FEATURE_VERSION).astype("float32")
logit = aux.predict((F - mu) / sd, verbose=0).ravel()

print(f"benign aux logit: max={logit.max():.4f} p99={np.quantile(logit,0.99):.4f} "
      f"p95={np.quantile(logit,0.95):.4f} median={np.median(logit):.4f}")
order = np.argsort(logit)[::-1][:8]
print("top-8 benign by aux logit: " +
      ", ".join(f"#{i}={logit[i]:.4f}" for i in order))

out = {"benign_top8": {int(i): round(float(logit[i]), 4) for i in order}, "by_tau_q": {}}
for q in (0.980, 0.985, 0.990, 0.995):
    tau = float(np.quantile(zt, q))
    hard = np.where(logit > tau)[0]
    cand = f"models/trained/_v6_auxgate_raw88_sg.h5" if q == 0.980 \
        else f"models/trained/_v6_tau{q:.3f}.h5"
    from models.robustness.evaluate_ood import Predictor
    p = Predictor(cand).distribution(F)["probs"]
    unk = np.where(p.argmax(1) == 8)[0]
    print(f"\nTAU_Q={q:.3f} tau={tau:7.4f}  hard-fire(logit>tau)={hard.tolist()}  "
          f"grafted UNKNOWN={unk.tolist()}")
    if len(unk):
        print("   routed traces: " + ", ".join(
            f"#{i}: aux_logit={logit[i]:.4f} (tau{'+' if logit[i]>tau else '-'}"
            f"{abs(logit[i]-tau):.4f}) p_unk={p[i,8]:.4f} "
            f"p_benign={p[i,0]:.4f}" for i in unk))
    out["by_tau_q"][f"{q:.3f}"] = {
        "tau": round(tau, 4), "model": cand,
        "hard_fire_idx": hard.tolist(), "grafted_unknown_idx": unk.tolist(),
        "unknown_detail": [{"idx": int(i), "aux_logit": round(float(logit[i]), 4),
                            "margin_vs_tau": round(float(logit[i] - tau), 4),
                            "p_unknown": round(float(p[i, 8]), 4),
                            "p_no_attack": round(float(p[i, 0]), 4)} for i in unk]}

# how far the aux logits of the routed traces must drop to stop routing at tau(0.98)
tau98 = float(np.quantile(zt, 0.980))
u0 = out["by_tau_q"]["0.980"]["grafted_unknown_idx"]
if u0:
    need = [round(float(logit[i] - tau98), 4) for i in u0]
    print(f"\nrequired aux-logit reduction at TAU_Q=0.980 for the {len(u0)} routed "
          f"benign traces: {need}  (max {max(need):.4f})")
    out["required_logit_reduction_at_0.980"] = need

# raw-domain characterization of the routed traces vs the benign population
if u0:
    sp = np.abs(np.fft.rfft(raw - raw.mean(-1, keepdims=True), axis=-1))
    d = {"std": raw.std(-1), "ptp": np.ptp(raw, axis=-1),
         "spec_peak_ratio": sp[:, 1:].max(-1) / (sp[:, 1:].mean(-1) + 1e-9),
         "peak_bin": (sp[:, 1:].argmax(-1) + 1).astype(float)}
    print("\n            metric |  routed (mean)  |  pop mean  |   pop p99")
    for k, v in d.items():
        print(f"  {k:>16s} | {v[u0].mean():14.4f}  | {v.mean():9.4f}  | "
              f"{np.quantile(v, 0.99):9.4f}")
    out["routed_descriptors"] = {k: [round(float(v[i]), 4) for i in u0]
                                 for k, v in d.items()}
    out["pop_descriptors"] = {k: {"mean": round(float(v.mean()), 4),
                                  "p99": round(float(np.quantile(v, 0.99)), 4)}
                              for k, v in d.items()}

json.dump(out, open("models/robustness/reports/v6_benign_fire_diagnosis.json", "w"),
          indent=2)
print("\nwrote models/robustness/reports/v6_benign_fire_diagnosis.json")
