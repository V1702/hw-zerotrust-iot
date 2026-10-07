# R2 follow-ups (reviewer findings on e267846)

Four findings, four commits (`f119edf`, `132b3c9`, `14c2d75`, `5ccb92b`), nothing pushed.
Evidence: suite 1376 passed / 0 failed alone (`reports/test_suite_e2982c9.txt`); `verify_r1`
3/3 PASS on d731f91 (REVOKED p99 48.2 / 53.5 / 56.8 ms, was 58-88); SIGKILL campaign
`results/r2/followups/crash_6ef8619_*.json`. Amendments A-R2-2..4 in `config/r2_amendments.json`.

## 1. Crash consistency of the reordered REVOKED path

The reviewer's premise held: with the fsync after the CRL publish, the ledger rename was not
durable when the CRL went out, and nothing reconciled a kill between steps. Fixed, not argued:

* **Commit point = the ledger rename**, now the first durable step (trust REVOKED in memory
  precedes it, so a failing commit still leaves the device REVOKED, fail closed). A kill before
  it leaves nothing durable; a kill after it is rolled forward.
* **`ResponseEngine.recover_revocations`**, run by `gateway.startup.bootstrap`: a CRL of our CA
  that the ledger lacks is written back; a ledger revocation missing from the published CRL or
  the broker copy is re-published and re-staged; the broker is reloaded; session/PUF keys are
  destroyed **by token label** (the key-metadata store is per process); trust state REVOKED;
  openssl `crlnumber` advanced above the published CRL. Foreign CRL + revocations to enforce
  -> refuses to start.
* The background fsync now covers ledger, CRL, broker copy and crlnumber.

**Campaign** (real SoftHSM, real mosquitto with the default config, real SIGKILL, restart
through the production `bootstrap`): 35 runs = 24 random delays (seed 20261007, 0-140 ms over a
~85 ms path) + 11 named step boundaries. 27 killed, 8 finished first. **34 post-commit runs: 34
pass (a)(b)(c); 1 pre-commit kill: no partial state, certificate still accepted; 0 acknowledged
revocations lost; 0 revocations lost.** (a) the broker refuses the revoked certificate, accepts
the bystander, serial in CRL and broker copy, copy byte-identical; (b) openssl `ca -gencrl`
from the ledger lists it with a number above the published one, the gateway's next `publish()`
keeps it and the broker still refuses; (c) REVOKED, enrolment and session key gone, no
challenge, no login. Time to durable after the verdict: p50 106 ms, max 110 ms.

**The campaign found a real defect the unit tests could not:** the ledger lock was an `O_EXCL`
file; a SIGKILL inside it left the file and every later start failed ("not stealing it"). It
is now an OS advisory lock (`flock`/`msvcrt`), released by the kernel; a test kills a holder.

**Limit (kept honest):** a *process* kill cannot lose a revocation; **power loss before the
background fsync lands (~20 ms after the verdict) can**. `test_documented_limit__...` pins it,
`test_power_loss_...` shows any one surviving record is enough to rebuild the others. Making
that window zero means an fsync inside the verdict -> refusal budget (measured earlier: p99
130-213 ms). Reviewer's call. Also: the gateway still forgets device runtime state (trust
records, cert map) on restart except what the ledger, HSM and database hold.

## 2. Nonce issuance as a DoS lever

Who can request a nonce for device X: **anyone**, unauthenticated (`/schr/challenge`,
`/auth/challenge`). Flooding evicted X's nonce (max 4), its next record failed `nonce_unknown`
(on an authenticated channel: QUARANTINED) or X went stale. **"mTLS identity = device_id" is not
available:** the gateway runs `CERT_OPTIONAL` and reads `X-Client-Cert-CN` from a header any
client can set (pinned by `tests/security/test_trust_anchor.py`); a test shows the forged header
does not select X's pool. So the identity is the bearer JWT. Nonces are issued into the pool of
the asking channel (bearer for X -> X's pool; else the caller's source address), a nonce
satisfies only its own pool, issuance is rate-limited 20 / 10 s per pool (429). Also fixed:
login attempts were counted per device alone (three garbage attempts from anyone = 5 min
lockout); now per (device, source). `tests/unit/test_r2_nonce_dos.py` (10): a 60 s flood cannot
evict, stale or quarantine X; the control shows the same flood into a shared pool does; the
route-level mutation (scope ignored) is caught by 2 tests. Residual: an attacker behind the
victim's source address without a bearer can fill that source's pool (login only) but not the
authenticated pool. A device with no valid token and a shared NAT can be delayed, not impersonated.

