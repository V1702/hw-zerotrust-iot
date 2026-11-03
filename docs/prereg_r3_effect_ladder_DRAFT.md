# DRAFT pre-registration: R3 effect-size ladder (NOT REGISTERED, NOT RUN)

**Status: DRAFT for the reviewer. It is not a pre-registration until the reviewer approves it and it is committed
under a non-DRAFT name. This file authorises no board time and sets no gate thresholds.**
Any result is labelled EXPLORATORY characterisation, MEASURED-HW, loaded dev host. It never PASSes or FAILs as a gate;
the acceptance criteria below only decide whether a measurement is valid.

**Purpose.** Replace the assumed effect sizes (13, 2-4, 3 counts) with measured ones before a calibration route is
chosen. Today the only measured attack-like shift is Phase A's -164.2 counts. The check B positive control was never
run.

## 1. Stimulus inventory on 6698a72d (F2: RTL and docs read, no board)

The prod bitstream 6698a72d was built from 4f26323 (`vlsi/r3/build/r3_prod.bit.provenance.json`). The RTL below is
the current tree. `git diff 4f26323 9f39004 -- vlsi/r3/rtl` is empty, so the line numbers below hold for the prod
bitstream.

| stimulus | where | control | amplitude |
|---|---|---|---|
| Co-tenant power waster: N = 800 free-running 3-stage ROs, each toggling a flop | `vlsi/r3/rtl/waster_r3.sv:10-31`; instance `r3_core.sv:271` (`N_WASTE` = 800, `r3_core.sv:35`; `r3_top.sv:67` does not override it) | `stim_req` = bit 1 of register 0x0030 (`r3_core.sv:513`); `stim_on = stim_req && !quiet` (`r3_core.sv:267`), forced off in PUF_READ (`fsm_r3.sv:29`); host `set_workload(on, stim)` (`vlsi/r3/host/r3_hw.py:212-213`) | **Binary, on or off.** N is a synthesis parameter, so there is no runtime step. The onset is timestamped (`stim_ts`, `r3_core.sv:281`, read at 0x0034/0x0084) |
| AES workload with LFSR plaintext | `r3_core.sv:221,225` | `wl_en` = bit 0 of 0x0030 | On or off. This is the monitored workload itself, not an attack |
| Host-chosen plaintext, one op per `go_pulse` | `r3_core.sv:225` (`pt_host`, written at 0x0070-0x007C, `r3_core.sv:509-510`); `go_pulse` at 0x0080 (`r3_core.sv:520`) | Host writes, one op per write | Data-dependent, so it could in principle be graded by plaintext Hamming weight (0-128). The effect is unknown and may be zero. Ops are host-paced, far below the 84,700 ops/s CM-on rate |
| Phase A positive control (the -164.2 measurement) | `config/r3_regime_char.json:77-79`; `vlsi/r3/host/regime_char.py:530` | The same waster: one block of cell D with `set_workload(True, stim=True)` | The same binary waster |
| Check B positive control | `vlsi/r3/host/cm_check_b.py:74-94` | The same waster | Never run |

**No stimulus on 6698a72d can produce a graded per-op effect.** The waster is the only attack-like source, and it has
one level. Graded options:

- (i) Host time-duty of `stim_req`. This gives a mix of full-on and off blocks, not a smaller per-block shift. Each
  block is about 0.13 ms (11 ops at 11.8 µs), far shorter than any host write cycle.
- (ii) Plaintext Hamming weight. This is a data-dependent effect, not a supply attack, and its size is unknown.
- (iii) A waster with selectable banks or a runtime N. This needs re-synthesis and is out of scope.

## 2. Levels (CM on, uncalibrated / QUARANTINED, output closed, as in Phase A)

