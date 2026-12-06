#!/usr/bin/env bash
# run_cdc_formal.sh — RO-counter read discipline, formal (inside ztiot-vlsi:v9-r3, from /repo):
#   bash vlsi/r3/formal/cdc/run_cdc_formal.sh
# fixed = HEAD RTL (R3_SIM_CDC model, FORMAL: no skew); old = 3479d13 sensor_r3 + the bench's
# pre-fix ro_bank model (vlsi/r3/tb/cdc/ro_bank_r3_old_cdc.sv). Gate: fixed proofs PASS, old
# proofs FAIL, the C-08 running-sample control FAILs, covers reached. Writes vlsi/r3/formal/cdc/build/cdc_formal.json.
set -u
D=vlsi/r3/formal/cdc
B=$D/build
rm -rf $B; mkdir -p $B
git -c safe.directory=/repo show 3479d13:vlsi/r3/rtl/sensor_r3.sv > $B/sensor_r3_old.sv
sv2v -DR3_SIM_CDC -DFORMAL vlsi/r3/rtl/ro_bank_r3.sv vlsi/r3/rtl/sensor_r3.sv > $B/fixed_dut.v || exit 2
sv2v -DR3_SIM_CDC vlsi/r3/tb/cdc/ro_bank_r3_old_cdc.sv $B/sensor_r3_old.sv > $B/old_dut.v || exit 2
# C-08 control: a reference-ring (nonce) sample emitted in every running PUF clk
python3 - <<'PY' || exit 2
from pathlib import Path
src = Path("vlsi/r3/rtl/sensor_r3.sv").read_text()
old = "                P_RUN: begin\n"
assert src.count(old) == 1, "MUTATION POINT MOVED"
Path("vlsi/r3/formal/cdc/build/sensor_r3_refrun.sv").write_text(src.replace(old, old + "                    ref_smp <= 1'b1;\n"))
PY
sv2v -DR3_SIM_CDC -DFORMAL vlsi/r3/rtl/ro_bank_r3.sv $B/sensor_r3_refrun.sv > $B/refrun_dut.v || exit 2
cd $D
for t in puf_fixed puf_old puf_refrun puf_cover snap_fixed snap_old snap_cover; do
  SECONDS=0
  timeout 1800 sby -f --prefix build/sby cdc.sby $t > build/sby_$t.log 2>&1
  echo "$? $SECONDS" > build/rc_$t
done
python3 - <<'PY'
import json, re
from pathlib import Path
b = Path("build")
want = {"puf_fixed": "PASS", "puf_old": "FAIL", "puf_refrun": "FAIL", "puf_cover": "PASS",
        "snap_fixed": "PASS", "snap_old": "FAIL", "snap_cover": "PASS"}
out = {}
for t, exp in want.items():
    log = (b / f"sby_{t}.log").read_text(errors="replace")
    m = re.findall(r"DONE \((\w+), rc=(\d+)\)", log)
    status = m[-1][0] if m else "NO-RESULT"
    rc, secs = (b / f"rc_{t}").read_text().split()
    out[t] = {"status": status, "expected": exp, "ok": status == exp, "seconds": int(secs)}
out["gate_pass"] = all(v["ok"] for v in out.values() if isinstance(v, dict))
(b / "cdc_formal.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))
PY
