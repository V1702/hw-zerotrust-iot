# R3 secret inventory (RTL, vlsi/r3/rtl)

ALARM policy: **CLEARED** = held at 0 for all of ALARM/REVOKED; **RETAINED-BY-DESIGN** = kept on
purpose, with the reason. Readout: every secret below is outside the read cone of every r3_top
output pin of the production bitstream, ENROL = 0 (P2, structural, `run_r3_formal.sh`; each
name is gated to exist in the netlist as a wire or memory). In the ENROL = 1 bitstream
`u_sens.puf_cnt` is readable at 0x0400 by design.

| Secret | Width | Writers | Readers | ALARM policy | Evidence |
|---|---|---|---|---|---|
| `u_kdf.k_aes` (data key) | 256 | hkdf_r3 (label ztiot/r3-aes) | AES core via the `aes_key` mux | CLEARED by `zeroize_aes` | P1a/P1d FORMAL (keys model, KDF output free); real-RTL kz harness |
| `u_kdf.prk` (HKDF PRK) | 256 | hkdf_r3 step 1 | hkdf_r3 only | CLEARED: step 13 + `zeroize_aes` (defense in depth) | kz harness: pdr PASS (fix), sim FAIL with both clears removed |
| `u_kdf.ms` (HMAC midstate) | 256 | hkdf_r3 | hkdf_r3 only | CLEARED: step 13 + `zeroize_aes` | as prk |
| `u_kdf.tmp` (T-block / inner hash) | 256 | hkdf_r3 | hkdf_r3 only | CLEARED: step 13 + `zeroize_aes` | as prk |
| `u_kdf.u_sha.hash`, `w[0..15]`, `a..h`, `h0..h7` | 256 / 512 / 256 / 256 | sha256_r3 | hkdf_r3 only | CLEARED: `sha_clear` (step 13) OR `zeroize_aes` | kz harness (`sha_fz` = all 0 and state IDLE) |
| `u_aes.kreg` (round-key window), `u_aes.st` | 256 / 128 | aes256_r3 | aes256_r3 | CLEARED by `aes_zap` (entry pulse), no op starts while `zero_aes` | P1b FORMAL |
| `u_aes.dst`, `u_aes.dk` | 128 / 128 | aes256_r3 (from the LFSR) | aes256_r3 | CLEARED by `aes_zap`; decoys, not key-derived | P1b FORMAL |
| `u_kdf.k_schr` (SCHR CMAC key) | 256 | hkdf_r3 (ztiot/schr-v2) | rec_r3 `cm_key` | RETAINED-BY-DESIGN: the ALARM record itself is signed with it | not in any read cone (P2) |
| `u_kdf.k_ctl` (control CMAC key) | 256 | hkdf_r3 (ztiot/r3-ctl) | rec_r3 `cm_key` | RETAINED-BY-DESIGN: the authenticated CLEAR / REVOKED verdict that leaves ALARM is verified with it | P2 |
| `u_rec.cm_key`, `u_rec.aes_key` | 256 / 256 | rec_r3 (copy of k_schr / k_ctl) | AES core during a CMAC | RETAINED-BY-DESIGN during a CMAC; cleared at the end of every CMAC | P2 |
| `u_rec.cm_k1`, `cm_k2` (CMAC subkeys), `cm_x` (chain) | 128 each | rec_r3 | rec_r3 | RETAINED-BY-DESIGN during a CMAC (signing in ALARM); cleared at the end of every CMAC | P2 |
| `u_puf.response` | 24 | puf_r3 | hkdf_r3 (IKM) | CLEARED after every KDF (`resp_clr`); re-read only after an authenticated CLEAR | P2 |
| `u_sens.puf_cnt` (raw RO totals) | 512 (16 x 32) | sensor_r3 | puf_r3 | CLEARED after the KDF in the production bitstream (ENROL = 0) | P2 |

## KDF window and ALARM (input to R5)

fsm_r3 has no S_KDF -> ALARM edge: ALARM is entered only from an operational state (or from an
illegal state encoding via `default:`, unreachable from reset; a fault on `state` is out of
model), and no
data op runs in S_KDF, so `both` cannot fire there. The KDF window is an **exclusion** window
for the detector, not a deferral of an alarm. Measured (RTL-SIM, real fsm + hkdf + sha from
reset): **955 cycles in S_KDF** (worst case = the only case: the KDF is a fixed 14-compression
schedule, no data-dependent path). R5's detection-vs-fault-window race must assume no detector
coverage for those 955 cycles after every PUF read (boot and every CLEAR).

## Defense-in-depth clear (2026-10-20)

`zeroize_aes` also clears the SHA core (`.clear(sha_clear || zeroize_aes)`) and prk/ms/tmp,
independent of the step-13 clear. With the step-13 clear removed (fault), the secrets are 0
from the second ALARM cycle (fix_mut PASS); with both removed they survive (fix_mut_both FAIL).
Residual: under that fault the intermediates are still non-zero in the ALARM entry cycle
itself (one cycle). On the unfaulted RTL they are 0 in every ALARM cycle (fix PASS, strict).