## 3. Rewritten-tests audit

`docs/r2_test_audit.md`: 14 changed test files, no deletions. 1 assertion restored
(`test_one_reissue_covers_crl_and_stage`), 3 added (`cert_invalid` as the audit reason in two
places; the CA is the imported intermediate), 0 left weaker. One widening for review: the pinned
public-prefix tuple gained `/api/v1/schr`.

## 4. Authenticator and the missed-T_fresh test

* **PUF proof / enrolment proof / SCHR: AES-256-CMAC** (16-byte tag, computed inside the token,
  compared constant-time by the caller), not HMAC and not a signature. Keys: HKDF-SHA256 of the
  PUF-reconstructed root, info = `label + "/" + device_id`, labels `ztiot/puf-auth`,
  `ztiot/schr`, `ztiot/session` (fingerprint: `ztiot/puf-fingerprint`). Domain-separated
  messages: `ZTIOT-PUF-AUTH-v1 | id | cert thumbprint | nonce`, `ZTIOT-ENROL-v1 | id | SPKI
  sha256 | nonce`, `ZTIOT-SCHR-v1 | frame body`, `ZTIOT-FDIG-v1` for the feature digest. The
  JWT is RS256 (gateway key); certificates and CRLs are RSA-4096 through the HSM.
* **One missed T_fresh -> DEGRADED, not QUARANTINED:**
  `tests/unit/test_r2_schr.py::test_one_missed_t_fresh_interval_degrades_and_never_quarantines`
  (0.1 s sweeps, record 1 s late: exactly one `degrade`, no quarantine action; a later record
  keeps it unquarantined), plus the existing `test_missing_t_fresh_degrades_and_missing_t_stale_quarantines`.
* CRL signing through SoftHSM RSA-4096 is recorded in `current_state.md`.

---

# Round 2 (reviewer brief on a4e690e) -> code SHA 17bc218

Raw evidence of the a4e690e run: `results/r2_followups/a4e690e_raw/` (22 files incl.
`SHA256SUMS`, byte-exact). Final evidence: `results/r2_followups/17bc218_<utc>.json` plus
the raw directory beside it. Section F has the verdict.

## A. Power-loss durability (FU1)

### A1. What the code did at a4e690e

* **The ack was sent BEFORE any fsync.** `_enter_revoked`
  (`core/ai_defense/response_engine.py:406` @a4e690e): ledger rename **without** fsync
  (`:425` `revoke_certificate(..., sync=False)` -> `revocation_ledger.py:222-224`, the
  `os.fsync` only `if sync`), CRL publish (`:432`), broker SIGHUP (`:434`), key wipe, then
  `flush_ledger_async(... also=(crl_publisher.flush,))` (`:441-443`) **started** a
  background thread and the method returned. Its return is the ack (`_handle_consensus`
  returns; `deployment/r2/crash_e2e.py:242` stamps it). Ledger, CRL and broker copy were
  fsynced by that thread after the ack.
* **The CRL was NOT fsynced before it was staged.** `crl_publisher.py:73-74` @a4e690e:
  `tmp.write_bytes(pem); os.replace(tmp, crl_path)`, no fsync; `:100` stages it at once;
  `crl_stage.py:74,80` stage = `write_bytes` + `os.replace`, no fsync either. Both were
  fsynced only later by `CRLPublisher.flush` (`:107-114`) from the background thread.
* Also found by the count run (below): `advance_crlnumber` fsynced its temp file but
  never the directory (`revocation_ledger.py:315-316` @a4e690e), so its rename did not
  survive even a crash-free power loss.

### A2. Reconciliation + monotone CRL (17bc218)

* **Start-up reconciliation** (existed since A-R2-4, now its own method so a mutation can
  switch off exactly it): `ResponseEngine._import_from_crls`
  (`core/ai_defense/response_engine.py:449`, called at `:508` by `recover_revocations`,
  which `gateway.startup.bootstrap` runs before serving). Every serial listed by a
  published CRL **or** the broker's copy that is signed by OUR CA and missing from the
  ledger is re-entered as REVOKED (durably), before anything is re-signed from the ledger.
