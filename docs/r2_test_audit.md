# R2 rewritten-tests audit (follow-up 3)

Scope: every test file that existed before R2 and was changed by it
(`git diff d49529b..HEAD -- tests`, 14 files; no test file was deleted). Method: the
`-U0` diff of each file, every removed or changed assertion read against what replaced it.
Rule applied: a security assertion removed without an equal-or-stronger replacement is
restored. Result: **1 assertion restored, 3 strengthened, 0 left weaker.**

Tiers: **=** same assertion, new inputs · **+** stronger · **R** removed because the code
it tested was removed on purpose (replacement named) · **!** reviewer attention.

## tests/unit/test_zerotrust.py

| Removed / changed | Replaced by | |
|---|---|---|
| `test_create_root_ca` (ca_name, PEM, public key PEM, serial > 0) | `test_identity_manager_does_not_create_a_ca` (refuses to exist without signer/ledger/registry; no `create_root_ca`) and, **added in this audit**, `test_the_ca_is_the_imported_intermediate` (PEM, serial > 0, CA flag, fingerprint == the intermediate on disk) | R, + |
| `test_identity_manager_from_existing_ca` (constructor from key + cert PEM returns that cert) | `test_the_ca_is_the_imported_intermediate`; `test_r2_ca_ledger.py::test_the_key_is_imported_once_and_found_again`, `::test_ca_signs_through_the_hsm_and_holds_no_key_in_process`, and 5 refusal tests (no cert / chain / key, root as CA, foreign root, mismatched key, mismatched token key) | R, + |
| `test_legacy_issue_and_verify` (`issue_device_cert` returned the device's PRIVATE KEY; `verify_device_cert` DER round-trip + garbage → None) | `test_verify_device_cert_der` keeps the DER round-trip and the garbage case; **added:** `not hasattr(IdentityManager, "issue_device_cert")` and, over HTTP, `"private_key_pem" not in body` (test_gateway_api) | R, + |
| `test_authenticate_challenge_response`: wrong response fails, **SHA-256(nonce) succeeds** | `test_authenticate_puf_challenge_response`: wrong / empty / **SHA-256(nonce) must FAIL**, the real CMAC proof succeeds ONCE, its replay fails | + (inverted) |
| `test_authenticate_rejects_invalid_cert` (token is None) | same, plus **added:** the audit event is `cert_invalid` (the refusal is the certificate check, not an incidental one) | = → + |
| `test_authenticate_device_hardware` | all asserts kept; added `schr_counter >= 1`, `len(config_digest) == 64`; new sibling `test_authenticate_without_a_fresh_schr_is_software_only` | + |
| `test_rate_limiting` | arguments only (the stub bytes) | = |
| `test_refresh_and_revoke_token` | all asserts kept; added: refresh is refused until an SCHR newer than the token exists | + |
| `test_legacy_revoke` (`auth.revoke(device)`, session gone) | `test_revoke_device_drops_the_session` (`revoke_device`, the R1 method that blacklists EVERY jti; same session-gone assert) | R, = |
| `test_create_device_csr` | added: the CSR's fingerprint field is the commitment form SHA-256(fingerprint ‖ device_id), never the bare fingerprint | + |
| `test_ocsp_and_crl` | kept; added: CRL signature valid under the intermediate, issuer == intermediate | + |
| `test_verify_rejects_foreign_cert`, `test_revocation_flow`, `test_certificate_chain`, `test_renew_certificate`, `test_certificate_pinning`, `test_audit_trail`, `test_continuous_verification_failure`, `test_expired_session_dropped` | provisioning changed (real enrolment + proof), assertions untouched | = |

## tests/security/test_penetration.py

| Removed / changed | Replaced by | |
|---|---|---|
| `_device_token(client, id, puf="01")` and every user (`test_privilege_escalation_to_admin_denied`, `test_admin_all_methods_denied`): the token came from `puf_response = "01" * 32` | the real HTTP login (SCHR reported, nonce, CMAC proof). The asserts that follow are untouched | = |
| `test_replay_expired_token_denied`, `test_token_forgery_denied`, `test_broker_restart_token_survives`, `test_revoked_token_replay_rejected`: token from `authenticate_device(cert, sha256(challenge), b"\x01"*32)` | token from `logged_in_hardware` (valid SCHR + valid proof). Asserts untouched | = |
| `test_brute_force_lockout`: wrong responses, then the "correct" response is still `None` (locked) | wrong CMAC tags, then a **genuinely valid** proof is still `None` (locked): the lockout is now shown to beat a correct credential | + |
| `test_certificate_spoofing_denied`: rogue-CA cert, `authenticate_device(...)` is `None` (a challenge had been issued, the response was wrong: several checks could each refuse) | same, plus **added in this audit:** the audit event is `cert_invalid`, so it is the certificate check that refuses | = → + |
| `test_puf_challenge_spoofing_denied`: wrong response → `None` | wrong response → `None` **and** SHA-256(nonce) → `None` | + |

## tests/integration/test_gateway_api.py

| Removed / changed | Replaced by | |
|---|---|---|
| `bearer` fixture and `test_device_auth_and_verify`: login with `puf_response = "02" * 32` | real login; added `schr_counter`/`config_digest` in the verified claims; refresh refused until a newer SCHR | + |
| `test_device_lifecycle`: **any** device token could enrol and received `cert_pem` (and a key); asserted `status == "enrolled"` | enrolment is ADMIN-only: a device token gets **403** (new assertion); `status == "certificate_issued"`; `cert_pem` present, `private_key_pem` absent, 64-hex commitment | R, + |
| new | `test_device_auth_without_a_puf_proof_is_refused` (empty / short / wrong), `test_challenge_does_not_reveal_who_is_enrolled` | + |

## tests/integration (other)

| File | Change | |
|---|---|---|
| `test_e2e.py` scenario 1 | `key_pem.startswith(b"-----BEGIN")` (the gateway returned the key) → the device's own `private_key_pem()` (the gateway no longer holds it); login via `logged_in_hardware`; refresh needs a newer SCHR | R, = |
| `test_e2e.py` scenario 5 | the `AuthEngine(policy_engine=...)` wrapper is gone; the login is real; the policy assertions (deny at low and hardware trust, allow a sensor publish, two denials in the audit) are untouched | = |
| `benchmark.py` | `assert token is not None` → also `token.trust_level == "hardware"` | + |
| `test_alert_chain_e2e`, `test_dashboard_system_health`, `test_triage_endpoints`, `test_metrics_endpoint`, `test_triage_ui` (seeded-DB test) | token minted by `device_token()` (real flow, which asserts the 200) instead of `puf_response = "01" * 32` | = |
| `test_triage_ui::test_unset_leaves_the_public_surface_untouched` — pinned `PUBLIC_PREFIXES` | the exact-match tuple now ends with `"/api/v1/schr"` | **!** |

**!** `/api/v1/schr` is a new public prefix: a DEGRADED device with an expired token must still be
able to report. The pin is still an exact match, so any further widening fails the test. What the
public routes can do to a device is bounded by `tests/unit/test_r2_nonce_dos.py` (follow-up 2).

## tests/unit (other)

| File | Change | |
|---|---|---|
| `test_ai_inference.py` | `test_single_latency_under_target` (count == 50, p99 < 10 ms, > 100 inferences/s) moved to `tests/perf/test_inference_latency.py`: the same two bars, 3 independent runs of 200, **every** run must pass (pre-task, as instructed) | R, + |
| `test_broker_crl_stage.py` | `test_one_reissue_covers_crl_and_stage` was removed with the mocked-script tests. **Restored in this audit** (renew runs `reissue_crl.sh` once for the CRL and broker-copy targets). `test_renewal_and_prepare_stage_the_broker_copy` pinned two shell fragments (`config/mosquitto/certs`, `cmp -s`); the scripts now call `core.zerotrust.crl_stage`, so it pins that, and `tests/integration/test_reissue_crl_stage_real.py` runs the real script and asserts the copy is byte-identical, replaced (not rewritten in place), no `.tmp` left, SIGHUP sent iff configured, the broker not restarted | **restored**, + |
| `test_live_gaps_closure.py` | "a second `IdentityManager` issues a cert the gateway rejects" → "a second hierarchy": same two asserts (invalid at A, valid at B); token carrier must report an SCHR before it refreshes (new assert) | = , + |

## tests/conftest.py

Fixtures only: a session lab PKI (the gateway creates no CA), `identity_manager` is now the
gateway's own, new `stack` and `rig`. No assertion removed.

## Not changed by R2, but pinned by it

`tests/unit/test_r2_*` (CA + ledger 17, PUF 27, SCHR 43, HSM + mutants, nonce DoS 10, crash
recovery 22) are new. Each negative in the SCHR verifier has a source-level mutation control
(`deployment/r2/mutants.py`); the follow-up tests were each run against a deliberately broken
build and failed there (`docs/r2_followups.md`).

---

# FU3: the follow-ups audit (round 2 brief on a4e690e)

**Before `e267846`** (the SHA the reviewer audited) -> **after `17bc218`** (final code).
Method: every test file changed in `git diff e267846..17bc218 -- tests`; for files created
inside the range, every commit that edited them after creation (`git log --follow`); each
removed or changed assertion read against what replaced it. Collected:
**1339 -> 1395** (`pytest --co`, addopts cleared), node-id diff: **0 removed, 56 added**.
**Step C correction (2026-10-13):** the 1395 / 56 above was collected at `e919f3f`, one commit
before `25fdc34` added the two `test_result_store_clean_tree.py` tests (both reviewed below).
Re-collected at `17bc218` in a clean worktree, both `python -m pytest --co -q -p no:cacheprovider`
and the same with `-o addopts=""`: **1397**; `e267846`: **1339**; node-id diff **0 removed, 58 added**;
0 duplicate ids. This matches the 1397 passed in `results/r2_followups/17bc218_raw/suite.txt`
(`python -m pytest -q -p no:cacheprovider`, `final_batch.sh:18`). Per-commit counts:
f119edf 1362, 132b3c9 1372, 14c2d75 1376, bcfdadd 1385, 4ff4200 1389, 366e132..e919f3f 1395,
25fdc34..17bc218 1397.
**No test file deleted; no `skip` / `skipif` / `xfail` / flaky marker added or removed**
(`git diff e267846..17bc218 -- tests | grep` for each marker: nothing). One added id,
`test_zerotrust_policy.py::test_the_ca_is_the_imported_intermediate`, is a re-collection
(that module does `from tests.unit.test_zerotrust import *`).

Verdict key: **STRONGER**, **EQUAL**, **WEAKER** (restored if security), **BY REQUIREMENT**
(the old assertion encoded behaviour the brief removes; the security property is kept).

### tests/unit/test_r2_schr.py

| old | new | | verdict |
|---|---|---|---|
| `test_the_verify_result_never_carries_a_reason_to_the_device`: `/schr/challenge` with no bearer -> nonce; valid frame posted with no bearer -> `{"accepted": True}`; 3 garbage frames -> 400 `{"accepted": False}`; `"zz"` -> `{"accepted": False}` | **The CODE changed** (bcfdadd: `/schr/challenge` refuses any caller not proven to be the device, A-R2-5), **the TEST was adapted** (a4e690e): it obtains the device's bearer and sends it on the challenge and the valid frame. All 5 assertions kept verbatim; the garbage frames are still posted without a bearer. 17bc218 adds: an invalid record on the AUTHENTICATED channel -> 400 and exactly `{"accepted": False}` | = then + | STRONGER |
| -- | `test_one_missed_t_fresh_interval_degrades_and_never_quarantines`, `test_tiering_scenario_on_the_real_service`, 2 mutation controls | + | STRONGER (new) |

### tests/unit/test_r2_ca_ledger.py

| old | new | | verdict |
|---|---|---|---|
| `test_ledger_write_is_atomic_and_idempotent`: `assert not glob("*.lock")` (no lock file left) | the lock became a kernel `flock` (f119edf; the SIGKILL campaign found the `O_EXCL` file wedged the gateway after a kill), so the FILE persists by design. Replaced by re-acquiring the lock; a4e690e made that an **unchecked call** -- **17bc218 asserts it** (`is True`; a held lock would raise) | ! -> = | EQUAL (made explicit in this audit) |
| `test_ledger_lock_is_never_stolen`: a lock FILE with content -> `not stealing`; `assert lock.exists()` | a REALLY held OS lock -> `not stealing`; after release the write succeeds. `lock.exists()` dropped (meaningless for flock) | = | EQUAL |
| -- | `test_a_holder_killed_inside_the_lock_does_not_wedge_the_ledger` | + | STRONGER (new) |

### tests/unit/test_r2_nonce_dos.py (created 132b3c9; edited bcfdadd, 366e132)

| old | new | | verdict |
|---|---|---|---|
| (bcfdadd) parametrized `..._from_an_unauthenticated_client_is_rate_limited` over `/schr/challenge` and `/auth/challenge`: 60 requests -> a 429 | `/auth/challenge` keeps the same assertion; for `/schr/challenge` the 429 case became `test_http__schr_challenge_for_X_is_REFUSED_to_anyone_not_proven_to_be_X`: no bearer / other device's bearer / garbage / forged CN -> **403 every time and no nonce in any pool** | + | STRONGER |
| (366e132) `_flood_scenario`: attacker 3 x per round (45 requests, overflowed the `<src>\|<claim>` 20/min bucket) | attacker 15 x per round (225 > the per-source pool of 200): the same `flood_429 > 0` and `429 not in victim` assertions still bite | = | EQUAL |
| (366e132) `test_http__a_refused_request_spends_nobody_elses_budget`: same host, claim `a` x20 -> 200, 21st -> 429, **claim `b` -> 200** | one pool per source: 200 x limit, then 429 for claim `a` **and claim `b`**; refusals are NOT counted (`len(bucket) == limit`); another host -> 200; a device with a bearer on the SAME host -> 200 | B1 | BY REQUIREMENT: the old "other claim -> 200" asserted the claim-keyed bucket the brief forbids; "a refusal spends nobody else's budget" is kept and checked more directly |

### tests/integration/test_gateway_api.py

| old | new | | verdict |
|---|---|---|---|
| `test_rate_limit_enforced`: 1005 x `/health` with `X-Device-ID: ratelimit-probe` ("isolated bucket") -> a 429, at most 1000 x 200 | same 1005 requests, same two assertions, same production 1000/min limit, through the device's **bearer** (`sub:<device>`) -- a claimed header no longer selects a bucket | B1 | BY REQUIREMENT, same strength |

### tests/unit/test_r2_crash_recovery.py (created f119edf)

| old | new | | verdict |
|---|---|---|---|
| docstrings of `test_power_loss_..._one_record_survives` and `test_documented_limit__...` described the background-fsync window | docstrings updated (since A-R2-7 the window is closed before the ack); **no assertion changed** | = | EQUAL |
| -- | `test_mutation__without_the_crl_import_a_lost_ledger_record_is_lost`, `test_monotone__*` (2), `test_publish_checks_the_broker_copy_too` | + | STRONGER (new) |

### Fixtures / other

| file | change | verdict |
|---|---|---|
| `tests/integration/test_reissue_crl_stage_real.py` | fixture only: a root -> intermediate throwaway PKI (`load_ca` refuses a self-signed CA) and the `core` + `hw_sim` packages copied into the temp tree (the script now signs through the HSM). Every assertion unchanged | EQUAL |
| `tests/pki_factory.py` | opt-in `with_intermediate=False`; default output byte-for-byte the same code path | n/a |
| `tests/security/test_penetration.py`, `tests/unit/test_zerotrust.py` | assertions ADDED only (`cert_invalid` reason; CA is the imported intermediate) | STRONGER |
| `tests/unit/test_broker_crl_stage.py` | `test_one_reissue_covers_crl_and_stage` RESTORED (first audit) | STRONGER |
| `tests/unit/test_result_store_clean_tree.py` | 2 tests added (FU-E) | STRONGER |
| `tests/unit/test_r2_relogin_flood.py` | new (FU2): 3 scenarios + 3 mutation controls | STRONGER (new) |

**Result: 0 security assertions left weaker.** One unchecked call made explicit, one
authenticated-channel case added, two assertions changed by requirement B1 (named above).
