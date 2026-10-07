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
