# R3 — Close the hardware loop on the Nexys A7-50T (plan, design decisions)

Kickoff (next session): read `current_state.md` "R3" block, then this file; resume at the first
stage whose box is unticked in section 9. Never amend a threshold to pass.

Board: Nexys A7-50T, xc7a50t-1csg324, JTAG serial 210292B578F2A. Host link: `vlsi/hostlink`
(tag `hl`, wire v3, 12 Mbaud, exactly-once by SEQ). Formal: `ztiot-vlsi:v9` (sby, abc pdr,
smtbmc yices). Budget: LUT <= 24,450 post-route; FF / BRAM36 / DSP reported (<= 65,200 / 75 / 120).

## 0. User decisions taken (2026-10-16) — do not re-ask

* **A-R3-1, SCHR v2, no calibration_id.** v1 text in `docs/schr.md` is frozen byte-identical; v2
  is a separate section. Calibration identity = device_id (board serial) + config_digest
  (bitstream SHA-256). Integer features only; no float anywhere in v2. Version is the FIRST MAC'd
  byte and v2 keys use HKDF info `ztiot/schr-v2`. Per-device version pinning in the enrolment
  record: hardware devices accept v2 only; v1 only for devices enrolled as emulated (R2).
  Recorded in `config/r3_amendments.json`.
* **Board:** build first; the user attaches the board; MEASURED-HW stages run when it enumerates.
  Anything not measured stays NOT-DONE.
* The brief's salt string "ZTIOT-R2-Kf-auth" does not exist; the real R2 salt is
  `ZTIOT-R2-KDF-v1` and is the one reused (noted, not silently changed).

## 1. SCHR v2 wire format (A-R3-1) — all integers big-endian

| # | field | size | notes |
|---|---|---|---|
| 1 | `version` | u8 | `2`. First byte of the frame and first MAC'd byte. A v1 frame never starts with 0x02 (v1 starts with the u16 length, max 284 -> 0x00/0x01) |
| 2 | `length` | u16 | total frame bytes incl. MAC; must equal bytes received |
| 3 | `id_len` | u8 | 1..32 |
| 4 | `device_id` | id_len | ASCII `[A-Za-z0-9._-]` |
| 5 | `monotonic_counter` | u64 | <= 2^63-1 |
| 6 | `verifier_nonce` | 16 | |
| 7 | `config_digest` | 32 | SHA-256 of the bitstream; registered for the serial |
| 8 | `window_seq` | u64 | AES-op sequence number of the newest vector |
| 9 | `n_vec` | u8 | M = 4 |
| 10 | `n_bin` | u8 | K = 5 |
| 11 | `features` | M*K*4 | int32 two's complement, oldest op first, bin order B0..B4 |
| 12 | `feature_digest` | 32 | `SHA-256("ZTIOT-FDIG-v2" || features bytes)`, recomputed by the verifier |
| 13-17 | detection_state, severity, controller_state, tamper_status (u8), failed_unlock_count (u16) | 6 | v1 enums unchanged |
| 18 | `mac` | 16 | `AES-256-CMAC(K_schr_v2, frame[0 : length-16])` — no domain prefix; the version byte and the distinct key are the separation |

Dispatch: `frame[0] == 0x02` -> v2 parser, else -> the frozen v1 parser. Then step 2 (device/key)
rejects a version the device is not pinned to (`version_not_allowed`, a QUARANTINE reason on an
authenticated channel). Steps 3-7 are the frozen order; only parse and the feature-digest
recompute are version-specific.

## 2. Features (Claim 4, multiplier-free)

Per AES-256 op, 14 round snapshots `x[r]`, r = 0..13 (sum over the 16 ROs of the per-round count
delta). Five bins, add/subtract only:

