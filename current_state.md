# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 0 — Environment & Hardware Simulation Setup] — verify PASS — key metrics: openssl=4.0.1, python=3.13.14, gcc=16.1.0(WinLibs), arm-none-eabi-gcc=7.2.1(Arduino), hw_sim_files=8, hsm_sim=PKCS11Bridge(Python), cryptography=49.0.0

Current progress:
- Phase 0 fully complete. Windows-native adaptation applied (no WSL/apt-get; winget used instead).
- Docker Desktop installed but NOT RUNNING — must be started before Phase 1 container steps.
- ARM cross-compiler found at Arduino15 path (7.2.1); newer winget toolchain may appear after re-login.

Next step:
- Phase 1 — Device Agent Firmware & Zero-Trust Protocol Implementation
- First action: create firmware/src/device_agent.c (ESP32 zero-trust boot + ATECC608A attestation flow)
- Dependency: start Docker Desktop before any container-based steps in Phase 1

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
