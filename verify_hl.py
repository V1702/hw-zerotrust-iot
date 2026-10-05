#!/usr/bin/env python3
"""verify_hl.py — gate for the fast host link (vlsi/hostlink/).

Every check carries an evidence label:
  RTL-SIM      cocotb + iverilog on the RTL (inside the ztiot-vlsi:v9 image)
  IMPL         Vivado synth/place/route of hl_top for xc7a50t-1csg324
  SIM-HOST     host driver against the behavioural board (hl_fake.py) — NOT hardware
  MEASURED-HW  the real Nexys A7 over its COM port
A hardware check with no board attached is NOT-DONE (it never counts as PASS, and
never silently disappears). overall_status is PASS only when nothing FAILs; the
hardware verdict is reported separately in hw_status.

    python verify_hl.py              # re-run sim + driver checks, read build + HW results
    python verify_hl.py --reuse      # don't re-run cocotb; read the last results
    python verify_hl.py --hw         # also program the board and run the 100k self-test
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HL = ROOT / "vlsi" / "hostlink"
REPORTS = HL / "reports"
IMAGE = "ztiot-vlsi:v9"
VIVADO = os.environ.get("ZT_VIVADO", r"F:\2026.1\Vivado\bin\vivado.bat")
LAT_TARGET_MS = 5.0

sys.path.insert(0, str(HL / "host"))

checks: dict[str, dict] = {}


def check(name: str, label: str, status: str, **detail) -> None:
    checks[name] = {"label": label, "status": status, **detail}
    print(f"[{status:8s}] {label:11s} {name}" + (f"  {detail.get('note', '')}" if detail.get("note") else ""))


def docker(cmd: str, workdir: str = "/w", timeout: int = 1200) -> subprocess.CompletedProcess:
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    return subprocess.run(["docker", "run", "--rm", "-v", f"{HL}:/w", "-w", workdir, IMAGE,
                           "sh", "-c", cmd], capture_output=True, text=True, timeout=timeout, env=env)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--hw", action="store_true")
    a = ap.parse_args()
    REPORTS.mkdir(parents=True, exist_ok=True)
    rtl = "rtl/hl_uart.sv rtl/hl_bridge.sv rtl/hl_axil_regbank.sv rtl/hl_core.sv rtl/hl_top.sv"

    # ---- V1 elaboration ----------------------------------------------------------------
    if a.reuse and (REPORTS / "hl_cocotb_result.json").exists():
        check("V1_elaborates", "RTL-SIM", "PASS", note="reused (sim results exist)")
    else:
        r = docker(f"verilator --lint-only -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL "
                   f"--top-module hl_top {rtl} && iverilog -g2012 -s hl_top -o /tmp/x {rtl} && echo ELAB_OK")
        ok = r.returncode == 0 and "ELAB_OK" in r.stdout
        check("V1_elaborates", "RTL-SIM", "PASS" if ok else "FAIL",
              note="verilator -Wall lint + iverilog -g2012", log=(r.stdout + r.stderr)[-2000:])

    # ---- V2/V3 cocotb ------------------------------------------------------------------
    res_path = REPORTS / "hl_cocotb_result.json"
    if not a.reuse:
        res_path.unlink(missing_ok=True)
        r = docker("make -C tb HL_RESULT=/w/reports/hl_cocotb_result.json > reports/cocotb.log 2>&1; "
                   "grep -E 'TESTS=' reports/cocotb.log")
        print("   cocotb:", r.stdout.strip())
    sim = json.loads(res_path.read_text()) if res_path.exists() else {}
    r1 = sim.get("random_1000", {})
    ok = (r1.get("transactions") == 1000 and r1.get("response_crc_errors") == 0
          and r1.get("bridge_crc_err") == 0 and r1.get("data_mismatches") == 0
          and r1.get("status_errors") == 0)
    check("V2_cocotb_1000_random", "RTL-SIM", "PASS" if ok else "FAIL",
          note=f"{r1.get('transactions')} txns, {r1.get('response_crc_errors')} CRC err, "
               f"{r1.get('data_mismatches')} mismatches", result=r1)
    for key, name in (("error_paths", "V3a_error_paths"), ("burst_fifo", "V3b_burst_and_fifo16")):
        d = sim.get(key, {})
        check(name, "RTL-SIM", "PASS" if d and all(d.values()) else "FAIL", result=d)
    bt = sim.get("baud_tolerance", {})
    ok = bool(bt) and all(v["errors"] == 0 and v["bridge_crc_err"] == 0 for v in bt.values())
    check("V3c_baud_tolerance_pm2p5pct", "RTL-SIM", "PASS" if ok else "FAIL", result=bt)

    # ---- V4 implementation -------------------------------------------------------------
    bj = HL / "build" / "hl_build.json"
    if bj.exists():
        b = json.loads(bj.read_text())
        ok = (b["pin_uart_txd_in"] == "C4" and b["dir_uart_txd_in"] == "IN"
              and b["pin_uart_rxd_out"] == "D4" and b["dir_uart_rxd_out"] == "OUT"
              and b["pin_clk"] == "E3" and abs(b["clk_period_ns"] - 10.0) < 1e-6
              and b["wns_ns"] >= 0 and b["whs_ns"] >= 0 and (HL / "build" / "hl_top.bit").exists())
        check("V4_impl_timing_and_pins", "IMPL", "PASS" if ok else "FAIL",
              note=f"WNS {b['wns_ns']} ns, WHS {b['whs_ns']} ns, C4=IN D4=OUT E3@10ns", result=b)
    else:
        check("V4_impl_timing_and_pins", "IMPL", "NOT-DONE", note="run syn/build_hl.tcl")

    # ---- V5 driver against the behavioural board -----------------------------------------
    for tag, flip in (("clean", 0.0), ("noisy", 2e-4)):
        out = REPORTS / f"hl_simhost_{tag}.json"
        if not a.reuse or not out.exists():
            subprocess.run([sys.executable, str(HL / "host" / "hl_selftest.py"), "--fake",
                            "--p-flip", str(flip), "-n", "100000", "--lat-n", "2000",
                            "--block-reps", "5", "--out", str(out)],
                           capture_output=True, text=True, timeout=1800)
        d = json.loads(out.read_text()) if out.exists() else {}
        ok = d.get("data_errors_total") == 0 and d.get("stress", {}).get("pairs") == 100000
        check(f"V5_driver_100k_{tag}", "SIM-HOST", "PASS" if ok else "FAIL",
              note=f"0 data errors over 100000 pairs, {d.get('injected_bit_flips', 0)} injected "
                   f"flips, {d.get('link_stats', {}).get('retries')} retries"
                   if ok else str(d.get("fatal")))

    # ---- V6-V8 hardware ----------------------------------------------------------------
    from hl_driver import find_port
    hw_path = REPORTS / "hl_hw_result.json"
    port = find_port()
    if a.hw and port:
        p = subprocess.run(["cmd", "/c", VIVADO, "-mode", "batch", "-nojournal", "-nolog",
                            "-source", "syn/program_hl.tcl"], cwd=HL, capture_output=True,
                           text=True, timeout=600)
        if "PROGRAMMED" not in p.stdout:
            check("V6_hw_program", "MEASURED-HW", "FAIL", log=p.stdout[-2000:])
        subprocess.run([sys.executable, str(HL / "host" / "hl_selftest.py"), "--port", port,
                        "-n", "100000", "--out", str(hw_path)], timeout=3600)
    hw = json.loads(hw_path.read_text()) if hw_path.exists() else None
    if hw is None or hw.get("meta", {}).get("label") != "MEASURED-HW":
        why = ("board not attached (no FT2232 channel-B COM port)" if port is None
               else f"board on {port} but not run: python verify_hl.py --hw")
        for n in ("V6_hw_100k_roundtrips_0_errors", "V7_hw_latency_mean_p99", "V8_hw_block_throughput"):
            check(n, "MEASURED-HW", "NOT-DONE", note=why)
    else:
        st = hw.get("stress", {})
        ok = hw.get("id_ok") and st.get("pairs") == 100000 and hw.get("data_errors_total") == 0
        check("V6_hw_100k_roundtrips_0_errors", "MEASURED-HW", "PASS" if ok else "FAIL",
              note=f"{st.get('pairs')} pairs, {hw.get('data_errors_total')} errors, "
                   f"link retries {hw.get('link_stats', {}).get('retries')}", result=hw.get("fatal"))
        lat = hw.get("latency_ms", {})
        ok = bool(lat) and lat["mean"] < LAT_TARGET_MS
        check("V7_hw_latency_mean_p99", "MEASURED-HW", "PASS" if ok else "FAIL",
              note=f"mean {lat.get('mean')} ms, p99 {lat.get('p99')} ms (target < {LAT_TARGET_MS} ms; "
                   f"FTDI latency timer {hw['meta'].get('ftdi_latency_timer_ms')} ms)", result=lat)
        br = hw.get("block_read", {})
        check("V8_hw_block_throughput", "MEASURED-HW", "PASS" if br else "FAIL",
              note=f"{br.get('payload_kB_per_s')} kB/s payload", result=br)

    statuses = [c["status"] for c in checks.values()]
    hw_status = [c["status"] for c in checks.values() if c["label"] == "MEASURED-HW"]
    out = {"phase": "hl", "phase_name": "Fast host link: UART -> AXI4-Lite bridge",
           "timestamp": datetime.now(timezone.utc).isoformat(),
           "overall_status": "FAIL" if "FAIL" in statuses else "PASS",
           "hw_status": "FAIL" if "FAIL" in hw_status else ("NOT-DONE" if "NOT-DONE" in hw_status else "PASS"),
           "checks": checks}
    (ROOT / "verify_hl_result.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"\noverall_status={out['overall_status']}  hw_status={out['hw_status']}")
    return 0 if out["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
