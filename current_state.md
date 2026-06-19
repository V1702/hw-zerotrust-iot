# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 0 — Environment & Hardware Simulation Setup] — verify PASS — key metrics: openssl=4.0.1, python=3.13.14, gcc=16.1.0, arm-none-eabi-gcc=7.2.1, hsm_sim=PKCS11Bridge
- [Phase 1 — Project Foundation] — verify PASS (5/5) — key metrics: dirs=21, files=9, packages=17 importable, docker-compose=valid, configs=valid, requirements_hash=e58327fa

Current progress:
- Phase 1 fully complete. 78 files committed (2711 insertions). git tag v1.
- TF 2.21.0 installed to C:\ztf (Windows long-path workaround); ztf_path.pth adds it to sys.path.

Next step:
- Phase 2 — HSM & Zero-Trust Core Implementation (full integration + database schema)
- First action: implement full HSM PKCS#11 token operations with SoftHSM2 compatibility layer
- Dependency: Docker Desktop must be running for PostgreSQL/InfluxDB/Redis integration tests

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
