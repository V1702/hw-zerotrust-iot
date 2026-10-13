#!/bin/sh
# R2 Step 3b: PID 1 of the QEMU guest (kernel arg init=). Mounts the basics, starts
# the run named by zt.mode, then powers the guest off. No sync at the end: a crash
# point is a SIGKILL of qemu from the host, never a clean shutdown.
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev 2>/dev/null
mkdir -p /dev/pts /run && mount -t devpts devpts /dev/pts && mount -t tmpfs tmpfs /run
mount -o remount,rw /
hostname gateway
printf '127.0.0.1 localhost broker gateway\n' > /etc/hosts
for m in nf_tables nft_ct nft_chain_nat; do modprobe "$m" 2>/dev/null; done
ip link set lo up
stty -F /dev/ttyS1 raw -echo 115200
arg() { sed -n "s/.*zt\.$1=\([^ ]*\).*/\1/p" /proc/cmdline; }
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONPATH=/repo PYTHONUNBUFFERED=1 HOME=/root
export ZT_BROKER_CRL=/broker-certs/crl.pem ZT_BROKER_RELOAD=proc:mosquitto
export ZT_CRASH_NO_RECOVERY="$(arg norecov)" ZT_R1_GIT_SHA="$(cat /repo/.zt_sha 2>/dev/null)"
cd /repo
python3 -m deployment.r2.vm.guest_e2e "$(arg mode)" "$(arg arg)" > /dev/ttyS0 2>&1
echo "guest_init: run finished rc=$?" > /dev/ttyS0
poweroff -f 2>/dev/null || echo o > /proc/sysrq-trigger
sleep 30
