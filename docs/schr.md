# Side-Channel Health Record (SCHR) and PUF binding — R2 specification (frozen)

**Status: FROZEN before the first `verify_r2.py` run.** Numbers live in
`config/r2_schema.yaml`; this document is the prose. A later change is an
*amendment*: recorded in `config/r2_amendments.json` with what, why and the run
that prompted it. `verify_r2.py` hashes the YAML and the doc against the freeze
commit and records the run as FAIL if either moved without a recorded amendment.

## 1. Honesty labels (carried in every check of the result JSON)

| Part | Tier |
|---|---|
| Device = an **emulator process** with its own key token | SW-SYNTHETIC origin |
| PUF = **simulated** SRAM PUF + code-offset fuzzy extractor (`hw_sim/sram_puf.py`) | SW-SYNTHETIC |
| SCHR payload = **replayed MEASURED-HW captures** (Nexys A7 ILA, real silicon) | MEASURED-HW input |
| Verifier logic: parsing, MAC, nonce, digest, counter, trust effects, HSM, PostgreSQL | SW-MEASURED |

**NOT-DONE in R2** (listed in the result JSON, not implied by a PASS):

- on-chip SCHR generation and signing — R3
- on-die `detection_state` / `controller_state` producers — R3
- tamper and failed-unlock sources — R10 (the fields exist and are verified; no real producer)
- device acknowledgement of a state change — R3
- SCHR key bound to the device's encrypted configuration — R10

## 2. Wire format (version 1)

All integers **big-endian**. A frame is exactly:

| # | Field | Size | Notes |
|---|---|---|---|
| 1 | `length` | u16 | total frame bytes **including this field and the MAC**; must equal the bytes received |
| 2 | `version` | u8 | `1`; anything else is rejected |
| 3 | `id_len` | u8 | 1..32 |
| 4 | `device_id` | `id_len` | ASCII `[A-Za-z0-9._-]` |
| 5 | `monotonic_counter` | u64 | ≤ 2^63−1 (the durable column is a signed BIGINT) |
| 6 | `verifier_nonce` | 16 B | issued by the verifier to this device, single use |
| 7 | `config_digest` | 32 B | SHA-256 of the device's configuration; must be registered for the serial |
| 8 | `window_seq` | u64 | sequence number of the newest window in `sensor_stats` |
| 9 | `n_vec` | u8 | = M = **4** |
| 10 | `n_stat` | u8 | = K = **8** |
| 11 | `sensor_stats` | M·K·4 | float32, finite, oldest window first |
| 12 | `feature_digest` | 32 B | `SHA-256("ZTIOT-FDIG-v1" ‖ sensor_stats bytes)`; **the verifier recomputes it** |
| 13 | `detection_state` | u8 | 0 CLEAR, 1 ONE_RUNG, 2 BOTH_RUNGS |
| 14 | `severity` | u8 | 0 LOW … 3 CRITICAL |
| 15 | `controller_state` | u8 | 0 NONE, 1 NORMAL, 2 MITIGATING, 3 LOCKED |
| 16 | `tamper_status` | u8 | 0 OK, 1 TAMPER |
| 17 | `failed_unlock_count` | u16 | |
| 18 | `mac` | 16 B | `AES-256-CMAC(K_schr, "ZTIOT-SCHR-v1" ‖ frame[0 : length−16])` |

Maximum frame: **512 bytes** (a maximal record is 284). A frame over the maximum,
under the minimum, truncated, with trailing bytes, an unknown version, a
non-ASCII or out-of-charset id, an unknown enum value, a non-finite statistic, or
a counter above 2^63−1 is rejected at step 1, before any key is touched.

`calibration_id` is **removed**: the verifier selects the calibration by
`(device serial, config_digest)`, and the digest must be registered for that
serial. `sensor_stats` are the per-window statistics of the raw capture window
that the pipeline's RAW front-end and extractor consume, summarised:
`mean, std, min, max, median, mean|x−mean|, mean(x²), mean|Δx|`.

## 3. Authenticator and keys

* **AES-256-CMAC** with a per-device key. The device's PUF reconstructs one 32-byte
  root secret (never stored on the device); `HKDF-SHA256(salt="ZTIOT-R2-KDF-v1",
  info = label ‖ "/" ‖ device_id)` derives three **independent** keys:
  `ztiot/puf-auth`, `ztiot/schr`, `ztiot/session`.
* The verifier's copy of each key is **in the HSM token** (imported CMAC-only and
  non-extractable on the native backend). The database stores only the key
  *label* and the public commitment.
