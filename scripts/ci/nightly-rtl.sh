#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
mkdir -p vlsi/sim

image="ztiot-vlsi:nightly-rtl"
repo=$(pwd -W 2>/dev/null || pwd)
{
  docker build --tag "$image" --file vlsi/docker/Dockerfile.vlsi . &&
    MSYS_NO_PATHCONV=1 docker run --rm --network none \
      --user "$(id -u):$(id -g)" --volume "$repo:/work" --workdir /work "$image" \
      make -k -C vlsi verilator-lint sim-all
} 2>&1 | tee vlsi/sim/nightly-rtl.log
