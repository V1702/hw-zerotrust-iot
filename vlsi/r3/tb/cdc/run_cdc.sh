#!/bin/sh
# CDC crossing bench (tb_cdc.sv): fixed RTL and the pre-fix mutation control, at several
# ring/system frequency ratios, in parallel. Run in ztiot-vlsi:v9-r3 from /repo:
#   sh vlsi/r3/tb/cdc/run_cdc.sh [reads] [ratios...]
# Writes vlsi/r3/tb/cdc/build/<rtl>_<ratio>.log and prints every CDC_SUMMARY / CDC_RING line.
set -e
READS=${1:-1000000}
shift || true
RATIOS=${*:-"1.5 2.58 4.0 0.7"}
D=vlsi/r3/tb/cdc
B=$D/build
OLD_REV=3479d13
mkdir -p $B
git -c safe.directory=/repo show $OLD_REV:vlsi/r3/rtl/sensor_r3.sv > $B/sensor_r3_old.sv
iverilog -g2012 -DR3_SIM_CDC -o $B/fixed.vvp $D/tb_cdc.sv vlsi/r3/rtl/ro_bank_r3.sv vlsi/r3/rtl/sensor_r3.sv
iverilog -g2012 -DR3_SIM_CDC -DOLD_RTL -o $B/old.vvp $D/tb_cdc.sv $D/ro_bank_r3_old_cdc.sv $B/sensor_r3_old.sv
for r in $RATIOS; do
  for rtl in fixed old; do
    ( vvp -n $B/$rtl.vvp +ratio=$r +reads=$READS > $B/${rtl}_$r.log 2>&1 ) &
  done
done
wait
grep -h "CDC_" $B/*.log