* ECDSA-P256 is the documented alternative (verifier would then hold only a public
  key). **Not built.**
* Domain separation: SCHR `ZTIOT-SCHR-v1`, PUF proof `ZTIOT-PUF-AUTH-v1`,
  enrolment proof `ZTIOT-ENROL-v1`, feature digest `ZTIOT-FDIG-v1`.

## 4. PUF binding

* **Challenge** = 128 bits from the HSM RNG (`C_GenerateRandom` on the native
  backend), single use, TTL on the verifier's monotonic clock, issued per
  (device, purpose ∈ {auth, schr, enrol}). `challenge = SHA-256(nonce)` and every
  stub are **deleted**, with no fallback.
* **Response** = `CMAC(K_puf_auth, "ZTIOT-PUF-AUTH-v1" ‖ len(id) id ‖ SHA-256(cert DER) ‖ nonce)`.
  Unknown device, wrong tag, empty tag, a nonce issued to another device or for
  another purpose, a reused or expired nonce → rejected.
* **Certificate extension** (private OID `1.3.6.1.3.9100.2.1`,
  non-critical) = DER OCTET STRING of `SHA-256(puf_fingerprint ‖ device_id)`. The raw
  fingerprint is never in the certificate and is not stored. **Issuance is refused
  without an enrolment proof** (a CMAC over the SHA-256 of the exact public key being
  certified and a fresh `enrol` nonce); **renewal keeps the extension**. A presented
  certificate whose commitment is missing or differs from the enrolment is invalid.
* Old attack to be shown dead: replay the pre-R2 nonce-only forgery
  (`response = SHA-256(nonce)`), accepted at `d49529b`, rejected now; both runs recorded.

## 5. Timing (seconds; the verifier's monotonic clock)

| | |
|---|---|
| `T_fresh` (SCHR interval) | **5** |
| `T_stale` | **15** |
| nonce TTL | **10** |
| enrolment grace | **30** |
| staleness sweep tick | 0.1 |

First deadline of a device = max(enrolment, gateway start) + grace; thereafter
the last accepted SCHR. A device-supplied timestamp is never read.

## 6. Trust mapping (also in `docs/trust_states.md`, R2 additions)

| Condition | Effect |
|---|---|
| no valid SCHR for > `T_fresh` | → **DEGRADED** (shorter credential lifetime, sensitive actions denied) |
| no valid SCHR for > `T_stale` | → **QUARANTINED** (JWT revoked, nft set element, readback) |
| invalid record (bad MAC, rollback, replay, unknown digest, recompute mismatch) **on an authenticated channel** | → **QUARANTINED immediately** |
| valid record with `tamper_status ≠ 0` | → QUARANTINED (Section K "tamper event"; no real producer until R10) |
| `trust_level = hardware` | requires **a valid fresh SCHR AND a valid PUF proof**; `trust_level` is separate from trust *state* |

`QUARANTINED` → `TRUSTED` stays an **operator action plus a fresh valid SCHR**
(`fresh_record_valid` is computed from the verifier, not asserted by the caller).
R1 chains are unchanged.

### Channel authentication (a decision the reviewer should confirm)

A frame names its device in cleartext, so an *unauthenticated* sender can name any
device. Applying "invalid record → QUARANTINED immediately" to such a frame would let
anyone who can reach the endpoint quarantine any device with one forged frame — and a
replayed capture of a *valid* frame is an invalid record (replay) too. R2 therefore
applies the immediate-QUARANTINED rule only when the submission arrives on a channel
**authenticated as that device** (a valid bearer JWT whose `sub` equals the frame's
`device_id`). On an unauthenticated channel an invalid record is **rejected, audited,
and changes no state**. Valid records are accepted on either channel (the MAC proves
possession of the key), which is also how a DEGRADED device with an expired token
recovers. This reading of the mapping is the author's, not the text's.

### Nonce pools (amendment A-R2-2, after the freeze)

`POST /api/v1/schr/challenge` and `/api/v1/auth/challenge` are public, so *anyone* can ask
for a nonce for *any* device. With one shared pool per (device, purpose) that was a lever:
flooding challenges for X evicts X's pending nonce (at most 4 live), X's next record fails
`nonce_unknown`, and on an authenticated retry that is an invalid record, i.e. QUARANTINED.
A nonce is therefore issued into the pool of the **channel that asked**:

| asked over | pool | who can reach it |
|---|---|---|
| a valid bearer whose `sub` is that device | `schr` | that device only |
| anything else | `schr@<source address>` | that source only |

