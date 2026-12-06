# R3 secret inventory (RTL, vlsi/r3/rtl)

ALARM policy: **CLEARED** = held at 0 for all of ALARM/REVOKED; **RETAINED-BY-DESIGN** = kept on
purpose, with the reason. Readout: every secret below is outside the read cone of every r3_top
output pin of the production bitstream, ENROL = 0 (P2, structural, `run_r3_formal.sh`; each
name is gated to exist in the netlist as a wire or memory). In the ENROL = 1 bitstream
`u_sens.puf_cnt` is readable at 0x0400 by design. Declassified P2 cut points: the CMAC tags, the ack status, the AES
`ct_reg`, `rk_loaded`, `key_is_zero` and (A-R3-2) the SCHR v3 ciphertext `u_rec.enc_ct`, an
encryptor output; the keystream `u_rec.ks` behind it is a secret.

| Secret | Width | Writers | Readers | ALARM policy | Evidence |
|---|---|---|---|---|---|
| `u_kdf.k_aes` (data key) | 256 | hkdf_r3 (label ztiot/r3-aes) | AES core via the `aes_key` mux | CLEARED by `zeroize_aes` | P1a/P1d FORMAL (keys model, KDF output free); real-RTL kz harness |
| `u_kdf.prk` (HKDF PRK) | 256 | hkdf_r3 step 1 | hkdf_r3 only | CLEARED: last KDF step (17) + `zeroize_aes` (defense in depth) | kz harness: pdr PASS (fix), sim FAIL with both clears removed |
| `u_kdf.ms` (HMAC midstate) | 256 | hkdf_r3 | hkdf_r3 only | CLEARED: last KDF step (17) + `zeroize_aes` | as prk |
| `u_kdf.tmp` (T-block / inner hash) | 256 | hkdf_r3 | hkdf_r3 only | CLEARED: last KDF step (17) + `zeroize_aes` | as prk |
| `u_kdf.u_sha.hash`, `w[0..15]`, `a..h`, `h0..h7` | 256 / 512 / 256 / 256 | sha256_r3 | hkdf_r3 only | CLEARED: `sha_clear` (last KDF step, 17) OR `zeroize_aes` | kz harness (`sha_fz` = all 0 and state IDLE) |
| `u_aes.kreg` (round-key window), `u_aes.st` | 256 / 128 | aes256_r3 | aes256_r3 | CLEARED by `aes_zap` (entry pulse), no op starts while `zero_aes` | P1b FORMAL |
| `u_aes.dst`, `u_aes.dk` | 128 / 128 | aes256_r3 (from the LFSR) | aes256_r3 | CLEARED by `aes_zap`; decoys, not key-derived | P1b FORMAL |
| `u_kdf.k_schr` (SCHR v3 MAC key) | 256 | hkdf_r3 (ztiot/schr-v3-mac; A-R3-2, was ztiot/schr-v2) | rec_r3 `cm_key` | RETAINED-BY-DESIGN: the ALARM record itself is MAC'd with it | not in any read cone (P2) |
| `u_kdf.k_senc` (SCHR v3 CTR key) | 256 | hkdf_r3 (ztiot/schr-v3-enc; A-R3-2) | rec_r3 `aes_key` during the keystream | RETAINED-BY-DESIGN: the ALARM record's per-op block is encrypted with it; never the MAC key | P2 |
| `u_rec.ks` (CTR keystream of one record) | 1024 | rec_r3 (AES of the counter blocks) | rec_r3 (`enc_ct = P ^ ks`) | cleared at the record latch (every record) | P2 |
| `u_kdf.k_ctl` (control CMAC key) | 256 | hkdf_r3 (ztiot/r3-ctl) | rec_r3 `cm_key` | RETAINED-BY-DESIGN: the authenticated CLEAR / REVOKED verdict that leaves ALARM is verified with it | P2 |
| `u_rec.cm_key`, `u_rec.aes_key` | 256 / 256 | rec_r3 (copy of k_schr / k_ctl / k_senc) | AES core during a CMAC / the keystream | RETAINED-BY-DESIGN during a CMAC or keystream; cleared at the end of every CMAC and at the record latch | P2 |
| `u_rec.cm_k1`, `cm_k2` (CMAC subkeys), `cm_x` (chain) | 128 each | rec_r3 | rec_r3 | RETAINED-BY-DESIGN during a CMAC (signing in ALARM); cleared at the end of every CMAC | P2 |
| `u_puf.response` | 24 | puf_r3 | hkdf_r3 (IKM) | CLEARED after every KDF (`resp_clr`); re-read only after an authenticated CLEAR | P2 |
| `u_sens.puf_cnt` (raw RO totals) | 512 (16 x 32) | sensor_r3 | puf_r3 | CLEARED after the KDF in the production bitstream (ENROL = 0) | P2 |
| `u_aes.dummies` (A-R3-3: the live per-op dummy-round counter; `dummies` in r3_core) | 6 | aes256_r3 | r3_core `dummies_last` latch only | not a key: it steps at each dummy round, so a mid-op read marks the dummy rounds in time | P2 secret; one declassified sink, its end-of-op latch `dummies_last` (the public per-op total at 0x0020); `dummies_live` mutant (0x0020 reads `dummies`) -> P2 FAIL |
| `real_rnd`, `rr_q`, `cnt_gate` (A-R3-3: the real/dummy round indicator and its 2-clk gate pipeline) | 1 each | aes256_r3 (`active && !in_dummy`), r3_core | ro_bank_r3 count gate only | not a key: it marks which AES rounds are dummies (would undo the CM hiding) | P2 secret; one declassified sink, each ring's count-gate synchroniser `u_ro.g_ring[i].cq` (stated, see below); `real_rnd_exposed` mutant -> P2 FAIL |