* `B0 = sum x[r]` (op energy; the detector's input, successor of the v84 per-encryption sample)
* `Bh = sum_r s_h(r) x[r]`, `s_h(r) = +1 if floor(r/h) even else -1`, for h = 1, 2, 4, 7
  (square waves of half-period 1, 2, 4 rounds, and first-half minus second-half).

Software reference: `vlsi/r3/host/r3_ref.py` — bit-exact, used by the verifier for nothing (the
verifier recomputes only the digest) and by `verify_r3` for the on-chip vs software check.

## 3. Datapath and the secure FSM

* **Sensor:** v84's 16 x 3-stage RO array, /4 ripple pre-divider, 14-bit Gray counters, 2-FF CDC
  into 25 MHz. NEW: snapshot at every AES round boundary (14 per op) from a `round_tick` the AES
  core emits, plus the settle discipline (gate falls -> 4 cycles -> last delta). Each round is held
  `ROUND_HOLD` = 8 cycles (320 ns) so a round's count is ~10^2 edges, not ~5. This changes the
  leakage timing profile vs v84 (one register update per 8 cycles); stated, not hidden.
* **AES core (new, `aes256_r3`):** iterative, ON-THE-FLY key schedule (one 128-bit round key
  register — the "in-use round key"), round_tick per round, `zeroize` input clears the master key
  register, the round-key register and the state in one cycle. Shared by: the data encryption, the
  CMAC for SCHR and control frames (time-multiplexed; LUT reason).
* **Countermeasure datapath (ALARM -> CM mode, a real datapath change):**
  1. *random dummy rounds*: before each real round, an LFSR-chosen 0..3 dummy rounds run the round
     function on a decoy state register with a decoy key register (both LFSR-loaded); the real
     state and key registers do not move during a dummy round.
  That is the whole CM datapath: random-count dummy-round hiding. Masking is NOT claimed (the
  existing aes256_masked doubles the AES area). Throughput drops ~2.5x. The mode bit (`dp_mode`)
  and the dummy-round count of the last op are readable.
* **Secure FSM (device side of the trust table):** `BOOT -> PUF_READ (quiet, AES idle) -> KDF ->
  UNCALIBRATED (fail closed: ciphertext gated) -> TRUSTED -> DEGRADED (margin quarantine: rung 1
  only; CM datapath, output allowed) -> ALARM (both rungs: output gate closed, round key + master
  key zeroized, CM datapath) -> QUARANTINED (verifier verdict) -> REVOKED (verifier verdict;
  terminal until power cycle).` ALARM zeroizes the PUF-derived root as well, so it is left only by
  an authenticated CLEAR verdict that re-reads the PUF in a quiet window and re-derives. Output stays suppressed in ALARM, QUARANTINED, REVOKED,
  UNCALIBRATED.
* **No key readback (G-06):** the key, round-key, PUF response and HKDF intermediates have no
  path to the regbank read mux; only `key_checksum` (additive fold of the in-use round key, 0 when
  zeroized) is readable. P2 proves the cone structurally.

## 4. Detector (port of the calibrated, attack-blind, fail-closed detector)

Inputs: B0 per op. Calibration (median, MAD, k1, W, n) is loaded ONLY by an authenticated CALIB
control frame, which the host builds only through `lookup_calibration(serial, bitstream_sha256)`
(the proven gate; any other file is refused). The R3 bitstream needs its OWN calibration entry,
measured benign-only on the R3 bitstream (the v84/hl_cap medians 2859/2761 are per-bitstream and
are not reused). Rung 1: `|B0 - median| > k1 * MAD` for the op. Rung 2: >= n of the last W ops
fired rung 1. detection_state CLEAR/ONE_RUNG/BOTH_RUNGS; severity from the deviation in MAD units.
BOTH_RUNGS -> ALARM; ONE_RUNG for >= Q consecutive windows -> DEGRADED (margin quarantine).

**Pre-declared before any R3 data (2026-10-16): k1 = 8 MAD units, W = 16 ops, n = 4, Q = 3.**
Only median and MAD are measured, benign-only, by `vlsi/r3/host/calibrate_r3.py` (200 ops on
the production bitstream), committed and registered in `config/boards.yaml` under (serial,
prod SHA-256) BEFORE the verify_r3 run. The 1240 benign windows of the ALARM accept-good are
fresh ops captured later in the verify run (disjoint). These four numbers are never re-tuned
to pass; a miss is recorded.

**CM mode (A-R3-3b, config/r3_amendments.json).** For an op that ran with dummy rounds, B0
variance is v(T) = sigma_real^2 + E[m|T] sigma_e^2 (T = the op's public dummy total, E[m|T] a
ROM from the exact schedule enumeration; sigma_e^2, sigma_real^2 measured by the calibration from
benign CM-off per-round data only). var_off = sigma_real^2 + 2 sigma_e^2. Stated exactly:

* **Per-operation gating stays (Claim 1).** In CM mode each operation's output is still released
  only after that operation's own per-op verdict: `d^2 * var_off > thr^2 * v(T)` (d = B0 - median,
  thr = rule v2's k1*MAD, so the same k1 and the same per-op false-alarm budget as CM off). If it
  fires, that op's ciphertext is suppressed. The per-op check is a gate, not a rung.
* **The block judgement adds sensitivity for small shifts.** Over N = 11 consecutive CM ops,
  `S^2 * var_off > thr^2 * V` (S = sum d, V = sum v(T)) is one rung-1 judgement. Rung 2 and the
  margin windows count these judgements in CM mode; ALARM (both rungs) only at a block end.
* CM off is unchanged and cycle-identical to rule v2 (formal EQ).

## 5. Keys, PUF, KDF

* **RO-PUF:** the same 16 ROs, read once at boot in a quiet window (AES idle, CM off), each RO
  counted for 2^20 cycles. Response = the ordering within 4 groups of 4 ROs (6 comparison bits per group, 4 x
  log2(24) = 18.3 bits max; <= the 44-bit ordering bound — a BINDING FACTOR only).
* **Helper data (public, readable over HL):** the grouping (which 4 ROs form each group), chosen at
  enrolment to maximise the minimum in-group frequency gap. The selection objective is invariant
  under any permutation inside a group, so given the helper data every in-group ordering is equally
  likely: the helper data reveals nothing about the response (test: the grouping is computed from
  |gaps| only; exchanging the labels inside a group never changes it). There is NO error-correcting
  code; this is a reliability-selecting helper-data scheme + HKDF extractor, named as such, not a
  code-offset fuzzy extractor. If reliability < 100 % the fix is majority over repeat reads.
* **Enrolment build vs production build.** The enrolment bitstream (separate SHA, never deployed)
  exposes raw RO counts to compute helper data and the reference response; the production bitstream
  has no such path (P2). The verifier derives the device's keys from the enrolled response.
* **KDF:** `IKM = response_bytes(3) || second_secret(32)`; `HKDF-SHA256(salt="ZTIOT-R2-KDF-v1",
  IKM, info = label || "/" || device_id)`. Labels: `ztiot/schr-v2` (SCHR CMAC), `ztiot/r3-ctl`
  (verdict/control frames and acks), `ztiot/r3-aes` (the data key). `second_secret` = a documented
  test constant `R3_SECOND_SECRET_TEST` — SEAM for the R10 BBRAM key; bitstream binding NOT-DONE.
* **On chip:** one SHA-256 core (+ HMAC sequencer) does HKDF at boot and feature_digest per record.

## 6. Control channel and device acknowledgement

Verifier -> device frames over HL (a 64-byte mailbox + doorbell): `{type, seq u32, arg(32 B),
cmac}` under `K_ctl`; types VERDICT(TRUSTED/DEGRADED/QUARANTINED/REVOKED), CLEAR, CALIB,
COUNTER_FLOOR, NONCE. The device verifies the CMAC, executes iff `seq == last_seq + 1`, and acks
`{seq, status, cmac}`; a resent seq re-acks without re-executing (exactly-once). Counter: on-chip
u64, monotonic within a power cycle, raised by an authenticated COUNTER_FLOOR after boot
(reconciled with the verifier's durable CAS). Durability across power loss: NOT-DONE (R10).

## 7. Formal (re-proved on R3 RTL at HEAD)

P1 zeroize on ALARM, P3/P4/P5 (carried semantics re-stated on the new FSM), unbounded abc pdr +
k-induction cross-check. P2 structural: no path from key/round-key/PUF/KDF nets to any HL read
data bit. P6: `state == ALARM -> !ct_out_valid`. Mutations: zeroize-removed, output-in-ALARM -> each
a counterexample. Vacuity: covers reach ALARM.

## 8. NOT-DONE by scope (printed in every result)

Attack efficacy / per-class recall (R4); inter-device PUF uniqueness ("NOT-DONE (single board)");
bitstream binding / anti-reflash (R10); monotonic counter durability across power loss (R10);
temperature / core-voltage PUF variation unless the rig varies them; masking countermeasure.

## 9. Stages

- [ ] S1 verifier v2 (A-R3-1) + version pinning + negatives/mutations + v1 regression, suite green
- [ ] S2 RTL: aes256_r3, sensor_r3, feat_r3, detector_r3, sha256/hkdf, cmac, puf_r3, fsm_r3,
      schr_r3, ctl_r3, r3_top (+ enrolment top); cocotb against `r3_ref.py`
- [ ] S3 formal P1-P6 + mutations at HEAD
- [ ] S4 Vivado post-route (both tops), utilisation, timing met
- [ ] S5 HW: enrol, calibrate (benign), datapath 200 ops, key-readback, ALARM + benign 1240, latency
      3x200, SCHR 1000/1000, PUF boots, ack 1000
- [ ] S6 verify_r3.py stamped batch, stale-file mutation, results/r3/<sha>_<utc>.json, state update
