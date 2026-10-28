#!/bin/sh
# Snapshot-interval bias grid (tb_snap_bias.sv, config/r3_snapshot_bias.json). Run in
# ztiot-vlsi:v9-r3 from /repo after `python vlsi/r3/tb/cdc/snap_bias.py cells`:
#   sh vlsi/r3/tb/cdc/run_snap_bias.sh [jobs]
# Writes vlsi/r3/tb/cdc/build/bias/<cell>.log; then `python vlsi/r3/tb/cdc/snap_bias.py analyze`.
set -e
J=${1:-7}
D=vlsi/r3/tb/cdc
B=$D/build/bias
mkdir -p $B
# iverilog 12 cannot parse aes_pkg: sv2v-normalise the AES core first (as vlsi/r3/tb/Makefile)
sv2v -I vlsi/rtl -I vlsi/r3/rtl vlsi/rtl/crypto/aes_pkg.sv vlsi/r3/rtl/aes256_r3.sv > $B/aes_sv2v.v
SRC="$D/tb_snap_bias.sv $B/aes_sv2v.v vlsi/r3/rtl/ro_bank_r3.sv vlsi/r3/rtl/sensor_r3.sv"
iverilog -g2012 -DR3_SIM_CDC -o $B/fixed.vvp $SRC
iverilog -g2012 -DR3_SIM_CDC -DMUT_GATE_ACTIVE -o $B/mut_gate_active.vvp $SRC
iverilog -g2012 -DR3_SIM_CDC -DMUT_REQ_LAG -o $B/mut_req_lag.vvp $SRC
# reference: -DFORMAL drops the r3_xing skews only (ro_bank_r3.sv line 33; no other DUT file uses it)
iverilog -g2012 -DR3_SIM_CDC -DFORMAL -o $B/noskew.vvp $SRC
# one line per cell: <name> <rtl> <plusargs...>
xargs -P "$J" -L 1 sh -c 'n=$0; r=$1; shift; vvp -n '"$B"'/$r.vvp "$@" > '"$B"'/$n.log 2>&1' < $B/cells.txt
grep -h "BIAS_CELL" $B/*.log | wc -l
