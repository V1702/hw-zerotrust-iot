#!/usr/bin/env bash
# Build ztiot-vlsi:v0 then ztiot-vlsi:v9 (the formal image run_formal.sh / run_r3_formal.sh need).
# The v0 build context is a 1-file temp dir: Dockerfile.vlsi only COPYs vlsi/requirements-vlsi.txt.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ctx=$(mktemp -d); trap 'rm -rf "$ctx"' EXIT
mkdir -p "$ctx/vlsi"; cp vlsi/requirements-vlsi.txt "$ctx/vlsi/"
docker build -t ztiot-vlsi:v0 -f vlsi/docker/Dockerfile.vlsi "$ctx"
docker build -t ztiot-vlsi:v9 -f vlsi/docker/Dockerfile.formal vlsi