* **Monotone:** `crl_stage.monotone` (`core/zerotrust/crl_stage.py:109`), a SET check
  (a count check passes "drop one, add one"). The only exception is expiry: a serial may
  leave once the ledger shows its certificate expired (RFC 5280 UTCTime pivot, not
  Python's `%y`). `CRLPublisher.publish` checks the new list against the published CRL
  **and** the broker copy before replacing anything (`crl_publisher.py:80`);
  `reissue_crl.sh` calls the same function. Tests: `test_monotone__*`,
  `test_publish_checks_the_broker_copy_too`.

### A3. Emulated power loss -- TIER: SW-MEASURED (emulated power loss, not a real power cut)

**Write layer** (`deployment/r2/powerloss/plshim.c`, LD_PRELOAD via `/etc/ld.so.preload`, so
EVERY process in the gateway container: python, openssl, softhsm2-util, sh). Intercepts
write, pwrite/pwrite64, writev/pwritev, rename/renameat/renameat2, unlink/unlinkat,
truncate/ftruncate, open/openat with O_CREAT|O_TRUNC, mkdir, fsync, fdatasync,
sync_file_range, sync/syncfs, copy_file_range, sendfile; O_SYNC/O_DSYNC writes are durable
per write. Model = strict POSIX: a file's bytes are durable at its last completed
fsync/fdatasync, a directory's entries at the last fsync **of the directory**; everything
else is discarded at the crash (`plctl.py restore` rebuilds `/pki`, `/broker-certs`,
`/state` from that record only). Durable data is keyed by (dev, inode, **birth time**), so a
reused inode never inherits stale bytes.

* **mmap / database:** the gateway's PUF registry is **SQLite** (`/state/r2.db`,
  rollback journal). The shim logs every writable `MAP_SHARED` mapping of a monitored file;
  **none occurred** (`mmap_write = 0` in every run): SQLite here writes through
  pwrite64/fdatasync and fsyncs its directory, all intercepted. SoftHSM's token files are
  monitored too; SoftHSM writes through libstdc++/stdio and **never fsyncs**, so its key
  deletions are always lost at a crash (recovery destroys the keys again). Not covered:
  glibc-internal writes that bypass the PLT (crash points only -- unintercepted writes are
  lost, the pessimistic side) and raw `syscall(2)`. On your rule, the SQLite presence
  means the **VM-reset fallback is still owed** as an independent check; it was not run.
* **The broker** only reads the CRL; it is power-cycled (`docker compose restart`) between
  the crash and the verify. It is not under the shim.
