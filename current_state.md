# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 3 — Zero-Trust Authentication] — verify PASS (8/8) — key metrics: cert_issuance=5.71ms (<2000ms), jwt_validate=0.385ms (<50ms), test_coverage=92.4% (>=85%), 36 unit tests pass
- Phases 0-2: fully verified — condensed to VERIFIED-PHASES LEDGER below

Current progress:
- Phase 3 fully complete. Implemented core/zerotrust/{identity_manager,auth_engine,mtls_config}.py + rewrote tests/unit/test_zerotrust.py (36 tests) + deployment/scripts/gen_pki.sh.
- identity_manager: full CA/X.509 lifecycle (create_root_ca, issue/renew/revoke, verify, chain, CSR, OCSP stub, CRL, cert pinning) with PostgreSQL->SQLite audit store; kept legacy issue_device_cert/verify_device_cert for gateway DI + conftest fixture.
- auth_engine: RS256 JWT (python-jose, 15-min expiry, fingerprint+cert_thumbprint claims), rate limit 3/5min, continuous verification, sessions, audit log; AuthEngine() now no-arg; kept legacy revoke(device_id) for ai_defense response_engine.
- mtls_config: TLS1.3-only, mTLS CERT_REQUIRED, ALPN ztiot/1.0, cert pinning; tested with a real loopback TLS1.3 mutual handshake using the generated dev PKI.
- Windows adaptations: gen_pki.sh needs MSYS_NO_PATHCONV=1 (stops /C=US subj mangling) and real temp .ext files instead of bash <(...) process substitution (native OpenSSL can't read /dev/fd). certs/ is gitignored (keys/crts/pems not committed).
- NOTE (not Phase 3): tests/unit/test_sidechannel.py has 3 pre-existing failures (feature_extractor._dwt_features odd-length broadcast bug, shapes 313 vs 312) — belongs to the side-channel phase, untouched here.

Next step:
- Phase 4 — next phase per project plan (Side-Channel monitors core/sidechannel/ and/or AI-Defense core/ai_defense/). First action: obtain/confirm the Phase 4 task spec, then read existing scaffolding in the target package before implementing. While there, fix the feature_extractor DWT odd-length bug noted above if Phase 4 covers sidechannel.
- Dependency: start Docker Desktop manually if Phase 4 needs live PostgreSQL/InfluxDB/Redis integration tests.

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
- [Phase 3]: verified=YES, result_json=verify_phase3_result.json, git_tag=v3