A nonce satisfies only the pool it was issued in (the submission's channel selects the pool,
never the frame). Issuance is rate-limited per pool, 20 per 10 s, answered `429`. The
`X-Client-Cert-CN` request header is **not** a channel identity: the gateway does not enforce
client certificates (`ssl.CERT_OPTIONAL`), so any client can set it. Residual: a caller that
shares a source address with the victim, and has no bearer, can still fill that source's
pool; it cannot touch the pool of the victim's authenticated channel.

#### Superseded in part by A-R2-5 (the live flood campaign)

`/api/v1/schr/challenge` **refuses** (`403`) every caller whose bearer is not valid *for that
device*: another device's token, no token, a garbage token, a forged `X-Client-Cert-CN`. No
`schr@<source>` pool is ever filled from that route; the table above remains the rule for
`/api/v1/auth/challenge`, which is the step that *obtains* the bearer and so cannot require it.
Three further changes, each found by the live campaign (`deployment/r2/nonce_flood_e2e.py`):

* the issuance rate limit runs **before** the HSM RNG call (a refused request costs the HSM nothing);
* the gateway's global limiter (1000/min) is keyed on `sub:<device>` for a valid bearer and
  otherwise on `<source>|<claimed id>` plus a per-source aggregate (10x); it was keyed on the
  `X-Device-ID` / `X-Client-Cert-CN` header alone, so a flood of forged `X-Device-ID: <victim>`
  from other hosts spent the victim's budget and quarantined it (measured: DEGRADED at ~22 s,
  QUARANTINED at ~32 s of a 45 s flood);
* the limiter table is pruned (it grew without bound under a rotating claimed id).

