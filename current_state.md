# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 10 — Gateway API & Communication] — FULLY VERIFIED PASS (8/8 checks). Docker bring-up done post-reboot (virtualization enabled in BIOS): all 4 services live + functional, schema migrated to live Postgres, mTLS 1.3 broker handshake proven. git_tag=v10.
- Phases 0-9: fully verified — condensed to VERIFIED-PHASES LEDGER below

Current progress (Phase 10 CLOSED 2026-06-20):
- verify_phase10.py overall_status=PASS, exit 0. 8/8 checks: gateway_files, api_routes 9/9, api_response_time=9.94ms<200, docker_postgresql/influxdb/mosquitto/redis all running, integration_tests=12 passed. Clean artifact written to verify_phase10_result.json (verifier now self-writes the JSON + forces UTF-8 stdout so the success banner no longer crashes the cp1252 Windows console).
- Docker bring-up (the previously-deferred work, now DONE):
    - `docker compose up -d` → postgres:15-alpine, influxdb:2.7-alpine, eclipse-mosquitto:2.0, redis:7.2-alpine all Up (postgres healthcheck=healthy).
    - `python gateway/db/migrate.py` (DB_PASSWORD from .env) → backend=postgresql, applied=True; `\dt` confirms all 5 tables live in zerotrust_iot (devices, certificates, auth_events, attack_incidents, policy_violations). No longer the SQLite mirror.
    - Live smoke tests (honesty bar): redis PING→PONG (auth), influx ping→OK, postgres public-table count=5, mosquitto 8883 accepts a real TLS 1.3 mutual-auth handshake with certs/device_001 (Verify return code 0, TLS_AES_256_GCM_SHA384); certless probes correctly rejected (require_certificate enforced).
- Code (unchanged this session, all green): 10.1 main.py FastAPI middleware (request-ID, JSON logging, 1000 req/min sliding-window rate limit, RS256 JWT on non-public routes, HSTS); 10.2 auth.py (device/refresh/revoke/verify via real AuthEngine+IdentityManager); 10.3 devices.py (list/get/enroll/isolate/restore/history, thread-safe DeviceRegistry); 10.4 monitoring.py (alerts/stats/sla + WS /live); 10.5 broker_config.py (TLS1.3 8883, per-device ACL, InfluxDB bridge); 10.6 db schema+migrate; 10.7 startup.py bootstrap+readiness_report+uvicorn_tls_kwargs.
- HONESTY (patent/paper, see [[project-patent-research-goal]]): integration tests use in-process Starlette TestClient (rate-limit/JWT/routing genuinely exercised); TLS/mTLS now ALSO proven live against the real mosquitto container (not just documented). DeviceRegistry in-memory; live Postgres holds the schema. Nothing faked.

Next step:
- Phase 10 is CLOSED. Proceed to Phase 11 (final phase per verify_phase10 "Proceed to Phase 11"). Obtain/confirm the Phase 11 spec first.
- After all build phases close, run the deferred paper/patent hardening pass (real SCA dataset validation, baselines/ablations/significance, threat model + novelty docs).
- Docker services left running this session; `docker compose down` when not needed (volumes persist data).

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
- [Phase 3]: verified=YES, result_json=verify_phase3_result.json, git_tag=v3
- [Phase 4]: verified=YES, result_json=verify_phase4_result.json, git_tag=v4
- [Phase 5]: verified=YES, result_json=verify_phase5_result.json, git_tag=v5
- [Phase 6]: verified=YES, result_json=verify_phase6_result.json, git_tag=v6
- [Phase 7]: verified=YES, result_json=verify_phase7_result.json, git_tag=v7
- [Phase 8]: verified=YES, result_json=verify_phase8_result.json, git_tag=v8
- [Phase 9]: verified=YES, result_json=verify_phase9_result.json, git_tag=v9
- [Phase 10]: verified=YES, result_json=verify_phase10_result.json, git_tag=v10