A-R3-3 count gate. The ring counters advance only in REAL-round windows, so B0 sums the same 14
real-round HOLD windows with CM on or off and one calibration holds in DEGRADED / QUARANTINED.
The PUF runs one discarded warm-up sub-window first, so each ring's gate synchroniser `cq` is
flushed to 1 before the counted sub-windows, whatever ran last (a measured op leaves it at 0). The
indicator therefore reaches the counts structurally (P2 sees it before the cut: non-vacuous). The
cut at `cq` is a STATED declassification: the gate selects which clks are counted, and by design
the counts carry no dummy-round position. Evidence: RTL-SIM (64 CM ops: B0 == the CM-off median
exactly; the gate-forced-on mutant fails) and the pre-registered board check
`config/r3_cm_check.json` (median within 3 counts, MAD <= 2x). The per-op dummy COUNT (0x0020)
stays public by plan design, but is now latched at the end of each data op (`dummies_last`):
the live counter stepped during an op and would have marked the dummy rounds in time.

## Plaintext per-op values (A-R3-2, P2F)

Not keys, but not public either: the feature bins (`u_rec.l4`, `last4`, `vec`), their digest
(`u_rec.fdig`), the detection outputs (`det_state`, `severity`, `last_dev`), the sensor capture
(`cap_x`, `cap_vec`) and the freeze ring (`fz_rdata`). P2F (`run_r3_formal.sh`) proves none is in
the cone of any r3_top output pin except through: the SCHR v3 encryptor (`u_rec.enc_ct`), the
authenticated DIAG word (`diag_rdata`, gated by `diag_open`, which only an authenticated DIAG
frame sets and ALARM entry / REVOKED clear: P7), the DIAG-masked status bits (`det_pub`,
`sev_pub`), and `u_rec.cfg_digest` (written only by the CFG job from public data; stated).
P7 also asserts the close: gated reads are shut in the ALARM entry cycle and every REVOKED cycle
(`diag_ok` masks them, since the `diag_open` register only clears one cycle later), and the
register is 0 from the next cycle on.
Mutation controls: `encryptor_bypass` -> P2F FAIL; `diag_gate_drop` -> P7 FAIL; `status_ungate` (STATUS det_state unmasked) -> P7 FAIL;
`diag_close_drop` (the ALARM-entry / REVOKED clear removed) -> P7 FAIL (b7, bmc3 depth 60);
`diag_mask_drop` (`diag_ok = diag_open`: the entry-cycle / REVOKED mask removed, the clear kept, so
only the in-cycle read asserts can fail) -> P7 FAIL (b7). `diag_gate_drop` is caught by the
closed-gate asserts, not by the entry-cycle ones; cover6 reaches an entry cycle with DIAG still open.

