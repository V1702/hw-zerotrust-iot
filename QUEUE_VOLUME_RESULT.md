# QUEUE VOLUME — result (close-out item (3))

Executed **2026-08-06** against `QUEUE_VOLUME_PLAN.md` (committed at `0b59489`).
**Nothing promoted. No flag set. No model, no training, no artefact touched.**
Five md5s unchanged before and after.

---

## 0. The answer in four lines

- **Harness cadence (DERIVED, REAL silicon, UART-throttled test wrapper):**
  **8 688 cycles/encryption = 347.52 µs**, **2 877.5 strobes/s**, **44.96 windows/s**
  at `WIN_STRIDE=64` → **3 884 669 windows/board/day**. A 2048-strobe campaign takes
  **711.6 ms**.
- **Volume at that cadence is not adjudicable**: 0 (benign_plain) / **25 911**
  (benign_mixture) / **180 443** (benign_vripple) items/board/day, tumbling.
- **The decision-relevant number is the inversion:** to hold **20 items/board/day** you may
  poll a board at most **once per ~29 s** (benign_mixture) to **once per ~201 s**
  (benign_vripple); against the §4.8 REAL-silicon 95% upper bound, **once per ~86 s**.
- **This is a staffing answer, not a safety answer.** The real-silicon queue rate is **0**
  (0/183 offline, 0/123 live), so the true load is bounded above regardless of cadence.

---

## 1. The framing, restated because it governs everything below

Every cadence number here is **HARNESS CADENCE (REAL silicon, UART-throttled
characterisation wrapper)**. It is **not** the fielded cadence and must never be quoted as
one. `v84_fpga_top`'s campaign FSM blocks in `S_SEND`/`S_WAIT_TX` on a UART transmitter
that a fielded node would not have: **99.63 % of the period is UART wait**, against ~32
cycles of real AES + sensor work. A timed campaign measures the harness.

The bitstream was **not** re-synthesised to add a timestamp probe (plan §3). The RTL, the
`.bit` and the `.ltx` are untouched; only a new capture *script* was added.

---

## 2. L1 — the derivation (G1)

`vlsi/sca/campaign_cadence.py` → `vlsi/reports/campaign_cadence.json`.

The campaign FSM has **no data-dependent stalls**, so the strobe period is a constant of
the committed RTL rather than a distribution. The script is a cycle-accurate control-path
model of the five modules in the loop (top FSM, `aes256_core`, `uart_tx`,
`power_proxy_sensor` g_fpga path, clock divider). Every constant carries a `file:line`.

Per-encryption FSM state occupancy, steady state:

| state | cycles | why |
|---|---:|---|
| `S_START` | 1 | asserts `aes_start`, reloads `gate_cnt` = `GATE_LEN` = 24 |
| `S_WAIT_DONE` | 1 | `aes_done` is **still high from the previous encryption** when the FSM samples it — the core drops `done` only one cycle after `start`. This is why the measurement gate is a fixed counter and not a decode of `S_WAIT_DONE` (`v84_fpga_top.sv:323-327`) |
| `S_WAIT_SAMP` | 29 | 24-cycle gate + 1 gate-fall detect + 4-cycle CDC settle in the sensor |
| `S_SEND` | 8 655 | UART wait |
| `S_WAIT_TX` | 1 | `tx_ready` is still high the cycle after the last byte is accepted |
| `S_NEXT` | 1 | |
| **total** | **8 688** | **347.52 µs at 25 MHz** |

Campaign: 2 × 1024 strobes = **2048**, matching the ILA depth exactly; **711.6 ms**.

Two by-products of the derivation worth keeping:

- **The per-phase 256-cycle `S_WARMUP` costs the campaign nothing.** Exactly three of the
  2047 inter-strobe gaps differ from 8 688, and the two phase-boundary gaps sum to
  *exactly* 2 × 8 688: the warm-up runs concurrently with the UART draining the previous
  frame's trailing byte, so it is given straight back. Asserted in the test suite, not
  just in prose.
- **The derivation disagrees with the plan's own §3 prediction, and the derivation wins**
  — which is what plan §6/L1 instructed should happen. See §3.

---

## 3. The plan's §3 estimate was wrong, and why: the UART drops 3 of its 7 bytes

Plan §3 predicted **607.6 µs**/encryption from 7 bytes × 217 clk/bit × 10 bits. The real
figure is **347.52 µs**, because **only 4 of the 7 frame bytes ever reach the wire**.

The mechanism, from `v84_fpga_top.sv:286-295` against `uart_tx.sv:37,46`:

1. In `S_SEND` the FSM sees `tx_ready` and registers `tx_valid <= 1`, `tx_data <= frame[i]`.
2. The next cycle the transmitter accepts that byte — but `busy` is a *register*, so
   `ready` is **still high on that same cycle**.
3. The FSM, still in `S_SEND`, therefore fires again immediately and presents `frame[i+1]`.
4. One cycle later `busy` is finally high, so `frame[i+1]` is **dropped**.

So `frame[0], frame[2], frame[4], frame[6]` are transmitted and `frame[1], frame[3],
frame[5]` — phase, `pp_sample[15:8]`, `ct_xor` — are lost. The model reports **8 192
bytes accepted, 6 144 dropped** over a campaign, and a period of exactly **4.00** UART
byte-slots.

**What this does and does not affect.** It does **not** touch any committed evidence: the
ILA strobe path is independent (`dbg_strobe` is raised once per encryption in
`S_WAIT_SAMP` regardless), all real captures came over JTAG, and the UART line is dead on
this host. It **does** mean the serial frame is malformed, so the UART readout path is
unusable as-is if anyone ever revives it. **It is recorded, not fixed** — fixing it means
re-synthesising the bitstream behind the project's strongest patent evidence, which plan
§3 forbids for exactly this reason.

---

## 4. L2 — the board (G2, G3)

`vlsi/syn/vivado/v84_ila_timed.tcl` (new; a copy of `v84_ila_multicapture.tcl` with
timestamps and an ILA status poll — **the RTL, the `.bit` and the `.ltx` are untouched**,
JTAG left at the 1 MHz the existing scripts force) →
`vlsi/reports/timed_runs/` → validated by `vlsi/sca/validate_timed_runs.py` →
`vlsi/reports/timed_runs_validation.json`.

**16 arms, 8 readbacks written, 5 admissible.** The plan budgeted ~6 arms for 3 good runs;
this took more because of two instrument defects found along the way (§4b). All corrupted
and inadmissible arms are listed in the evidence file — **none was silently dropped**.

| arm | outcome | admissible | arm→trig (human) | trig→full |
|---|---|---|---:|---:|
| 01 | captured | ✅ 2048, 1024/1024 | — | — |
| 02, 05, 06, 14, 15, 16, 21, 24 | **corrupted** (RO EMI → `hw_server` readback failure) | ✗ | — | — |
| 03, 04, 23 | captured but **inadmissible** | ✗ 2048 rows, but **1025/1023** | — | — |
| 11 | captured | ✅ | 164 143 ms | 495 ms |
| 12 | captured | ✅ | **4 781 ms** | 489 ms |
| 13 | captured | ✅ | 15 922 ms | 488 ms |
| 22 | captured | ✅ | 89 151 ms | 697 ms |

### 4a. G2 — the board agrees with the derivation to 0.9 %

**The reaction-free measurement (`G2_direct`): PASS.**

| | strobes/s |
|---|---:|
| L1 derivation | **2 877.5** |
| run 22, fitted from ILA `STATUS.SAMPLE_COUNT` (r² **0.9989**, 1 177 points) | **2 850.7** |
| arm 24, same fit, *supporting only* (readback failed → not admissible) | 2 898.5 |

**Ratio measured/derived = 0.991.** Two independent fits bracket the derivation from
below and above. The fit uses only polls taken *while the buffer was filling*, so it
measures the campaign and not the operator.

**G2 exactly as the plan wrote it (min `arm→full` within [1×, 4×] derived): FAIL, at
7.41×** — and the cause is *measured*, not argued. `arm→full` = human reaction +
campaign. On the best run (12) the excess over the derived duration is **4 558 ms** and
the **measured** `arm→trig` on that same run is **4 781 ms**: the excess is fully
attributable to the human. Per plan §9 a >4× miss means "the model of the FSM loop is
wrong" — that reading is **falsified here** by the direct rate measurement, which agrees
to 0.9 %. **The derivation was not adjusted to match anything** (plan §9 forbids it, and
nothing needed adjusting).

`trig→full` is deliberately **not** used to adjudicate G2: the first poll after the
trigger already sees a nonzero count (46 on run 22), so it spans only part of the
campaign and may legitimately fall below the derived duration.

### 4b. Two instrument defects found, both in the measuring apparatus

Neither touches the RTL, the bitstream, or any committed evidence.

1. **`CORE_STATUS` does not exist on `hw_ila`; the property is `STATUS.CORE_STATUS`.**
   Batch 1 polled the wrong name, the `catch` swallowed it, and the whole batch produced
   no fine-grained timing. `list_property` settles it.