Residuals, measured or by construction: a caller behind the **victim's own source address** who
forges the victim's id can still spend the *unauthenticated* budget of that (source, id) pair
(the victim's authenticated budget is unreachable); a device whose bearer no longer validates
cannot ask for an SCHR nonce and must log in again first (login needs no SCHR).

## 7. Verification order (strict; no state change before step 3 passes)

1. parse with bounds → 2. look up device and key → 3. verify MAC (constant time) →
4. nonce issued to **this** device, unused, unexpired → 5. `config_digest` registered
for the serial → 6. recompute `feature_digest` → 7. counter strictly greater than the
last accepted (**durable, atomic compare-and-set in PostgreSQL**) → accept.

The nonce is marked used **only on accept**. Reason codes go to the **audit log
only**; a device-facing failure is one generic error. A rejected record leaves the
counter, the nonce set and the trust state unchanged.

Fail closed: HSM unreachable → reject, no hardware trust. Database unreachable →
reject.

## 8. Targets

* SCHR verify **p99 < 20 ms** (verifier call, in the container with PostgreSQL and the
  SoftHSM token).
* A device whose SCHR stops is **QUARANTINED within `T_stale` + 1 s**.
* p50/p95/p99/max over ≥ 3 independent runs of ≥ 200 each; the gate must pass in
  **every** run. `verify_r1.py` and its latency are re-run under the same rule (the
  auth path changed).
* Negatives: 7 spec cases + the addendum list, each rejected and each shown
  **failing once with its verification step disabled** (mutation control, then
  reverted); 1000 randomised single-field / bit-flip mutations of valid records:
  0 accepted (95 % upper bound reported); 1000 valid records from replayed captures:
  all accepted, verdicts identical to the R1 path on the same captures.

---

## Version 2 (A-R3-1)

**Amendment A-R3-1** (`config/r3_amendments.json`). Everything above this heading is the
frozen version-1 text and is unchanged byte for byte. Version 2 is the frame the R3
**silicon** produces; numbers live in `config/schr_v2.yaml`. It has no `calibration_id`:
the calibration is identified by `device_id` (board serial) + `config_digest`, as in v1.

### V2.1 Why

The v1 `sensor_stats` (float32 mean, std, median, ...) were defined for the emulated
device. On chip they need floating point and a sorter. v2 carries the on-chip
extractor's **integer** square-wave spectral bins instead. There is no float anywhere in v2.

### V2.2 Wire format (all integers big-endian)

| # | Field | Size | Notes |
|---|---|---|---|
| 1 | `version` | u8 | `2`. The **first byte** of the frame and the **first MAC'd byte** |
| 2 | `length` | u16 | total frame bytes including the MAC; must equal the bytes received |
| 3 | `id_len` | u8 | 1..32 |
| 4 | `device_id` | `id_len` | ASCII `[A-Za-z0-9._-]` |
| 5 | `monotonic_counter` | u64 | <= 2^63-1 |
| 6 | `verifier_nonce` | 16 B | as v1 |
| 7 | `config_digest` | 32 B | as v1: must be registered for the serial |
| 8 | `window_seq` | u64 | AES-op sequence number of the newest vector |
| 9 | `n_vec` | u8 | M = **4** |
| 10 | `n_bin` | u8 | K = **5** |
| 11 | `features` | M*K*4 | **int32** two's complement, oldest op first, bins B0..B4 |
| 12 | `feature_digest` | 32 B | `SHA-256("ZTIOT-FDIG-v2" || features bytes)`; the verifier recomputes it bit-exactly |
| 13-17 | `detection_state`, `severity`, `controller_state`, `tamper_status` (u8 each), `failed_unlock_count` (u16) | 6 B | v1 enums, unchanged |
| 18 | `mac` | 16 B | `AES-256-CMAC(K_schr_v2, frame[0 : length-16])`, with **no** domain prefix |

Frame size = 204 + `id_len` bytes. Bounds as in v1: at most 512 bytes, at least 64, exact size,
no trailing bytes.

**Bins.** For one AES-256 op, `x[r]` (r = 0..13) is the summed per-round count delta of the
16 ring oscillators in round r. `B0 = sum x[r]`, and `B1..B4 = sum s_h(r) x[r]` for half-periods
h = 1, 2, 4, 7, where `s_h(r) = +1` if `floor(r/h)` is even and -1 otherwise. Add and subtract only.

### V2.3 Domain separation between v1 and v2

* **Dispatch.** A frame whose first byte is `0x02` is parsed as v2; anything else goes to the
  frozen v1 parser. A v1 frame starts with its u16 length, at most 284 (`0x00`/`0x01`), so it
  can never be mistaken for v2.
* **The version byte is MAC'd** (it is byte 0 of the MAC input), and v2 keys are derived with
  their own HKDF label `ztiot/schr-v2`. So a v1 tag can never verify a v2 frame, and the reverse.
* **Per-device version pinning.** The enrolment record stores the SCHR versions the device may
  send. R3 hardware devices (`PufRegistry.enrol_hardware`) are pinned to `[2]`; devices enrolled
  as emulated (R2) keep `[1]` (the column default). A frame whose version the device is not pinned
  to is rejected at **step 2** with `version_not_allowed`. On a channel authenticated as that
  device this is an invalid record and leads to **QUARANTINED** (the existing rule of section 6).

### V2.4 Keys

`IKM = puf_response (3 B) || second_secret (32 B)`, then `HKDF-SHA256(salt = "ZTIOT-R2-KDF-v1",
IKM, info = label || "/" || device_id)`. Labels: `ztiot/schr-v2` (SCHR CMAC), `ztiot/r3-ctl`
(verifier-to-device control frames and the device's acks), `ztiot/r3-aes` (the device's data key,
never exported). Fingerprint: label `ztiot/puf-fingerprint` over the same IKM. `second_secret` is
a documented **test constant** until R10 holds it in BBRAM, so bitstream binding is **NOT-DONE**.

### V2.5 Verification order: unchanged

Parse -> device/key (+ version pin) -> authenticator -> nonce -> `config_digest` -> recomputed
`feature_digest` -> atomic counter CAS. Only the parser and the `feature_digest` recompute are
version-specific. Nonce pools, channel authentication, trust mapping, timing and targets are v1's.

## Version 3 (A-R3-2)

Amendment A-R3-2 (`config/r3_amendments.json`), decided by the user on 2026-10-22 after the
R3 review found that the v2 record carries the last four per-op feature vectors IN CLEAR on
the host link. The v1 and v2 text above is frozen and unchanged. Numbers: `config/schr_v3.yaml`.
Code: `core/zerotrust/schr_v3.py` (codec), `core/zerotrust/schr.py` (the one verifier path),
`vlsi/r3/rtl/rec_r3.sv` (the producer).

### V3.1 What changes from v2

Every per-op value is ENCRYPTED: the M x K feature bins, their `feature_digest` (a digest of
low-entropy integers can be inverted by enumeration), `detection_state` and `severity`.
Encrypt-then-MAC: AES-256-CTR under `K_schr_v3_enc`, then AES-256-CMAC over the WHOLE frame
(version byte, header, ciphertext, trailer) under `K_schr_v3_mac`. The fields the verifier needs
before it can decrypt stay in clear and are covered by the MAC.

### V3.2 Layout (big-endian; offsets for an `n`-byte device_id)

| Offset | Size | Field | |
|---|---|---|---|
| 0 | 1 | `version` = 3 | clear |
| 1 | 2 | `length` = total frame bytes (204 + n) | clear |
| 3 | 1 | `id_len` = n | clear |
| 4 | n | `device_id` (ASCII `[A-Za-z0-9._-]`) | clear |
| 4+n | 8 | `counter` | clear |
| 12+n | 16 | `nonce` (the verifier's challenge) | clear |
| 28+n | 32 | `config_digest` | clear |
| 60+n | 8 | `window_seq` | clear |
| 68+n | 1 | M = 4 | clear |
| 69+n | 1 | K = 5 | clear |
| 70+n | 114 | `C = P XOR KS[0:114]` | ENCRYPTED |
| 184+n | 1 | `controller_state` | clear |
| 185+n | 1 | `tamper_status` | clear |
| 186+n | 2 | `failed_unlock_count` | clear |
| 188+n | 16 | `tag = AES-256-CMAC(K_schr_v3_mac, frame[0 : 188+n])` | |

Plaintext `P` (114 bytes) = features (M x K int32, oldest vector first, exactly v2's) ||
`feature_digest = SHA-256("ZTIOT-FDIG-v2" || features)` (32) || `detection_state` u8 ||
`severity` u8.

Keystream: `KS = AES-256(K_schr_v3_enc, J_0) || ... || AES-256(K_schr_v3_enc, J_7)`,
counter blocks `J_i = nonce[0:11] || u32be(counter mod 2^32) || u8(i)`, i = 0..7 (the last 14
keystream bytes are unused). One 128-bit block cannot hold the whole 16-byte nonce, the 8-byte
counter and the block index: 11 nonce bytes (88 bits) and the counter's low 32 bits are carried.

### V3.3 Keys

Same HKDF as v2 (salt `ZTIOT-R2-KDF-v1`, `IKM = puf_response || second_secret`,
`info = label || "/" || device_id`), two NEW labels: `ztiot/schr-v3-enc` -> `K_schr_v3_enc`,
`ztiot/schr-v3-mac` -> `K_schr_v3_mac`. Never one key for both: the verifier's token holds the
encryption key as an encrypt-only object (keystream, no CMAC) and the MAC key as a sign-only
object (CMAC, no keystream), so a swap fails closed in the token as well as at the MAC check.
On chip both stay RETAINED in ALARM (only the data key `K_r3_aes` is zeroized), like `K_r3_ctl`.

### V3.4 Counter-block uniqueness (CTR must never repeat an IV)

* Within a boot the device refuses, BEFORE generating any keystream, a NONCE frame whose
  11-byte prefix equals the previous record's, and any record while the counter has not been
  floored by an authenticated `COUNTER_FLOOR` since reset; the counter strictly increases per
  record and a record that would wrap its low 32 bits is refused. The IV carries only the low
  32 counter bits, so a `COUNTER_FLOOR` is also REFUSED while a record is pending, when it
  would leave the low word at FFFFFFFF, or (once floored) when it changes the high word.
* Across records and reboots the nonce makes the block unique: the verifier issues each nonce
  once (HSM RNG, 128 bits) and refuses a reused nonce at step 4, before decrypting.
* STATED LIMIT: the device keeps no durable state (no NVM until R10), so after a power cycle a
  host that recorded an earlier boot's authenticated NONCE and COUNTER_FLOOR control frames can
  replay them (their exactly-once sequence check restarts at reset) and make the device reuse a
  counter block. Closing it needs a durable or random per-boot value in the IV (R10 BBRAM or an
  on-chip TRNG); recorded as an open weakness, not claimed closed. The same replay reopens the
  diagnostic gate: a recorded authenticated `CTL_DIAG` open frame is accepted again after a
  reset (reviewer finding, 2026-10-22). The diag gate is therefore "authenticated within a
  boot", not across boots; same closure (R10 / TRNG).

### V3.5 Verification order

Parse (bounds only; nothing decrypted) -> device/key (+ version pin) -> CMAC over the whole frame
including the ciphertext -> nonce -> `config_digest` -> DECRYPT -> enum check of the decrypted
`detection_state` / `severity` -> recompute `feature_digest` from the decrypted integers ->
atomic counter CAS. No decryption before the MAC verifies.

### V3.6 Version pinning

Hardware devices enrolled with the v3 key set (`schr_v3_mac`, `schr_v3_enc`, `r3_ctl`) are pinned
to `[3]`. v1 (emulated, `[1]`) and v2 (`[2]`, the A-R3-1 key set) pinning is unchanged. A frame of
any other version from a v3-pinned device is `version_not_allowed` at step 2.
