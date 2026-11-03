# DRAFT: R3 rebuild scope, one new bitstream (DESIGNED-ONLY; nothing synthesised)

**Status: DRAFT, DESIGNED-ONLY.** No RTL is written, nothing is synthesised, and no board time is authorised by this
file. Every LUT figure below is an ESTIMATE from the routed utilisation reports of the current prod build. None is
POST-ROUTE for the new design.

## 0. Baseline: what the estimate starts from

- Prod bitstream 6698a72d, built from 4f26323 (`vlsi/r3/build/r3_prod.bit.provenance.json`).
- Routed utilisation, `vlsi/r3/build/r3_prod_utilization.rpt` (28 Oct 2026, design state Routed):
  - Slice LUTs: **20,945 / 32,600**, 64.25 %. Of these, 19,879 are logic and 1,066 are memory.
  - Registers: 20,124. DSPs: 17. XADC: **0 / 1** (the XADC primitive is not instantiated).
- Budget: **24,450 LUTs** (75 % of 32,600). Headroom today: **3,505 LUTs**.
- Per instance, from `vlsi/r3/build/r3_prod_utilization_hier.rpt`:

| instance | LUTs |
|---|---|
| u_sens (sensor_r3, N_RO = 16) | 1,999 |
| u_det (detector_r3, 17 DSP) | 840 |
| u_waste (waster_r3, N = 800) | 1,728 |
| u_rec (rec_r3) | 6,261 |
| u_kdf (hkdf_r3) | 3,163 |
| u_fsm (fsm_r3) | 872 |
| u_cdc (axil_cdc_r3) | 740 |

## 1. The four changes

### (a) XADC die temperature, readable by the secure controller

- **What.** Instantiate XADC (one primitive, currently 0 / 1) in continuous-sequencer mode with the temperature
  channel only. Its DRP is read by the secure controller, not only by JTAG.
- **Registers.** A read-only register holds the 12-bit code (LSB 503.975/4096 = 0.1230 °C; see H4 in
  `docs/r3_prereg_oc_stage.md`). A second register holds a sample counter, so a stale value can be detected.
- **What it fixes.** The controller and its log can see the temperature. Calibration and the check records can
  then carry T without a live Vivado `hw_sysmon` session. Phase A measured a -0.60 count shift from sysmon polling,
  and that polling would no longer be needed.
- **Constraint.** JTAG `hw_sysmon` and the fabric DRP share the XADC. A DRP-only design must not leave JTAG polling
  on during a measurement.
- **LUT estimate:** ~150 (DRP state machine, 2 registers, bus decode).

### (b) Differential reference ring

- **What.** One extra ring oscillator, placed next to the sensing rings and never toggled by the workload. The
  detector input becomes B0 minus the reference count, so common-mode supply and temperature drift cancels.
- **Constraints.** The reference ring needs its own Pblock and routing constraint, the same style as the
  untracked `vlsi/r3/constraints/r3_ro_route.tcl`, and ring-lock evidence like the existing rings. The
  subtraction width and the detector's variance model (sr2/se2) change, so the detector reference model and the
  calibration fit change too.
- **LUT estimate:** ~120 for the ring and counter (u_sens is 1,999 LUTs for 16 rings and their control, so about
  125 per ring) plus ~60 for the subtractor and register. Total ~180.

### (c) Block size selectable 11 / 22 / 44 / 88 by register, covered by the configuration digest

- **What.** Today the block size is fixed: `localparam int N_BLK = 11` with a 4-bit `bcnt`
  (`vlsi/r3/rtl/detector_r3.sv:87`, `:202`). The change needs:
  - a 7-bit counter;
  - S and V accumulators 3 bits wider;
  - wider squares for `s*s*var_off` and `thr2*V`. These may use more DSP slices; there are 17 today and 120 on the
    device.
  - a 2-bit `blk_sel` register, writable only while uncalibrated.
- **Digest.** `blk_sel` goes into the 256-bit `cfg_digest` (`r3_core.sv:181`, read at 0x0360). A calibration
  is then bound to the block size it was fitted at, and a changed `blk_sel` makes the stored calibration invalid
  (output closed).
- **Threshold.** It scales with block size: at 88 ops the block SD is 0.675 and the minimum detectable shift is
  3.30 counts, against 8.75 at 11 ops. The calibration file must carry one threshold per size, or the selected
  one.
- **Latency.** At 88 ops the detection latency rises by about 14.6 ms.
- **LUT estimate:** ~250 (counter, wider accumulators and compare, register, mux, digest input). This does not
  count any DSP growth.