| level | setting | what it measures |
|---|---|---|
| L0 | `wl_en` = 1, `stim_req` = 0 | Reference |
| L1 | `wl_en` = 1, `stim_req` = 1 (continuous) | The one hardware amplitude: block-mean shift, block SD under stimulus, onset transient |
| L2a / L2b | `stim_req` toggled by the host with on-fraction 0.25 / 0.5 over a 1-s period (host-timed, logged) | Whether partial windows give intermediate window-level hit rates. It is a mixture, not a graded per-block shift. Also measures the host toggle latency |
| L3-0 / L3-64 / L3-128 | `wl_en` = 0, host ops with plaintext Hamming weight 0 / 64 / 128 (fixed keys, random bit positions per op, seeded) | Whether a data-dependent effect is visible to the detector at all, and its size |

## 3. Design and analysis

- Paired, interleaved design: 1 min L0, then 1 min of the level, repeated. Order within each pair is randomised
  (seed fixed before the run). Readouts use the leg 1 config (`config/r3_drift_legs_v3.json` `readout`), with the
  same sysmon cadence in both halves.
- Primary output per level: the mean of the per-pair differences of block-mean B0 (counts), with a 95 % CI (t over
  pairs, plus a pair-bootstrap; the wider is reported).
- Secondary outputs:
  - block SD per level;
  - offline-judged block hit rate at thr_b 9.13 and the offline ALARM rate per 16-block window;
  - for L1, the onset transient from `stim_ts`;
  - for L2, the window hit rate against the on-fraction.
- **Validity (acceptance) criteria**, decided before the data:
  - (a) L1 |shift| ≥ 3 counts/op, the existing positive-control floor (`config/r3_regime_char.json:79`); else VOID.
  - (b) Each level's 95 % CI half-width ≤ 0.5 counts; else that level is INCONCLUSIVE, with no retry in the run.
  - (c) The L0 halves are stable: the slope of L0 pair means is ≤ 0.5 counts/h; else the run is flagged
    drift-confounded.
  - (d) No guard trip (§5).
- **Operating-characteristic power check, to be coded and run before registration (zero board hours).** Resample
  leg 1 MEASURED-HW readouts into pseudo-pairs with a planted step d ∈ {0, 0.5, 1, 2, 4, 13} counts. Report:
  - P(CI half-width ≤ 0.5);
  - the coverage of the true d;
  - P(CI excludes 0) for each d.

  The design is runnable if P(half-width ≤ 0.5) ≥ 0.95 and coverage ≥ 0.93. A mutation (planted d with the pairing
  removed) must widen the CI.

  ESTIMATE until then: the leg 1 Allan floor is 0.24-0.26 counts at 10-400 s, so the SD of a 1-min pair difference
  is about √2 · 0.25 ≈ 0.35. With 20 pairs, the half-width is about 2.09 · 0.35 / √20 ≈ 0.17 counts.

## 4. Run counts and board hours

| item | pairs | hours |
|---|---|---|
| measured power-off before programming | - | ≥ 1.0 (unpowered) |
| hold-off after programming. Pairing cancels slow drift; leg 1 settling τ ≈ 19 min gives ≈ 0.02 counts/min at 0.5 h | - | 0.5 |
| L0 / L1 | 30 | 1.0 |
| L2a, L2b | 20 each | 1.33 |
| L3-0 / 64 / 128 vs L0 | 20 each | 2.0 |
| transitions, register writes, checkpoints (estimate) | - | 0.5 |
| **total** | | **≈ 6.3 (5.3 powered)** |

L1 alone (the positive control that check B never ran) needs about 2.5 h, 1.5 of them powered. One programming per
run. Never reprogram mid-run.

## 5. Guards (stop, record, no retry within the run)

As the temperature-step draft §5:

- Any calibrated state or output open → stop. Uncalibrated, the stimulus cannot raise ALARM. An ALARM or margin_q
  means the board is not in the expected state.
- Die temperature outside 30-50 °C → stop.
- RC-R3-8 host pre-flight; stamped raw, sha256 in the manifest; batch nonce; append-only.
- BTNU only, never CPU-RESET.

## 6. Not decided here

- Any gate threshold or detection claim.
- Which calibration route is chosen.
- Whether a re-synthesised graded waster (option iii) is wanted.
