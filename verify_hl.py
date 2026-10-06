#!/usr/bin/env python3
"""verify_hl.py — gate for the fast host link (vlsi/hostlink/).

Every check carries an evidence label:
  RTL-SIM      cocotb + iverilog on the RTL (inside the ztiot-vlsi:v9 image)
  IMPL         Vivado synth/place/route for xc7a50t-1csg324
  SIM-HOST     host driver against the behavioural board (hl_fake.py) — NOT hardware
  MEASURED-HW  the real Nexys A7 over its COM port
A hardware check with no board attached is NOT-DONE (it never counts as PASS, and never
silently disappears). Status INFO = reported, not gated.

Two bitstreams are verified on hardware and BOTH must pass:
  quiet  build/hl_top.bit      bridge + test register bank
  emi    build/hl_emi_top.bit  the same + AES-256 running continuously + the 16-RO
                               power_proxy_sensor gated per encryption, as in v84
The HL tag is earned only when hw_status == PASS (both builds).

    python verify_hl.py              # re-run sim + driver checks, read build + HW results
    python verify_hl.py --reuse      # don't re-run cocotb; read the last results
    python verify_hl.py --hw         # also program the board with each build and run
                                     # the 100k self-test on it (~a few minutes per build)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HL = ROOT / "vlsi" / "hostlink"
REPORTS = HL / "reports"
# code under test: a run on a dirty tree is refused (R2 pre-task 2); generated
# reports/ and build/ outputs are excluded so a run does not refuse its own outputs
HL_SOURCE_PATHS = ["verify_hl.py", "core/result_store.py", "vlsi/rtl", "vlsi/syn",
                   ":(exclude)vlsi/hostlink/reports", ":(exclude)vlsi/hostlink/build",
                   "vlsi/hostlink"]
IMAGE = "ztiot-vlsi:v9"
VIVADO = os.environ.get("ZT_VIVADO", r"F:\2026.1\Vivado\bin\vivado.bat")
LAT_TARGET_MS = 5.0
N_PAIRS = 100_000
BUILDS = {"quiet": ("hl_top", 0), "emi": ("hl_emi_top", 1)}

sys.path.insert(0, str(HL / "host"))

checks: dict[str, dict] = {}


# History of the V6_emi v84-pacing expectation; see ENG_NOTES HL section.
PACING_AMENDMENTS = [
    {
        "id": "A0",
        "when": "2026-10-05, uncommitted (between a06da3e and e3bf6b6)",
        "expected_per_s": 1645,
        "tolerance": "+-3%",
        "source": "v84_fpga_top.sv header comment (7-byte frame at 115200 baud)",
        "outcome": "first --hw run FAIL on V6_emi only: measured 2877.3/s, ok=False; every other HW check PASS"
    },
    {
        "id": "A1",
        "when": "e3bf6b6, 2026-10-05 21:09:56 +0530",
        "expected_per_s": 2877.5,
        "tolerance": "+-3% (unchanged)",
        "source": "vlsi/reports/campaign_cadence.json (e2a810b, 2026-08-06): 8688 cyc/enc at 25 MHz, 4 of 7 frame bytes reach the wire",
        "outcome": "rerun PASS at 2875.9/s; tag hl. Defect: mislabelled 'board-measured'"
    },
    {
        "id": "A2",
        "when": "this commit (label only; expected value and tolerance unchanged; no rerun)",
        "expected_per_s": 2877.5,
        "tolerance": "+-3% (unchanged)",
        "source": "DERIVED from committed v84 RTL by cycle-accurate model (campaign_cadence.json, provenance 'no board run'); BOARD-VALIDATED by ILA STATUS.SAMPLE_COUNT fill-rate fit 2850.7/s, ratio 0.991, r2 0.9989 (timed_runs_validation.json G2_direct, e2a810b 2026-08-06). Method: JTAG/ILA, not UART; the v84 UART line was dead (C4/D4 swap).",
        "outcome": "label corrected. Note the A1 choice was made AFTER seeing the measured 2877.3/s; the prior artifact predates it, but the selection of which prior to use did not"
    }
]

def check(name: str, label: str, status: str, **detail) -> None:
    checks[name] = {"label": label, "status": status, **detail}
    print(f"[{status:8s}] {label:11s} {name}" + (f"  {detail.get('note', '')}" if detail.get("note") else ""))


def docker(cmd: str, timeout: int = 1800) -> subprocess.CompletedProcess:
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    return subprocess.run(["docker", "run", "--rm", "-v", f"{ROOT / 'vlsi'}:/v", "-w", "/v/hostlink",
                           IMAGE, "sh", "-c", cmd], capture_output=True, text=True,
                          timeout=timeout, env=env)


def sha256(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def git_head() -> str | None:
    r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    return r.stdout.strip() or None


def hw_checks(build: str, hw: dict | None, why_not: str) -> None:
    names = ["V6_100k_roundtrips", "V7_exactly_once", "V8_stream_no_loss",
             "V9_latency_mean_p99", "V10_block_read", "V11_raw_link_quality"]
    if hw is None or hw.get("meta", {}).get("label") != "MEASURED-HW":
        for n in names:
            check(f"{n}_{build}", "MEASURED-HW", "NOT-DONE", note=why_not)
        return
    tag = f"_{build}"
    st = hw.get("stress", {})
    want_build = build
    agg = hw.get("aggressor", {})
    ok = (hw.get("id_ok") and hw.get("build") == want_build and "fatal" not in hw
          and st.get("pairs") == N_PAIRS and st.get("data_mismatches") == 0
          and hw.get("unrecovered_errors_total") == 0
          and (build != "emi" or (agg.get("running") and agg.get("v84_pacing_ok"))))
    check("V6_100k_roundtrips" + tag, "MEASURED-HW", "PASS" if ok else "FAIL",
          note=f"build={hw.get('build')}, {st.get('pairs')} pairs, {st.get('data_mismatches')} "
               f"mismatches vs known pattern, {hw.get('unrecovered_errors_total')} unrecovered"
               + (f", AES running={agg.get('running')} ({agg.get('aes_encryptions_per_s')}/s, "
                     f"v84 RTL-derived pacing 2877.5/s (ILA-validated 2850.7/s) +-3% ok={agg.get('v84_pacing_ok')})"
                  if build == "emi" else "") + (f", FATAL {hw['fatal']}" if "fatal" in hw else ""),
          result={"stress": st, "aggressor": agg, "fatal": hw.get("fatal")})
    eo = hw.get("exactly_once", {})
    check("V7_exactly_once" + tag, "MEASURED-HW", "PASS" if eo.get("ok") else "FAIL",
          note=f"{eo.get('writes')} DOORBELL writes with the ack dropped and resent: delta "
               f"{eo.get('doorbell_delta')}, replays {eo.get('dup_hits_delta')}", result=eo)
    sm = hw.get("stream", {})
    ok = bool(sm) and sm.get("stream_lost") == 0 and sm.get("non_monotonic") == 0 \
        and sm.get("words_delivered") == sm.get("words_target")
    check("V8_stream_no_loss" + tag, "MEASURED-HW", "PASS" if ok else "FAIL",
          note=f"{sm.get('words_delivered')}/{sm.get('words_target')} words, stream_lost "
               f"{sm.get('stream_lost')}, non-monotonic {sm.get('non_monotonic')}; first-pass "
               f"stream FER {sm.get('stream_fer')} (95% upper {sm.get('stream_fer_upper95')}), "
               f"{sm.get('frames_missing_first_pass')} words recovered by "
               f"{sm.get('resend_requests')} RESENDs", result=sm)
    lat = hw.get("latency_ms", {})
    lt0, lt1 = hw["meta"].get("ftdi_latency_timer_ms"), hw["meta"].get("ftdi_latency_timer_ms_after")
    ok = bool(lat) and lat["mean"] < LAT_TARGET_MS and lat["p99"] < LAT_TARGET_MS \
        and lat.get("data_mismatches") == 0 and lt0 == 1 and lt1 == 1
    check("V9_latency_mean_p99" + tag, "MEASURED-HW", "PASS" if ok else "FAIL",
          note=f"mean {lat.get('mean')} / p50 {lat.get('p50')} / p95 {lat.get('p95')} / p99 "
               f"{lat.get('p99')} / max {lat.get('max')} ms (mean and p99 < {LAT_TARGET_MS} ms); "
               f"FTDI latency timer read from the registry: {lt0} ms before, {lt1} ms after "
               f"(must be 1)", result={**lat, "ftdi_latency_timer_ms": [lt0, lt1]})
    br = hw.get("block_read", {})
    ok = bool(br) and br.get("data_mismatches") == 0
    check("V10_block_read" + tag, "MEASURED-HW", "PASS" if ok else "FAIL",
          note=f"{br.get('payload_kB_per_s')} kB/s payload, {br.get('data_mismatches')} mismatches",
          result=br)
    rl = hw.get("raw_link", {})
    check("V11_raw_link_quality" + tag, "MEASURED-HW", "INFO" if rl else "FAIL",
          note=f"raw frame failures {rl.get('raw_frame_failures')} / "
               f"{(rl.get('request_frames') or 0) + (rl.get('response_frames_good') or 0)} frames, "
               f"rate {rl.get('raw_frame_error_rate')}, 95% upper {rl.get('raw_frame_error_rate_upper95')}, "
               f"retries {rl.get('retries')}", result=rl)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--hw", action="store_true")
    ap.add_argument("--hw-builds", default="quiet,emi")
    a = ap.parse_args()
    from core.result_store import require_clean_tree
    require_clean_tree(HL_SOURCE_PATHS, "verify_hl.py")
    REPORTS.mkdir(parents=True, exist_ok=True)
    hl_rtl = "rtl/hl_uart.sv rtl/hl_bridge.sv rtl/hl_axil_regbank.sv rtl/hl_core.sv"
    v84 = ("../rtl/security_pkg.sv ../rtl/crypto/aes_pkg.sv ../rtl/crypto/aes256_core.sv "
           "../rtl/sca_monitor/power_proxy_sensor.sv ../rtl/misc/uart_tx.sv")

    # ---- V1 elaboration ----------------------------------------------------------------
    if a.reuse and (REPORTS / "hl_cocotb_result.json").exists():
        check("V1_elaborates", "RTL-SIM", "PASS", note="reused (sim results exist)")
    else:
        r = docker(f"verilator --lint-only -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL "
                   f"--top-module hl_top {hl_rtl} rtl/hl_top.sv && "
                   f"iverilog -g2012 -s hl_top -o /tmp/x {hl_rtl} rtl/hl_top.sv && "
                   f"verilator --lint-only -Wno-fatal -I../rtl --top-module hl_emi_top "
                   f"tb/stubs/BUFG.sv {v84} {hl_rtl} rtl/hl_emi_top.sv && echo ELAB_OK")
        ok = r.returncode == 0 and "ELAB_OK" in r.stdout
        check("V1_elaborates", "RTL-SIM", "PASS" if ok else "FAIL",
              note="hl_top: verilator -Wall + iverilog; hl_emi_top: verilator lint",
              log=(r.stdout + r.stderr)[-2000:])

    # ---- V2/V3 cocotb ------------------------------------------------------------------
    res_path = REPORTS / "hl_cocotb_result.json"
    if not a.reuse:
        res_path.unlink(missing_ok=True)
        r = docker("make -C tb HL_RESULT=/v/hostlink/reports/hl_cocotb_result.json "
                   "> reports/cocotb.log 2>&1; grep -E 'TESTS=' reports/cocotb.log")
        print("   cocotb:", r.stdout.strip())
    sim = json.loads(res_path.read_text()) if res_path.exists() else {}
    r1 = sim.get("random_1000", {})
    ok = (r1.get("transactions") == 1000 and r1.get("response_crc_errors") == 0
          and r1.get("bridge_crc_err") == 0 and r1.get("data_mismatches") == 0
          and r1.get("status_errors") == 0 and r1.get("seq_echo_errors") == 0)
    check("V2_cocotb_1000_random", "RTL-SIM", "PASS" if ok else "FAIL",
          note=f"{r1.get('transactions')} txns, {r1.get('response_crc_errors')} CRC err, "
               f"{r1.get('data_mismatches')} mismatches", result=r1)
    for key, name in (("error_paths", "V3a_error_paths"),
                      ("burst_fifo", "V3b_burst_fifo16_and_overflow_status"),
                      ("exactly_once", "V3c_exactly_once_dropped_ack"),
                      ("stream_replay", "V3e_stream_replay_no_repop")):
        d = sim.get(key, {})
        check(name, "RTL-SIM", "PASS" if d and all(d.values()) else "FAIL", result=d)
    bt = sim.get("baud_tolerance", {})
    ok = bool(bt) and all(v["errors"] == 0 and v["bridge_crc_err"] == 0 for v in bt.values())
    check("V3d_baud_tolerance_pm2p5pct", "RTL-SIM", "PASS" if ok else "FAIL", result=bt)
    rs = sim.get("resync_sof", {})
    ok = bool(rs) and rs.get("cases_pass") == rs.get("cases_total") == 24 \
        and rs.get("exactly_once_every_case") and rs.get("gap_cases_first_send_clean")
    check("V3f_rtl_resync_sof_in_payload", "RTL-SIM", "PASS" if ok else "FAIL",
          note=f"{rs.get('cases_pass')}/{rs.get('cases_total')} cases: a corrupted partial frame "
               f"(1..12 bytes, SEQ and payload 0xA5) then 5 valid frames, with and without an "
               f"idle gap; DOORBELL +3 exactly in every case; back-to-back needs <= "
               f"{rs.get('back_to_back_max_rounds')} send rounds (go-back-N)",
          result={k: v for k, v in rs.items() if k != "cases"})

    # ---- V4 implementation (both builds) ------------------------------------------------
    builds: dict[str, dict] = {}
    for bname, (top, _) in BUILDS.items():
        bj, bit = HL / "build" / f"{top}_build.json", HL / "build" / f"{top}.bit"
        if not bj.exists() or not bit.exists():
            check(f"V4_impl_{bname}", "IMPL", "NOT-DONE",
                  note=f"run syn/build_hl.tcl -tclargs 12000000 {bname}")
            continue
        b = json.loads(bj.read_text())
        b["bitstream"] = str(bit.relative_to(ROOT)).replace("\\", "/")
        b["bitstream_sha256"] = sha256(bit)
        builds[bname] = b
        ok = (b["pin_uart_txd_in"] == "C4" and b["dir_uart_txd_in"] == "IN"
              and b["pin_uart_rxd_out"] == "D4" and b["dir_uart_rxd_out"] == "OUT"
              and b["pin_clk"] == "E3" and abs(b["clk_period_ns"] - 10.0) < 1e-6
              and b["wns_ns"] >= 0 and b["whs_ns"] >= 0
              and (bname != "emi" or b.get("ro_sensor_luts", 0) >= 16))
        clks = {c["name"]: c["period_ns"] for c in b.get("clocks", [])}
        b["clock_tree"] = clks
        ok = ok and clks.get("clk_100m") == 10.0 and (
            set(clks) == {"clk_100m"} if bname == "quiet" else
            set(clks) == {"clk_100m", "clk_25m"} and clks["clk_25m"] == 40.0)
        check(f"V4_impl_{bname}", "IMPL", "PASS" if ok else "FAIL",
              note=f"Vivado {b.get('vivado_version')}, WNS {b['wns_ns']} ns, WHS {b['whs_ns']} ns, "
                   f"{b.get('luts')} LUTs" + (f", {b.get('ro_sensor_luts')} RO-sensor LUTs"
                                             if bname == "emi" else "") + ", C4=IN D4=OUT",
              result=b)

    # ---- V4c the EMI aggressor, measured against v84's own routed checkpoint ----------
    cmp_p = HL / "build" / "v84_vs_hl_emi.json"
    if cmp_p.exists() and "emi" in builds and cmp_p.stat().st_mtime >= \
            (HL / "build" / "hl_emi_top_build.json").stat().st_mtime:
        c = json.loads(cmp_p.read_text())
        v, h = c["v84"], c["hl_emi"]
        same = {k: v[k] == h[k] for k in ("ro_luts", "ro_cells", "gate_cnt_ffs", "aes_clock",
                                         "sensor_clock")}
        same["clk_25m_40ns"] = v["clocks"].get("clk_25m") == h["clocks"].get("clk_25m") == 40.0
        same["aes_cores"] = v.get("aes_cores") == h.get("aes_cores") == 1
        same["aes_luts_within_2pct"] = abs(h["aes_luts"] - v["aes_luts"]) <= 0.02 * v["aes_luts"]
        check("V4c_emi_aggressor_matches_v84", "IMPL", "PASS" if all(same.values()) else "FAIL",
              note=f"RO LUTs {h['ro_luts']} vs v84 {v['ro_luts']}, gate FFs {h['gate_cnt_ffs']} "
                   f"vs {v['gate_cnt_ffs']}, AES clock {h['aes_clock']} / sensor clock "
                   f"{h['sensor_clock']} (v84 {v['aes_clock']} / {v['sensor_clock']}); bridge on "
                   f"clk_100m only; AES cores {h.get('aes_cores')} vs {v.get('aes_cores')}, AES LUTs "
                   f"{h['aes_luts']} vs {v['aes_luts']}; reference = HEAD's v84_fpga_top "
                   f"synthesized + opt_design (the netlist of v84_ila.bit, blob caa5a118)",
              result={"same": same, **c})
    else:
        check("V4c_emi_aggressor_matches_v84", "IMPL", "NOT-DONE",
              note="run syn/compare_v84.tcl after the emi build")

    # ---- V5 driver against the behavioural board -----------------------------------------
    for tag, args in (("clean", []), ("noisy", ["--p-flip", "2e-4", "--p-drop", "1e-3"])):
        out = REPORTS / f"hl_simhost_{tag}.json"
        if not a.reuse or not out.exists():
            subprocess.run([sys.executable, str(HL / "host" / "hl_selftest.py"), "--fake", *args,
                            "-n", str(N_PAIRS), "--lat-n", "2000", "--block-reps", "5",
                            "--out", str(out)], capture_output=True, text=True, timeout=3600)
        d = json.loads(out.read_text()) if out.exists() else {}
        sm = d.get("stream", {})
        ok = (d.get("data_errors_total") == 0 and d.get("unrecovered_errors_total") == 0
              and d.get("stress", {}).get("pairs") == N_PAIRS
              and d.get("exactly_once", {}).get("ok")
              and sm.get("stream_lost") == 0)
        rl = d.get("raw_link", {})
        check(f"V5_driver_100k_{tag}", "SIM-HOST", "PASS" if ok else "FAIL",
              note=(f"0 mismatches / 0 unrecovered over {N_PAIRS} pairs; exactly-once ok; "
                    f"{d.get('injected_bit_flips', 0)} flips + {d.get('injected_response_drops', 0)} "
                    f"dropped responses injected -> raw failures {rl.get('raw_frame_failures')}, "
                    f"retries {rl.get('retries')}; stream first-pass FER {sm.get('stream_fer')} "
                    f"(95% upper {sm.get('stream_fer_upper95')}), {sm.get('frames_missing_first_pass')} "
                    f"words recovered by RESEND, stream_lost {sm.get('stream_lost')}") if ok else str(d.get("fatal") or "see result"),
              result={k: d.get(k) for k in ("stress", "exactly_once", "stream", "raw_link")})

    # ---- V6-V11 hardware, per build ---------------------------------------------------
    from hl_driver import find_port, ftdi_latency_timer_ms
    port = find_port()
    want = [b for b in a.hw_builds.split(",") if b in BUILDS]
    if a.hw and set(want) != set(BUILDS):
        print(f"--hw needs both builds ({','.join(BUILDS)}); a partial run cannot PASS")
    if a.hw and port:
        for bname in want:
            top = BUILDS[bname][0]
            bit = f"build/{top}.bit"
            hw_path = REPORTS / f"hl_hw_{bname}.json"
            hw_path.unlink(missing_ok=True)
            p = subprocess.run(["cmd", "/c", VIVADO, "-mode", "batch", "-nojournal", "-nolog",
                                "-source", "syn/program_hl.tcl", "-tclargs", bit], cwd=HL,
                               capture_output=True, text=True, timeout=600)
            if "PROGRAMMED" not in p.stdout:
                check(f"V6_program_{bname}", "MEASURED-HW", "FAIL", log=p.stdout[-2000:])
                continue
            subprocess.run([sys.executable, str(HL / "host" / "hl_selftest.py"), "--port", port,
                            "-n", str(N_PAIRS), "--bitstream", bit,
                            "--bitstream-sha256", sha256(HL / bit) or "", "--out", str(hw_path)],
                           timeout=7200)
    for bname in BUILDS:
        hw_path = REPORTS / f"hl_hw_{bname}.json"
        hw = json.loads(hw_path.read_text()) if hw_path.exists() else None
        why = ("board not attached (no FT2232 channel-B COM port)" if port is None
               else f"board on {port} but not run: python verify_hl.py --hw")
        if hw and (bname not in builds or hw.get("meta", {}).get("bitstream_sha256")
                   != builds[bname]["bitstream_sha256"]):
            hw, why = None, "hardware result is for a different bitstream: re-run --hw"
        hw_checks(bname, hw, why)

    # ---- pin-swap hypothesis (ENG_NOTES) ----------------------------------------------
    hw_ids = [json.loads((REPORTS / f"hl_hw_{b}.json").read_text()).get("id_ok")
              for b in BUILDS if (REPORTS / f"hl_hw_{b}.json").exists()]
    pin_swap = ("CONFIRMED (link answers with C4=IN, D4=OUT)" if any(hw_ids) else
                "OPEN (no hardware run yet)" if not hw_ids else
                "NOT CONFIRMED (hardware run did not get an ID answer)")

    # ---- reproducibility ----------------------------------------------------------------
    lt = ftdi_latency_timer_ms(port) if port else None
    repro = {"git_head": git_head(), "vivado_path": VIVADO,
             "vivado_version": sorted({b.get("vivado_version") for b in builds.values()}),
             "bitstreams": {k: {"path": v["bitstream"], "sha256": v["bitstream_sha256"]}
                            for k, v in builds.items()},
             "baud": sorted({b.get("baud") for b in builds.values()}),
             "com_port": port, "ftdi_latency_timer_ms": lt,
             "docker_image": IMAGE}

    statuses = [c["status"] for c in checks.values()]
    hw_status = [c["status"] for c in checks.values()
                 if c["label"] == "MEASURED-HW" and c["status"] != "INFO"]
    hw_done = (a.hw and set(want) == set(BUILDS) and bool(hw_status)
               and all(s == "PASS" for s in hw_status))
    # A gate never passes without its hardware checks: no --hw (or anything NOT-DONE)
    # is INCOMPLETE, exit 2. PASS needs --hw, both builds run now, every check PASS, and
    # every hardware result tied to the current bitstream SHA-256 (else it is NOT-DONE).
    overall = ("FAIL" if "FAIL" in statuses else
               "PASS" if hw_done and "NOT-DONE" not in statuses else "INCOMPLETE")
    out = {"phase": "hl", "phase_name": "Fast host link: UART -> AXI4-Lite bridge",
           "timestamp": datetime.now(timezone.utc).isoformat(),
           "overall_status": overall,
           "overall_rule": "PASS only with --hw, both builds run in this invocation, every "
                           "check PASS and hardware results matching the current bitstream "
                           "SHA-256; otherwise INCOMPLETE (exit 2) or FAIL (exit 1)",
           "hw_status": "FAIL" if "FAIL" in hw_status else ("NOT-DONE" if "NOT-DONE" in hw_status
                                                            else "PASS"),
           "hw_rule": "PASS only if every MEASURED-HW check passes on BOTH the quiet and EMI builds",
           "pin_swap_hypothesis": pin_swap,
           "reproducibility": repro,
           "pacing_amendments": PACING_AMENDMENTS,
           "checks": checks}
    from core.result_store import write_result  # append-only: results/hl/<sha>_<utc>.json
    print(f"result: {write_result('hl', out)} (copied to verify_hl_result.json)")
    print(f"\noverall_status={out['overall_status']}  hw_status={out['hw_status']}  "
          f"pin_swap={pin_swap}")
    return {"PASS": 0, "FAIL": 1}.get(overall, 2)


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())