A-R3-4 (b) provenance: the detector's per-judgement statistic (`ev_d` = the op's Q.8 deviation,
`ev_s` = the block sum S, `ev_v` = V / v(T) / var_off) and the event ring read word (`ev_rdata`,
ring 0x0600..0x07FC, count 0x00F8) are P2F secrets: per-op functions of B0. They reach the bus only
through `diag_rdata` (P7 lists the ring and its count as per-op addresses; the ring RAM is cut in
the core model like the freeze ring). The flags, mode and T in an entry are the same class (the
whole entry is DIAG-only) and are P2F secrets too (`ev_r1 ev_blk ev_mq ev_cm ev_t ev_cnt`;
`ev_push` is not listed: it may be optimised away and fail the EXIST gate). Mutation control: `ev_exposed` (`ev_d` in the clear STATUS word) -> P2F FAIL.
The CM-on centre `c_on` (A-R3-5) is calibration, not a secret: it travels in the authenticated
CALIB frame and is covered by the public config digest, like the median.

**Verdict declassification (user ruling 2026-10-28), BOUNDED.** The detector's four 1-bit verdicts
`u_det.judged`, `u_det.both`, `u_det.op_hit` and `u_det.margin_q` are P2F cut points. Each is a
thresholded function of per-op leakage (B0), observable without DIAG through the FSM state and the
public counters (alarm_cnt 0xE0, margin_cnt 0xE4, ct_suppressed 0x2C, alarm_ts). Cutting exactly
these four closes every remaining path of every P2F secret. Until 2026-10-28 P2F was vacuous for 16
aliased secrets (vlsi/BUGS_FIXED.md); the gate now requires every listed secret in the cone before
the cut. Controls: `vec_exposed` and `cut_drop_direct` -> P2F FAIL.

**Open item: verdict oracle (spec only, R4, not built).** An adaptive attacker who keeps hits below
rung 2 (no ALARM) can query the verdicts indefinitely: each op leaks up to one thresholded bit
through ct_suppressed / margin_cnt. Candidate fix: a cumulative verdict budget: more than K hits
since the last key derivation -> ALARM -> zeroize, with K derived from a stated leakage bound per
hit bit. R4's adaptive-evader test measures it.
Specified (C-14, #35; still not built): `docs/r4_verdict_oracle_spec.md`, requirements VO-1..VO-10
for a cumulative budget that resets only on an `rst_n` reset (power-on, CPU_RESET,
reconfiguration) and authenticated CLEAR (not on the next key
derivation alone: re-derivation gives the same keys). SW-SYNTHETIC simulation
(`results/c14/783aa4a_20261206T220214Z_verdict_oracle.json`): the R3 RTL as built lets the evader
collect 5444-10855 hit bits in 60k ops with no ALARM; K = 63 stops it at 63. K is
not chosen: it needs epsilon (bits per hit, R4) and the benign tail rate (section 6 of the spec).

Stated, not proved: (1) that only an AUTHENTICATED frame opens DIAG. In `r3_core_fv` the AES
core is cut, so P7 proves "only `x_diag && x_diag_open`" and the CMAC compare is covered by the
bad-MAC DIAG simulation only. (2) `cfg_digest` is a P2F cut point (written by the CFG job from
public data); no mutant tests a feature path into it. (3) A k_ctl holder can re-open DIAG inside
ALARM (CTL_DIAG is not refused there), by design.

## KDF window and ALARM (input to R5)

fsm_r3 has no S_KDF -> ALARM edge: ALARM is entered only from an operational state (or from an
illegal state encoding via `default:`, unreachable from reset; a fault on `state` is out of
model), and no
data op runs in S_KDF, so `both` cannot fire there. The KDF window is an **exclusion** window
for the detector, not a deferral of an alarm. Measured (RTL-SIM, real fsm + hkdf + sha from
reset): **1227 cycles in S_KDF** with the A-R3-2 18-compression schedule (four labels; was 955
with 14 compressions before A-R3-2). Worst case = the only case: no data-dependent path.
Source: zeroize harness `s_kdf_dwell_steps` = [955 pre, 1227 fix], 2026-10-22. R5's
detection-vs-fault-window race must assume no detector coverage for those 1227 cycles after
every PUF read (boot and every CLEAR).

## Defense-in-depth clear (2026-10-20)

`zeroize_aes` also clears the SHA core (`.clear(sha_clear || zeroize_aes)`) and prk/ms/tmp,
independent of the step-13 clear. With the step-13 clear removed (fault), the secrets are 0
from the second ALARM cycle (fix_mut PASS); with both removed they survive (fix_mut_both FAIL).
Residual: under that fault the intermediates are still non-zero in the ALARM entry cycle
itself (one cycle). On the unfaulted RTL they are 0 in every ALARM cycle (fix PASS, strict).
