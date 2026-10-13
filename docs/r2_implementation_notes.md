# R2 — implementation notes, limits, and how to run it

Read `docs/schr.md` (the frozen specification) first. This file records what the
specification does not say: what the code does about the details, where it is limited,
and how to reproduce the run. It is NOT frozen.

## Where things live

| Concern | File |
|---|---|
| SCHR codec, 7-step verifier, staleness monitor, trust effects | `core/zerotrust/schr.py` |
| HKDF key hierarchy, domain labels, PUF commitment, certificate OID | `core/zerotrust/key_hierarchy.py` |
| PUF enrolment + proofs (keys in the HSM token) | `core/zerotrust/puf_registry.py` |
| single-use, per-device, expiring nonces (HSM RNG) | `core/zerotrust/nonce_store.py` |
| durable state: enrolments, config digests, **counter CAS**, audit | `core/zerotrust/r2_store.py` (PostgreSQL; SQLite for the unit suite only) |
| CA bound to the HSM; revocation ledger | `core/zerotrust/ca_signer.py`, `core/zerotrust/revocation_ledger.py` |
| SCHR-driven DEGRADED/QUARANTINED | `ResponseEngine.enforce_schr` |
| simulated PUF + device emulator | `hw_sim/sram_puf.py`, `hw_sim/emulated_device.py` |
| lab, harness, mutation controls | `deployment/r2/` , `deployment/lab_pki.py` |

## Configuration

* `ZT_R2_DSN` — PostgreSQL DSN for the R2 state. **Unset = SQLite, in memory**: the counter
  and the enrolments do not survive the process, readiness lists it as DEGRADED. An
  unreachable DSN raises; there is no fallback to SQLite.
* `ZT_CA_CERT_PATH` / `ZT_CA_CHAIN_PATH` / `ZT_CA_LEDGER_PATH` — the intermediate, the
  chain bundle, the openssl `index.txt`. Defaults point at `certs/`. (`ZT_CA_KEY_PATH` was
  removed in R2 Step 4: the key is imported once with `deployment/ca/ca.sh import-once`
  and start-up never reads a key file.)
* `ZT_HSM_BACKEND=pkcs11` selects the real token (SoftHSM in the lab); `sim` is the
  software bridge. On `pkcs11` the CA key and every per-device key are sensitive and
  non-extractable objects, signatures and CMACs are made inside the token, and the nonce
  RNG is `C_GenerateRandom`.
* `python -m gateway --serve` starts the staleness monitor (`start_schr_monitor`).

## Limits (stated, not fixed)

1. **Channel authentication.** See `docs/schr.md` §6: the immediate-QUARANTINED rule applies
   only to a submission on a channel authenticated as that device. This is the author's
   reading of the trust mapping and is flagged for review.
2. **Nonce flooding.** At most 4 live nonces per (device, purpose); a caller that asks for
   challenges for a victim's id faster than the victim answers evicts the victim's pending
   nonce and the victim's record fails `nonce_unknown` (it retries). No per-caller limit
   beyond the gateway's global 1000 req/min.
3. **Audit durability.** The SCHR audit log commits without waiting for the WAL flush
   (`synchronous_commit=off` on its own connection pool): a crash may lose the last few
   hundred milliseconds of audit rows. The counter's compare-and-set is fully durable.
   (Measured: a flushed INSERT was ~5 ms, the same as the CAS; unflushed audit brought the
   verify p50 from ~12 ms to ~7 ms in the lab.)
4. **The PUF is simulated.** Entropy, bias, ageing and the noise model are not claims about
   silicon. The fuzzy extractor is a repetition code (N=21): its failure probability at the
   modelled 4 % flip rate is ~3e-8 per reconstruction, and a failed decode is detected, never
   used.
5. **In-memory nonces.** A gateway restart forgets every outstanding nonce (fail closed:
   devices ask again). The counter survives (PostgreSQL).
6. **Single gateway.** The per-device lock is in-process; the *database* is what makes two
   concurrent submissions of one record yield exactly one acceptance, so a second gateway
   process on the same PostgreSQL would still be correct for the counter, but the nonce store
   would not be shared.
7. **Ledger durability on the REVOKED path.** A revocation renames the ledger into place
   atomically (visible to the CRL signed next) WITHOUT an fsync, and the fsync starts only
   after the last latency-critical step of `_enter_revoked` and is not joined. Reason (measured,
   not assumed): with the fsync in front of or beside the CRL signing, the R1 REVOKED chain's
   p99 was 130-213 ms in 3 of 4 runs on this Docker Desktop VM -- an fsync in flight stalls the
   CRL rename behind its journal commit -- and 55-74 ms (max 63-94) with it last. The window
   between "the broker refuses" and "the ledger is on stable storage" is a few to tens of
   milliseconds; a failed flush is logged ERROR and `IdentityManager.wait_durable()` returns
   False. Every other ledger write (issuance records, the CRL number) and every non-latency-
   budgeted revocation (`sync=True`, the default) fsyncs before returning. The CRL file itself
   is staged with an atomic rename and is not fsynced (unchanged from R1).
8. `core/hsm/puf_engine.py` remains as the Phase-2 metrics model. It is off the auth path
   (a test pins that), and its docstring says why it must stay there.

## Reproduce

```
docker build -f deployment/r1/Dockerfile.r1 -t ztiot-r1:dev deployment/r1   # psycopg2 is in the image
python verify_r1.py          # x3 on the same commit (the auth path changed)
python verify_r2.py          # 3 independent container runs + restart + pre-R2 attack
python -m pytest tests -q    # alone; tests/perf is excluded (python -m pytest tests/perf -m perf)
```