### (d) Re-calibration at every programming is mandatory, with the output closed until it completes

- **Why.** Check D re-took the anchor after each of its 23 reprogrammings (stage 1d). The rebuild makes that a
  rule of the hardware.
- **What.** After configuration the FSM starts in UNCAL with the output closed. It stays there until a fresh
  CTL_CALIB is accepted for this programming. A calibration kept across a programming is refused.
- **How it is bound.** A per-programming nonce is drawn at power-up (from the PUF/TRNG path, or a free-running
  counter latched at DONE). It goes into the calibration MAC, so a replayed calibration from an earlier
  programming fails.
- **LUT estimate:** ~150 (nonce register, FSM arc, MAC input).

### Total

| item | LUTs (estimate) |
|---|---|
| (a) XADC | 150 |
| (b) reference ring | 180 |
| (c) block select | 250 |
| (d) recal at programming | 150 |
| routing and replication margin (+30 %) | 220 |
| **total added** | **≈ 950** |
| **new design** | **≈ 21,900 / 24,450** (≈ 67 % of the device) |

It fits, with about 2,550 LUTs left. This is an estimate: only a synthesis run can confirm it, and that run needs an
explicit owner go.

## 2. R3 re-verification triggered

A new bitstream is a new design. Every R3 claim made on 6698a72d must be re-earned on it, and none carries over.

| # | item | why it re-runs | tier when done |
|---|---|---|---|
| 1 | Formal P1-P7 and P2F (`vlsi/r3/formal/r3.sby`, `r3_props.sv`) | detector, FSM and digest changed | FORMAL |
| 2 | Formal mutation matrix (every property killed by its mutant) | as above | FORMAL |
| 3 | The 64 CDC crossings (`vlsi/r3/formal/cdc`) and the CDC report | new XADC DRP and register paths | FORMAL + POST-ROUTE |
| 4 | Post-route timing, DRC, methodology, bus skew | new netlist | POST-ROUTE |
| 5 | Ring lock: route and placement evidence for every ring, including the new reference ring | new placement | POST-ROUTE |
| 6 | Gate-level and RTL sims (cocotb detector reference, bit-exact against `r3_ref.DetectorRef` at each block size) | detector model changed | RTL-SIM, GATE-SIM |
| 7 | PUF 20/20 re-enrolment and reproducibility | placement moves the PUF ROs | MEASURED-HW |
| 8 | Calibration (A-R3-3 / A-R3-3b fit) per block size used | new variance model and threshold | MEASURED-HW |
| 9 | Phase A (regime characterisation, waster positive control) | new detector input | MEASURED-HW |
| 10 | CM checks A, B, C, D | each was measured on 6698a72d | MEASURED-HW |
| 11 | Drift legs (A-R3-7 successor: smoke, leg 1, leg 2) | new drift behaviour expected (that is the point of (b)) | MEASURED-HW |
| 12 | Key-leak and zeroise builds and their checks, since the digest and FSM changed | variants must match prod | POST-ROUTE + MEASURED-HW |
| 13 | New pre-registrations for (a)-(d) themselves: the reference-ring cancellation, block-size OC, recal-at-programming refusal (mutation: a replayed calibration must be refused) | new claims | registered before data |

## 3. Board-hour estimate (ESTIMATE, from the 6698a72d campaign; not measured for the new design)

| item | hours |
|---|---|
| PUF 20/20 (20 power cycles) | 3 |
| calibration, per block size, 2 sizes | 4 |
| Phase A | 3 |
| checks A-C | 6 |
| check D (24 boots, each a programming and anchor) | 8 |
| drift smoke + leg 1 + leg 2, each with ≥ 1 h measured power-off | 12 |
| reference-ring cancellation, block-size OC, recal refusal | 4 |
| temperature-step and waster session (`docs/r3_board_session_plan_DRAFT.md` equivalent) | 12.5 |
| **total** | **≈ 52 board hours** (± 30 %; one STOP or INCONCLUSIVE adds its segment again under a new registration) |

## 4. Not decided here

- Whether to rebuild at all.
- The synthesis go.
- Ring placement.
- The nonce source for (d).
- Which block sizes get calibrated.
- Whether the 6698a72d session (`docs/r3_board_session_plan_DRAFT.md`) runs before the rebuild. It can: it measures
  k, the waster effect and σ_anchor, which size (b) and (c).

**Status: DRAFT, DESIGNED-ONLY.**
