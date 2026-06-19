# Hardware Zero-Trust IoT with Side-Channel AI Defense

A hardware security simulation system implementing zero-trust architecture for IoT devices (ESP32 + ATECC608A) with CNN-LSTM AI detection of side-channel attacks.

## Architecture

- **core/hsm** — PKCS#11 HSM abstraction, key lifecycle, PUF engine
- **core/zerotrust** — Device authentication, policy engine, X.509 identity, micro-segmentation
- **core/sidechannel** — Power/timing/EM trace collection and feature extraction
- **core/ai_defense** — CNN-LSTM model training, real-time inference, attack classification, countermeasure dispatch
- **gateway** — FastAPI gateway + MQTT broker + WebSocket real-time feed
- **firmware** — ESP32 device agent + secure bootloader (C/CMake)

## Attack Classes Detected

| Class | Description |
|---|---|
| SPA | Simple Power Analysis — single-trace key extraction |
| DPA | Differential Power Analysis — statistical multi-trace |
| Timing | Cache-timing, Minerva (ECDSA nonce bias) |
| EM/DEMA | Near-field electromagnetic emanation analysis |
| Fault | Voltage/clock/laser glitch injection |

## Quick Start

```bash
cp .env.template .env   # fill in passwords
docker compose up -d    # start PostgreSQL, InfluxDB, Mosquitto, Redis
pip install -r requirements.txt
python -m pytest tests/unit/
```

## Phase Status

| Phase | Status |
|---|---|
| 0 — Environment Setup | PASS (v0) |
| 1 — Project Foundation | IN PROGRESS |