* **Validation first** (`validate_shim.py`, 11 cases, PASS at a4e690e and at 17bc218): an
  unsynced write is lost; fsync, fdatasync, O_SYNC writes and rename + directory fsync
  survive; rename / rename-over / unlink / ftruncate without the directory or file fsync are
  lost; the armed op SIGKILLs the writer. The first validation run caught a shim bug (the
  durable copy read through the caller's write-only fd and came back empty) -- fixed before
  any campaign.

**Campaign** (`run_powerloss_e2e.py`): a count run lists every monitored op between the start
of the REVOKED path and "durable"; crash points = EVERY ledger / CRL / broker-copy / token op
plus a seeded sample (seed **20261007**) of the SQLite journal ops; one fresh lab per point
(PKI, broker, drive with the crash armed, restore, broker power-cycled, verify in a new
container through the production `bootstrap`). Verify: (a) TLS refused with the revoked
certificate (bystander accepted), (b) `openssl ca -gencrl` from the ledger and the gateway's
next `publish()` both list it, (c) REVOKED, enrolment and session key gone, no login,
(d) ledger has it, (e) an acked revocation is in force. An un-acked one must be fully in
force or fully absent.

**At a4e690e, reconciliation ON: 40 crash points, 11 FAIL, 1 ACKED REVOCATION LOST**
(`deployment/r1/out/powerloss/a4e690e/`, copied into the final raw directory):

* crash at op 97 = the fsync of `/pki/crl-db` (after the ack): after restart the ledger,
  the CRL and the broker copy all lack the serial and **the broker accepts the revoked
  certificate (CONNACK accepted)**. Reconciliation cannot help: no durable record exists.
* ops 46-96 (10 points, un-acked): the SQLite PUF destroy was durable, the ledger rename was
  not -> the device is not revoked but its enrolment is gone (a half-state).

**Per the brief: reverted to fsync-before-publish** (commit 4ff4200, amendment A-R2-7):
`revoke_certificate(sync=True)` = durable when it returns (temp fsync, rename, **directory**
fsync: `revocation_ledger.write_durable`, `:138`), then the CRL durably (`crl_publisher.py:84`)
and only then staged durably (`crl_stage.py:89,102`); the ack follows. On disk the order is
ledger -> CRL -> broker copy, all before the ack. Only the openssl `crlnumber` advance stays in
the background (now with its directory fsync; recovery re-derives it).

Results at 17bc218 and the REVOKED latency re-measure: section F.

### A4. 34 vs 20 vs 30 (the a4e690e SIGKILL window campaign, `crash_final.log`)

`window_draws = 30`: 30 distinct random delays in [0, 70] ms after "CRL published"
(seed 20261007). `window_kills_landed = 20`: in 20 of them the kill fired before the
background fsync finished; in the other **10** the path completed first
(`completed_before_kill = 10`). The harness draws until `N_RANDOM` kills have landed
(at most 3 x N draws), and it stopped at landed = 20, so that run had
`ZT_CRASH_RANDOM_RUNS=20` (the compose default is 24; **the value is not recorded in the
JSON** -- inferred from the stop condition. The harness does not record it at 17bc218
either; the final run leaves it unset, i.e. the default 24).
`runs = 34` = 30 window draws + **4** controls (kill before stage, after publish, after
`flush_ledger_async`, after durable). `killed = 24` = 20 landed + 4 controls.
`acked = 18` = 7 landed-after-ack + 10 completed + 1 after-durable control.
`post_commit = 34`: every run had passed the ledger commit. Nothing is counted twice.

## B. Nonce / login DoS (FU2)

### B1. The forged-header fix and what replaced it

bcfdadd (`gateway/api/main.py`, diff in the commit): the global limiter keyed a valid bearer
on `sub:<device>`, otherwise on `<source>|<claimed X-Device-ID>` plus a per-source
aggregate. The claimed id was still part of a key. **17bc218** (`366e132`):

* `gateway/api/main.py:117` `_rate_keys`: valid bearer -> `sub:<device>` (`:133`); on the
  re-login routes (`RELOGIN_PATHS`, `:114`) a genuine bearer expired within the grace ->
  `sub:<device>` (`:135`); **everything else -> one pool per source address,
  `unauth:<src>` (`:137`), which never touches a device bucket.** Middleware `:185-186`.
* `core/zerotrust/auth_engine.py:209` `relogin_claims`: signature, audience, issuer, jti
  blacklist and DENY_ALL trust checked; `exp` ignored up to `RELOGIN_GRACE_S = 24 h`
  (`:45`). Never a bearer: `validate_token` still refuses it everywhere else.
* `gateway/api/routes/auth.py:63` `_login_scope`: a genuine bearer of the named device ->
  that device's own login nonce pool and attempt counter (`""`); anyone else -> the pool of
  its source address (`:76`). Used by `/auth/challenge` (`:93`) and `/auth/device` (`:109`).
  Nonce key `(device, scoped purpose)` (`nonce_store.py:74`), attempt key
  `(device, scope)` (`auth_engine.py:362`).

### B2. X's token expires during a login + nonce flood

`tests/unit/test_r2_relogin_flood.py` (real FastAPI app, real gateway singletons; ASGI
client address set per caller). X holds a GENUINE bearer whose exp has passed (its
`/schr/challenge` answers 403). The attacker floods `/auth/challenge` for X, garbage
`/auth/device` for X, `/schr/challenge` for X and plain traffic; X re-logs in with the flood
continuing between its two login steps, then reports an SCHR; a staleness sweep runs.
Pass = X's challenge 200, login 200, record accepted, X TRUSTED after the sweep.

| attacker | a4e690e | 17bc218 |
|---|---|---|
| unauthenticated, other source | pass | pass |
| valid bearer of ANOTHER device, other source | pass | pass |
| unauthenticated, **X's own source** | **FAIL** (X locked out) | pass |

Mutations (each must make X fail; all do): `shared_login_pool` (unauthenticated login
traffic in the DEVICE's buckets: nonce pool, attempt counter, limiter) x {anon, other
device}; `no_relogin_channel` (the expired bearer opens nothing) x same-source.

### B3. "Same-source attacker"

A client whose requests reach the gateway with **the same source address as X** (the address
the gateway sees: a shared NAT or proxy, the same host, a co-located process), which does
**not** hold X's token or X's PUF. It shares every bucket keyed by source address -- so
before 17bc218 it could spend X's login nonce pool and X's login attempt counter, and X,
locked out after its token expired, went stale. The case that matters is the one above: X's
token has expired and X must log in again while that attacker floods. With A-R2-6 X logs in
through buckets reachable only with X's own (expired but genuine) bearer.

**Residual, stated:** a device with **no** token at all (first login, or more than 24 h
expired) has only its source address; a same-source flood can delay that login (not
impersonate: the PUF proof still decides).

### B4. Flood campaign numbers (live lab, a4e690e)

From `results/r2_followups/a4e690e_raw/flood_final_*.json` (45 s flood after a 12 s
baseline; 2 attacker containers x 4 processes; half fixed forged header, half rotating).
Final-SHA numbers: section F.

| mutation | verdict | attacker req (req/s) | valid: auth 200/429 | valid: schr 403/429 | anon: auth 200/429 | anon: schr 403/429 | X |
|---|---|---|---|---|---|---|---|
| none | PASS | 53 896 (1198) | 20 / 12 560 | 700 / 28 648 | 100 / 3 493 | 1 976 / 6 399 | 26 cycles, 0 rejected, TRUSTED throughout |
| auth (channel check off) | FAIL | 50 173 (1115) | 20 / 10 526 | **8 issued** / 24 596 | 100 / 4 411 | **83 issued** / 10 429 | 14 non-200, 20 rejected, DEGRADED 19.6 s, QUARANTINED 29.6 s |
| rate (issuance limit off) | FAIL | 53 162 (1182) | **302** / 12 114 | 698 / 28 266 | **844** / 2 692 | 1 964 / 6 282 | unharmed; fails `attacker_login_nonces_bounded` (1146 > 120) |
| hdr (old header key) | FAIL | 55 995 (1245) | 100 / 7 951 | 2 005 / 16 775 | 100 / 8 650 | 2 004 / 18 410 | 20 non-200, DEGRADED 22.2 s, QUARANTINED 32.2 s |

No attacker obtained an SCHR nonce for X in `none`; X's challenge p50 under flood 67 ms
(baseline 3 ms).

### B5. Amendment A-R2-6 -- channel identity in the software embodiment

**A0 (A-R2-2 as written):** an unauthenticated caller is served from a pool private to its
source address; "mTLS identity = device_id" is the intended channel identity.
**A1:** in the software embodiment, **channel identity = the device-bound bearer token**,
because mTLS identity is unavailable at the gateway: it runs `ssl.CERT_OPTIONAL` and learns
the client CN only from the `X-Client-Cert-CN` request header, which any client can set
(`tests/security/test_trust_anchor.py`). Rate-limit keys come only from that authenticated
identity. Unauthenticated traffic gets ONE pool per source address that never touches a device
bucket; the claimed id is no longer part of any key.
**Deviation from A-R2-2's per-source pool, with reason:** the device's OWN login is no longer
served from its source pool when it presents its own expired-but-genuine bearer
(`relogin_claims`): a same-source attacker could otherwise lock it out of logging in again
(B2, failing at a4e690e).
**Weakness:** a bearer is **not sender-constrained**: whoever copies the token is the device
for every limiter key and, within 24 h of exp, for the re-login pools (still not for login
itself: the PUF proof decides).
**Plan:** certificate-bound access tokens (RFC 8705 `cnf` / `x5t#S256` thumbprint, checked
against the TLS client certificate) or the gateway's own mTLS identity (`CERT_REQUIRED` at the
TLS terminator, CN taken from the handshake, never a header) **by R7**.
Recorded in `config/r2_amendments.json`.

