# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 2 — HSM + PUF Core] — verify PASS (6/6) — key metrics: key_gen=1.14ms (<500ms), encrypt_decrypt=Match, puf_uniqueness=50.07% (>45%), puf_reliability=100% (>90%), test_coverage=93.7% (>=85%), 43 unit tests pass
- Phases 0-1: fully verified — condensed to VERIFIED-PHASES LEDGER below

Current progress:
- Phase 2 fully complete. Implemented core/hsm/{hsm_interface,key_manager,puf_engine,secure_storage,hw_bridge}.py + tests/unit/test_hsm.py.
- Windows adaptations: no native PKCS#11/SoftHSM2 -> software backend via hw_sim PKCS#11 bridge + `cryptography` (real AES-256-GCM/RSA-4096/EC-P256); SQLAlchemy 2.0.23 is broken on Py3.13 -> KeyManager uses raw psycopg2 with automatic SQLite fallback for key metadata; pytest.ini coverage flags de-globalized so each verify_phaseX scopes its own --cov.

Next step:
- Phase 3 — next phase per project plan (likely Zero-Trust Auth/Policy core under core/zerotrust/ or Side-Channel monitors under core/sidechannel/).
- First action: obtain/confirm the Phase 3 task spec, then read existing scaffolding in the target package before implementing.
- Dependency: start Docker Desktop manually if Phase 3 needs live PostgreSQL/InfluxDB/Redis integration tests.

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
