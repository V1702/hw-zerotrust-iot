# P6 — ESP32: next-session prompt

**Kickoff (paste this):**

> Open P6 (ESP32) per `P6_NEXT_SESSION_PROMPT.md`. Phase A only: take the inventory live,
> settle Gate 0 with me, write and commit `P6_PLAN.md`, touch no hardware, then stop.

---

## Where the project stands (verified 2026-09-10, at `0d43394`)

- **P5 is CLOSED** (`P5_RESULT.md`): 6 real benign captures live, 0 FP / 174 adjudicated
  windows, 0 benign pages, positive control paged the real phone.
- Suite **1125/0 ALONE**. Deployed md5s: v6.tflite `764bee4e271d76384965df242c65b5b2`,
  v6.h5 `9379447d2f3aad9d366f64db994389df`, v5.h5 `ed267812f9e67ba38bb8923175a4759e`.
- 22 flags, 15 live (hive). Degraded list = 2: `root of trust` (a purchase),
  `PKI trust anchor` (a CA).
- **Owed by the operator from P5:** rotate the ntfy topic (it was printed before the
  redaction fix landed). The topic lives in the HKCU hive only — never in a file.

## What exists for ESP32 today — facts, not plans

- `firmware/device_agent/` (C: `main.c`, `zerotrust_client.c`, `hsm_driver.c`,
  `crypto_utils.c`) and `firmware/bootloader/secure_boot.c`, built **host-arch only**
  by `firmware/build_host.sh` → `firmware/build/device_agent.bin`. It has never been
  cross-compiled for an ESP32.
- **No ESP32 toolchain on PATH:** `idf.py`, `pio`, `esptool`, `arduino-cli` all absent.
- The HIL harness is **host-simulated**: `hw_sim/hil_runner.py` states there is no
  physical ESP32 on this host; the secure element is `hw_sim/hsm_sim/atecc608a_sim.py`;
  `core/hsm/hw_bridge.py` reports `ATECC608A_SIM`.
- `config/devices.yaml` declares `esp32_v1` (ESP32 + ATECC608A) and `esp32_v2`
  (ESP32-S3 + ATECC608B).
- `docs/security_audit_report.md` §159: "flash the embedded firmware to ESP32 +
  ATECC608A and re-run the HIL suite against physical glitch/EM injection."

## Gate 0 — the user's answers, before any plan is written

A "no" or "don't have it" CLOSES the item as documented (the HSM precedent:
"BLOCKED BY A PURCHASE"). It is not a failure.

1. **Hardware on the bench.** Which ESP32 board exactly? Is there an ATECC608A/B
   (breakout or on-board)? A USB-serial link? None → P6 is blocked by a purchase.
2. **Scope — pick one:**
   (a) cross-compile + flash `device_agent`, enroll against the live gateway over mTLS;
   (b) (a) + real ATECC608 key custody;
   (c) (b) + physical side-channel capture of the ESP32.
3. **Toolchain install:** may ESP-IDF (pin a version) be installed on this host?
4. **Network exposure:** during P5 the gateway bound 127.0.0.1 only. An ESP32 needs it
   on the LAN, and `/ready` is unauthenticated (`PUBLIC_PREFIXES`); the gateway leaf
   also needs a SAN for the LAN address. Is that exposure approved?

## Traps known before starting

- **ATECC608 zone locks are IRREVERSIBLE.** Locking the config or data zone is a
  one-way operation on a physical part. Never lock without an explicit, separate user go.
- **The detector's domain is Artix-7 ILA traces.** An ESP32 power trace is out of
  domain; any "FP" or "recall" measured on it is not comparable to P5 and must not be
  reported as if it were. Scope (c) needs its own calibration question first.
- Carry the auth token, never re-mint. Record device keys and certs nowhere in the repo.
- Standing rules still hold: never run `train_model_v5.py`; never fp16 the v6 aux
  gate; retune no threshold, band or rung, relax no test; STOP and report if a
  deployed md5 moves; commit no key, certificate, capture or topic; run the suite
  ALONE with `ZT_ALERT_WEBHOOK_URL` cleared in the test process.

## Phase A deliverable

Take the inventory live (the hive wins over any document — report disagreements,
don't reconcile them), get the Gate 0 answers, then write `P6_PLAN.md` with gates,
traps and a stuck-protocol, commit it, report, and **stop**. Phase B runs only on a
separate go.