## C. FU3 audit

`docs/r2_test_audit.md`, section "FU3". Before e267846 / after 17bc218: 1339 -> 1395 tests
collected, **0 removed, 56 added, 0 deleted / skipped / xfail'd / flaky-marked**; 1
weakened-looking assertion made explicit, 1 strengthened, 2 assertions changed by requirement
(B1), each named there. `test_the_verify_result_never_carries_a_reason_to_the_device`: the
**code** changed (bcfdadd: `/schr/challenge` refuses a caller without the device's bearer),
the **test** was adapted (a4e690e: it sends that bearer), every assertion kept; 17bc218 adds
the authenticated-channel case.

## D. FU4

### Authenticator and keys

* **Authenticator: AES-256-CMAC** (16-byte tag), for the PUF proof, the enrolment proof and
  the SCHR. Not HMAC, not a signature. Computed inside the token
  (`core/hsm/hsm_interface.py:650`, `CKM_AES_CMAC` at `:662` on PKCS#11; the emulated backend
  uses `cryptography`'s CMAC at `:666`), compared constant-time by the caller
  (`puf_registry.py:174`, `schr.py:338`).
* **Key source:** a 32-byte root reconstructed from **an EMULATED SRAM PUF**
  (`hw_sim/sram_puf.py:69` `SimSramPuf`: simulated start-up bits + fuzzy extractor,
  `enrol` `:99`, `recover` `:107`), **not a silicon PUF**. In plain words: it is AES-256-CMAC
  with a key derived from a *simulated* PUF; the R3 silicon run is where the PUF becomes
  real. Device side: `emulated_device.py:76-78` (enrol), `:87-88` (every boot).
* **KDF:** HKDF-SHA256 (`core/zerotrust/key_hierarchy.py:58`), salt `ZTIOT-R2-KDF-v1`
  (`:34`), info = `label + "/" + device_id` (`:62`). Labels: `ztiot/puf-auth` (`:36`),
  `ztiot/schr` (`:37`), `ztiot/session` (`:38`), `ztiot/puf-fingerprint` (`:39`). The
  verifier's copies are imported into the token CMAC-only, non-extractable
  (`puf_registry.py:88`).
* **Missed T_fresh test:**
  `tests/unit/test_r2_schr.py::test_one_missed_t_fresh_interval_degrades_and_never_quarantines`
  (one late interval -> exactly one `degrade`, never `quarantine`) and
  `::test_missing_t_fresh_degrades_and_missing_t_stale_quarantines` (past `T_stale` ->
  QUARANTINED). Mutation control: `::test_tiering_mutation_control__the_scenario_FAILS_when_the_tiering_is_broken`
  with `deployment/r2/mutants.py` points `sweep_fresh_quarantines` (one miss quarantines) and
  `sweep_stale_only_degrades` (silence never quarantines): the scenario fails under each.

### CRL signing

* **Same key?** Yes -- one key, two copies. The token object (label `ztiot-intermediate-ca`)
  is an **import** of `intermediate.key` (`ca_signer.load_ca`, `core/zerotrust/ca_signer.py:158-167`);
  the lab proof reads `CKA_MODULUS` off the token's private object with PyKCS11 and finds it
  equal to `intermediate.key`'s and `intermediate.crt`'s; the object is `CKA_SENSITIVE=true`,
  `CKA_EXTRACTABLE=false`.
* **`reissue_crl.sh` now signs through the token** (`core/zerotrust/reissue_crl.py`; ada710d):
  CRL built from the ledger, signed by `C_Sign` inside SoftHSM; `intermediate.key` is read
  only for the one-time import. openssl still verifies against `ca-chain.crt`; the count
  check is now the monotone SET check; install is durable.
* **Proof** (`deployment/r2/crl_hsm_proof.py`, SoftHSM 2.6.1, default broker config):
  `intermediate.key` **deleted**, d2 revoked in the ledger, reissue -> `verify OK` against the
  chain, signature valid under the intermediate, lists d2, crlNumber above the old one, broker
  copy byte-identical, **the broker refuses d2 and accepts d1**; mutation: an EMPTY token with
  no key file cannot sign and the broker copy is unchanged. 17/17 at e919f3f; final run in F.
* **NOT done on this host:** the on-disk key `certs/intermediate.key` was **not** deleted.
  This Windows host has no SoftHSM; the gateway here runs `ZT_HSM_BACKEND=sim` (in-memory)
  and re-imports `certs/intermediate.key` on every start (`ca_signer.py:158-167`): deleting it
  would stop the gateway from starting (`CAConfigError`). Needs a decision (install SoftHSM2
  for Windows and keep the token, or run the CA in the container), see current_state.md.
* **Expiry, verified:** `certs/crl.pem` and `config/mosquitto/certs/crl.pem`: lastUpdate
  2026-10-05 19:20:33 GMT, **nextUpdate 2026-11-04 19:20:33 GMT**, 0 revoked, byte-identical
  (sha256 `40cf96ef...b1a05f`). Recorded in `current_state.md`.

## E. Hygiene

`core/result_store.write_result` writes `results/<phase>/<sha>_<utc>.json` and **no other
file** (it refreshed a tracked `verify_<phase>_result.json` at the root on every run).
`verify_r1_result.json`, `verify_r2_result.json` and `verify_hl_result.json` are untracked
and ignored (25fdc34). Tests: `test_write_result_writes_only_the_run_file`,
`test_no_verify_script_writes_a_root_result_copy`. 26 other legacy `verify_*_result.json`
files are written directly by their own (older) scripts and are still tracked: not changed.

## F. Final run at 17bc218

Batch `final_batch.sh` on a clean tree at 17bc218 (raw: `results/r2_followups/17bc218_raw/`, SHA256SUMS; summary `results/r2_followups/17bc218_20261007T152218Z.json`).

**Failures first.**
- CRL-through-SoftHSM proof FAILED at 17bc218 (14/17): `reissue_crl.sh` exited 2 with `set: pipefail\r: invalid option name`. The committed blob is LF, but `core.autocrlf` had checked the working copy out as CRLF. Fix 13087f1 adds only `deployment/scripts/.gitattributes` (`*.sh text eol=lf`). Rerun at 13087f1: **17/17 PASS** (`results/r2_followups/13087f1_raw/`; its JSON says `git_sha: unknown` because the batch normally passes the SHA in).
- Still owed: the VM-reset power-loss fallback has NOT been run (SQLite sits on the path, which the shim does not cover); the host `certs/intermediate.key` has NOT been deleted (the lab proof deletes it; on the host the sim HSM imports it at start).

| step | result |
|---|---|
| full suite (alone) | 1397 passed, 0 failed |
| shim validation / op count | PASS / PASS |
| power loss, reconciliation ON (SW-MEASURED) | 40 crash points, 0 fail, **0 acked revocations lost** |
| power loss, reconciliation DISABLED (mutation) | 35 fail, 3 acked lost: the control fails, as required |
| SIGKILL window / recovery-disabled mutation | PASS / fails, as required |
| nonce flood none / auth / rate / hdr | PASS / fail / fail / fail (all three mutations fail, as required) |
| verify_r1 x3 | PASS, PASS, PASS |

REVOKED `total_to_broker_refuses_ms`, fsync-before-publish (A-R2-7), n = 200 per run:

| run | p50 | p95 | p99 | max |
|---|---|---|---|---|
| 151008Z | 60.3 | 68.2 | 71.1 | 124.4 |
| 151507Z | 60.8 | 68.4 | 70.2 | 71.8 |
| 152008Z | 60.2 | 73.8 | 83.2 | 89.5 |

Compared with a4e690e (fsync after the ack: p50 34-37 ms), the durable ordering costs about +25 ms at p50. p99 stays under 100 ms in all three runs; run 1 has one sample above 100 ms (max 124.4).

B4 flood at 17bc218 (mutation none): 43,346 attacker requests in 45 s (963.7 req/s). X saw 0 non-200 challenges, 0 rejected records and 0 enforcement calls, and stayed TRUSTED throughout. Its challenge p50/p99 under the flood was 55.6/71.9 ms (4.3 ms at baseline). Login nonces: valid 20 + anon 100, within the budget of 120.

Tag `r2-followups`: **NOT applied**. The VM-reset fallback the brief requires (because SQLite is on the path) has not been run.
