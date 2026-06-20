# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 9 — IoT Firmware & Device Security] — verify PASS (7/7) — key metrics: firmware_size=0.158MB (<2MB), all required C functions present, secure_boot/HSM/mTLS verified from REAL execution; full repo suite 218 tests pass
- Phases 0-8: fully verified — condensed to VERIFIED-PHASES LEDGER below

Current progress:
- Phase 9 fully complete. ESP32/ARM device-agent firmware implemented in C, compiled to a genuine host-arch simulation binary, and exercised end-to-end against the real Phase-3 gateway crypto.
- firmware/device_agent/crypto_utils.c/.h: portable reference crypto — sha256, hmac_sha256, pbkdf2_sha256, aes256_gcm_encrypt/decrypt (FIPS-197 AES-256 + GHASH/GCTR), timing_safe_compare. Validated at build time against NIST AES-256-GCM Test Case 14 + SHA256("abc") KATs (CRYPTO SELFTEST OK).
- firmware/device_agent/hsm_driver.c/.h: ATECC608A driver — hsm_init/generate_key/sign/verify/random/get_serial. #ifdef ZTIOT_EMBEDDED -> cryptoauthlib atcab_*; host default -> in-RAM slots + SHA-256 DRBG + HMAC-based signing (documented ECDSA-P256 stand-in). 9-byte serial (ATECC prefix 0x01,0x23 / suffix 0xEE).
- firmware/bootloader/secure_boot.c/.h: secure_boot_verify (image SHA-256 measurement + root-of-trust eFuse anchor .efuse_rot + anti-rollback .boot_counter), update_boot_counter, lock_boot_config, get_firmware_version="1.0.0". Prints SECURE BOOT OK.
- firmware/device_agent/zerotrust_client.c/.h: zerotrust_init/authenticate/send/heartbeat/renew_token. HSM-random nonce + hsm_sign(SLOT_DEVICE_IDENTITY) challenge over nonce||serial -> hardware-rooted possession proof; trust_level=ZT_TRUST_HARDWARE, expires_in=900.
- firmware/device_agent/main.c: host harness run_agent() boots secure_boot -> hsm_init -> key provision -> crypto_selftest -> zerotrust_authenticate -> publish sensors/dev_001/temperature -> heartbeat -> renew. Embedded build -> app_main; host -> main(). Boot log: SECURE BOOT OK / HSM INIT OK / CRYPTO SELFTEST OK / ZEROTRUST AUTH OK / MQTT PUBLISH OK.
- CMakeLists.txt (host + -DZTIOT_EMBEDDED), firmware/build_host.sh reproducible gcc build (gcc -O2 -std=c11 -Wall -Wextra, clean, -> firmware/build/device_agent.bin 0.158MB).
- hw_sim/device_sim.py: boots the real binary (checks boot log) + performs a GENUINE TLS 1.3 mutual handshake over loopback (gateway cert as server, device_001 cert as client via MTLSConfig) + issues real RS256 JWT (AuthEngine) -> hw_sim/simulation_results.json {secure_boot_ok, hsm_init_ok, crypto_selftest_ok, mtls_auth_ok}=all true. DEVICE SIMULATION: PASS.
- HONESTY (patent/paper, see [[project-patent-research-goal]]): clearly labelled host-based simulation — NO physical ESP32/ATECC608A and NO proprietary Anti Gravity simulator on this host. Crypto KATs and the mTLS handshake + JWT are REAL; the flashed-silicon path (xtensa/ARM image, hardware secure-element, on-die secure boot) is NOT validated and remains for the hardware-bring-up pass.
- Runtime artifacts firmware/build/.efuse_rot and .boot_counter are gitignored (match build/); device_agent.bin stays tracked.

Next step:
- Phase 10 — final phase per project plan. First action: obtain/confirm the Phase 10 spec, then read existing scaffolding before implementing. After all build phases close, run the deferred paper/patent hardening pass (real SCA dataset validation ASCAD/DPA-contest, baselines/ablations/statistical significance, threat-model + novelty docs).
- Dependency: MQTT/Redis/InfluxDB/HSM clients are optional everywhere (degrade to logging/in-memory). Firmware rebuilds via `bash firmware/build_host.sh` (host) or CMake -DZTIOT_EMBEDDED=ON (device). zerotrust_ai_v1.tflite committed; .h5/dataset.h5 regenerate via models/train_model.py + generate_dataset.py.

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
