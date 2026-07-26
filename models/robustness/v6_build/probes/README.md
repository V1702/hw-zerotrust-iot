# v6 aux-gate probes (preserved from the 2026-07-23 Workstream A session)

Read-only diagnostic scripts. **None of these are part of the build or eval path** — they fit only
on training-side generators and use eval-side generators for MEASUREMENT only. Run from the repo
root (`python models/robustness/v6_build/probes/<name>.py`).

| Script | What it does |
|---|---|
| **`ceiling_probe3.py`** | **The decisive one.** Shows a rule clearing all three AM-CPA bars exists on the frozen 88-dim features: HGB(400 trees) and a *graftable* distilled MLP(64,32), with `tau` calibrated on a **held-out** benign-only `_base` pool. This is the constructive counterexample that falsified the "feature-space collision" reading. |
| `ceiling_probe.py`, `ceiling_probe2.py`, `ceiling_probe4..6.py` | Earlier/adjacent ceiling explorations (per-dim AUCs, `comb_ac` isolation, capacity sweeps). |
| `diag_fires.py` | Reproduces the `deployment_readiness` benign pool exactly and scores it with the aux head → fire indices, logits, margins, morphology (source of `reports/v6_benign_fire_diagnosis.json`). |
| `probe_head.py` | Loads an aux checkpoint and scores arbitrary pools; infers capacity via `hid = int(ck["w0"].shape[1])` (don't hardcode `Dense(32)`). |

Context, results and traps: see `V6_AUX_GATE_LEDGER.md` in the repo root.
