#!/usr/bin/env bash
# R2 Step 3b: build the guest's golden ext4 disk + kernel/initrd into the Docker
# volume ztiot-vm-scratch (never in the repo, never on the CA backup drive).
# The guest's /repo is `git archive HEAD` of a CLEAN tree: it runs one SHA.
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../../.."
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "build_vm: tree is dirty" >&2; exit 3; }
SHA=$(git rev-parse --short HEAD)
docker build -q -t ztiot-vm-guest:dev -f deployment/r2/vm/Dockerfile.guest deployment/r2/vm >/dev/null
docker build -q -t ztiot-vm-qemu:dev -f deployment/r2/vm/Dockerfile.qemu deployment/r2/vm >/dev/null
docker volume create --label ztiot.purpose=vm-powerloss-scratch ztiot-vm-scratch >/dev/null
Q="docker run --rm -i -v ztiot-vm-scratch:/vm ztiot-vm-qemu:dev"
$Q sh -c 'rm -rf /vm/root /vm/golden.raw /vm/runs && mkdir -p /vm/root'
cid=$(docker create ztiot-vm-guest:dev)
docker export "$cid" | $Q tar -x -C /vm/root
docker rm "$cid" >/dev/null
git archive HEAD | $Q sh -c 'rm -rf /vm/root/repo && mkdir /vm/root/repo && tar -x -C /vm/root/repo'
$Q sh -c "echo $SHA > /vm/root/repo/.zt_sha && chmod +x /vm/root/repo/deployment/r2/vm/guest_init.sh \
  && cp \$(ls /vm/root/boot/vmlinuz-* | head -1) /vm/vmlinuz && cp \$(ls /vm/root/boot/initrd.img-* | head -1) /vm/initrd \
  && mkfs.ext4 -q -F -L ztroot -d /vm/root /vm/golden.raw 6G && rm -rf /vm/root && echo $SHA > /vm/golden.sha && ls -la /vm"
echo "build_vm: golden disk at $SHA"
