#!/usr/bin/env bash
# build_host.sh — reproducible host build of the ZTIoT device agent (Phase 9).
#
# There is no physical ESP32 / ATECC608A or proprietary "Anti Gravity" simulator
# on this dev box, so the agent is compiled with the host toolchain into a
# host-arch simulation binary (firmware/build/device_agent.bin). This is the
# exact artefact verify_phase9.py and hw_sim/device_sim.py consume.
#
# For a real device build instead, use CMake with -DZTIOT_EMBEDDED=ON inside the
# ESP-IDF / ARM SDK (links mbedTLS + MQTT-C + cryptoauthlib); see CMakeLists.txt.
#
# Usage:  bash firmware/build_host.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/device_agent"
BOOT="$HERE/bootloader"
OUT="$HERE/build"
mkdir -p "$OUT"

echo "[build] compiling ZTIoT device agent (host simulation target)"
gcc -O2 -std=c11 -Wall -Wextra \
    -I"$SRC" -I"$BOOT" \
    "$SRC/main.c" \
    "$SRC/hsm_driver.c" \
    "$SRC/zerotrust_client.c" \
    "$SRC/crypto_utils.c" \
    "$BOOT/secure_boot.c" \
    -o "$OUT/device_agent.bin"

# stat, not a Windows python: an MSYS path inside a `python -c` string is not converted
SIZE_MB=$(stat -c %s "$OUT/device_agent.bin" | awk '{printf "%.3f", $1/1e6}')
echo "[build] OK -> firmware/build/device_agent.bin (${SIZE_MB} MB)"