2. **`STATUS.SAMPLE_COUNT` is frozen between ILA status refreshes.** At the default
   refresh rate it reported *one constant value* for an entire capture and then jumped
   straight to FULL — so `trig→full` came out at 495/489/488 ms on three different runs,
   which is **the refresh period wearing the campaign's clothes**, not the campaign.
   Setting `CORE_REFRESH_RATE_MS 10` before arming makes the counter move (41–45 distinct
   levels) and is what made the rate fit possible. The validator now **refuses** a frozen
   trace rather than fitting a flat line through it.

### 4c. Why runs 03, 04 and 23 are inadmissible

Each holds 2048 rows but splits **1025/1023** with one row carrying `dbg_strobe = 0`.
Row 0 is the ILA's **trigger-position sample**, stored despite the capture qualifier being
false and carrying `dbg_sample = 0`. It consumes a buffer slot, so phase 1's final strobe
is pushed out. These are **2047 real strobes plus a null**, not full campaigns, and the
plan's rule (2048 rows, `dbg_phase` 1024/1024) excludes them. **The bar was not relaxed.**

> **FOLLOW-UP, 2026-08-07 (close-out item (4b)):** this same artefact was later
> found in **three of the six canonical `factor3_runs` captures** — `run01`,
> `run08`, `run11` (`ATTACKED_CAPTURE_RESULT.md` §4.2). They predate this bar, so
> nothing was rejected retroactively and **no committed number was recomputed**:
> every consumer filters `dbg_strobe == "1"`, so the null never entered a feature
> vector. The three defective captures stay exactly where they are — they are the
> evidence that the defect was real. See `ATTACKED_CAPTURE_RESULT.md` §10 for the
> footnote sweep and the repair attempt.

---

## 5. L3 — the volume, and the inversion (G4)

`models/robustness/triage_queue_volume.py` → `vlsi/reports/queue_volume.json`.
Rates are **read** from `vlsi/reports/triage_band_verify.json`; the REAL row is **parsed**
out of `models/robustness/reports/triage_band_adjudicate.json`. Nothing is retyped.

### 5a. Volume at the harness cadence — 3 884 669 windows/board/day

| cohort | label | rate/window (tumbling) | items/board/day | (sliding) |
|---|---|---:|---:|---:|
| `benign_plain` | SYNTHETIC | 0.00000 | **0** | 0 |
| `benign_mixture` | SYNTHETIC | 0.00667 | **25 911** | 18 141 |
| `benign_vripple_s1.0` | SYNTHETIC | 0.04645 | **180 443** | 167 857 |
| real silicon, 95 % upper bound | **REAL** | ≤ 0.0200 | **≤ 77 693** | ≤ 77 693 |

The REAL row is a **bound on a 0/183 observation, not a measured positive rate**, and is
carried only because a rate of exactly 0 cannot bound a cadence.

### 5b. The inversion — max cadence at which the queue stays adjudicable

Budget **20 items/board/day** (one analyst, a few minutes each):

| cohort | label | max windows/day | one window every… |
|---|---|---:|---:|
| `benign_plain` | SYNTHETIC | *unbounded* | — (rate is 0; that is a fact about the measurement, not permission to poll fast) |
| `benign_mixture` | SYNTHETIC | 2 999 | **28.8 s** |
| `benign_vripple_s1.0` | SYNTHETIC | 431 | **200.7 s** |
| real silicon, 95 % upper bound | **REAL** | 1 000 | **86.4 s** |

Budget **100 items/board/day**: 14 993 / 2 153 / 5 000 windows/day → one window every
**5.8 s** / **40.1 s** / **17.3 s** respectively.

---

## 6. THE FINDING — and the choice that is yours, not mine

**No plausible continuous cadence is adjudicable.** The harness runs ~3.9 M windows/day.
Even the software default in the repo — `MonitoringPipeline.start(interval_s=0.05)`,
20 inferences/s = 1.73 M windows/day — is **three to four orders of magnitude** above the
2 999 windows/day that a 20-items/day budget allows on the benign_mixture cohort, and
about 1 700× above the 1 000/day the REAL upper bound allows.

Per invariant I5 the band was **not** re-tuned to make this look better, and I am not
picking the policy. The options, with what each costs:

| option | what it means | what it costs |
|---|---|---|
| **Sample** | adjudicate a fixed *fraction* of quarantined windows (e.g. 1 in 1 000), chosen uniformly at random | detection latency for any single event rises by the sampling factor; a rare true positive may never be drawn. Cheapest to implement — it is a coin flip at `enqueue()` |
| **Batch** | collapse consecutive quarantines from one board into one queue item (a burst, not a window) | one adjudication covers a whole episode, which matches how a real attack looks; but a slow-drip attacker who never bursts stays one-item-per-window |
| **Slow the poll** | run the monitor at the cadence §5b permits (≈ one window per 30–200 s) | the honest reading of the inversion, and free. But it is a **detection-rate** decision, not a queue decision — it reduces what the detector sees, not just what the human sees |
| **Raise the budget** | staff more adjudication | out of scope for me to assume |

**Nothing here is actionable until `ZT_TRIAGE_BAND` is armed, and it is not armed.** The
real-silicon rate is 0, so today the queue is empty and this choice can wait for the
live-traffic step. It is recorded here so the band is never armed without it.

---

## 7. Gates

| # | Gate | Result |
|---|------|--------|
| **G1** | Derivation is sourced | **PASS** — every constant in `campaign_cadence.json` carries a `file:line`; asserted by `test_every_constant_is_sourced` |
| **G2** | Board agrees with the derivation | **SPLIT, and reported as such.** As literally specified (min `arm→full` ≤ 4× derived): **FAIL at 7.41×**, with the excess *measured* as human reaction (4 558 ms excess vs 4 781 ms measured reaction on the same run). Reaction-free (`G2_direct`, fill-rate fit): **PASS at ratio 0.991, r² 0.9989**. The derivation was **not** adjusted |
| **G3** | Captures are real | **PASS on the 5 admissible runs** (2048 rows, `dbg_phase` 1024/1024). 8 corrupted arms and 3 inadmissible captures are **reported and excluded**, never dropped |
| **G4** | Volume answered both ways | **PASS** — `queue_volume.json` carries the harness-cadence volume *and* the max-adjudicable-cadence inversion, tumbling *and* sliding, every row labelled SYNTHETIC or REAL |
| **G5** | Suite does not regress | **PASS — 659 passed / 0 failed** (644 baseline + **15 ADDED**; none deleted, skipped, xfailed or relaxed) |
| **G6** | Five md5s unchanged | **PASS** before and after, via `vlsi/sca/ep2_guard.py` — ALL FIVE UNCHANGED |
| **G7** | Nothing promoted | **PASS** — no `setx`, all eight flags unset; `ZT_TRIAGE_UI=1` remains the one authorised exception. The five 2026-08-04 untracked files untouched |

**On G2.** I am not calling it a clean pass and I am not calling the model wrong. The
literal gate compares an interval that contains the operator against a duration that does
not, so on this apparatus it cannot discriminate. The measurement that *can* — the fill
rate — agrees with the derivation to 0.9 % across two independent fits. If you want the
literal gate satisfied, it needs an arm→press latency under ~2.1 s, which is achievable
only by automating the press (BTNU is a physical button; there is no software trigger in
the committed RTL, and adding one means re-synthesis, which §3 forbids).

---

## 8. What item (4) will need

Item (4) is the **attacked-board capture**. It was deliberately kept out of scope here
even though BTNU was being pressed anyway (plan §5). What this session learned that it
will need:

1. **Budget ~3 arms per good capture, not 2.** Measured this session: **16 arms → 5
   admissible**, a 31 % yield, worse than the ~50 % the plan assumed. Two failure modes,
   both now characterised: RO-EMI readback corruption (8 arms) and the trigger-position
   null sample that yields 1025/1023 (3 arms).
2. **Set `CORE_REFRESH_RATE_MS 10` before arming**, and poll `STATUS.CORE_STATUS` /
   `STATUS.SAMPLE_COUNT` — with the full `STATUS.` prefix. Reuse
   `vlsi/syn/vivado/v84_ila_timed.tcl`; it already does both.
3. **Validate by strobe count, every time** — `vlsi/sca/validate_timed_runs.py` is
   reusable as-is and already refuses the 1025/1023 artifact.
4. **A stale FULL on the first poll after arming means the previous arm left the readback
   wedged** (seen on arms 15 and 21). Treat it as corrupted and reprogram; do not trust
   the data.
5. **The press must land after the ILA is armed, not before.** Arm 23 shows the failure:
   `arm→trig = 5 ms`, i.e. the ILA triggered on a stray strobe essentially at arming, and
   that run came out inadmissible. Prompt, then wait ~5 s, then press.
6. **The board leg needs the operator physically present for every arm** — there is no
   software trigger in the committed RTL, and adding one is out of bounds. Budget the
   human's time accordingly: ~20 arms for a 6-capture attacked corpus.
7. **Nothing about item (4) is blocked by this item.** The cadence answer here is a
   staffing input, not a precondition.
