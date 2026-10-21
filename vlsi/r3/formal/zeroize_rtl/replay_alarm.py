"""Replay the RTL-SIM ALARM input sequence in the FORMAL model (inside ztiot-vlsi:v9-r3).

The model is elaborated with the exact sby model script of the pdr proof (read_verilog -formal
kz.v; prep -top kz_top; async2sync; hierarchy -smtcheck), so every assume/assert/cover cell the
proof sees is present. Yosys `sim` evaluates all of them on every cycle and logs any
"Assumption ... failed" / "Assert ... failed" / "Cover ... reached".
Tier: RTL-SIM witness replayed in the formal model. NOT a solver-found cover.

usage: python3 replay_alarm.py <kz.v> <stim.json> <outdir> [--flip-reset]
--flip-reset is the negative control: rst_n=1 at step 0 must trip the initial assume.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

PERIOD, HALF = 40, 20                      # matches test_kz.py: rise at 40k, sample/drive at 40k+20
WIDTH = {"x_verdict_code": 8, "response": 24}


def write_vcd(inputs: list[dict], path: Path) -> None:
    names = ["clk"] + list(inputs[0])
    ids = {n: chr(33 + i) for i, n in enumerate(names)}
    out = ["$timescale 1ns $end", "$scope module kz_top $end"]
    out += [f"$var wire {WIDTH.get(n, 1)} {ids[n]} {n} $end" for n in names]
    out += ["$upscope $end", "$enddefinitions $end"]

    def val(n, v):
        w = WIDTH.get(n, 1)
        return f"{v}{ids[n]}" if w == 1 else f"b{v:0{w}b} {ids[n]}"
    # trace[k] holds the inputs in force at the rise before sample k: set them at the fall before
    for k, ins in enumerate(inputs):
        t_set = 0 if k == 0 else PERIOD * k - HALF
        out.append(f"#{t_set}")
        if k == 0:
            out.append(val("clk", 1))
        else:
            out.append(val("clk", 0))
        out += [val(n, v) for n, v in ins.items()]
        out.append(f"#{PERIOD * k}" if k else "")
        if k:
            out.append(val("clk", 1))
    out.append(f"#{PERIOD * len(inputs) - HALF}")
    out.append(val("clk", 0))
    path.write_text("\n".join(x for x in out if x) + "\n")


def read_signal(vcd: Path, name: str) -> list[tuple[int, int | None]]:
    """(time, value) changes of `name` in the kz_top scope only (not u_fsm.*); X -> None."""
    sid, t, ch, scope = None, 0, [], []
    for ln in vcd.read_text().splitlines():
        if ln.startswith("$scope"):
            scope.append(ln.split()[2])
        elif ln.startswith("$upscope"):
            scope.pop()
        m = re.match(r"\$var \S+ \d+ (\S+) (\S+)", ln)
        if m and sid is None and m.group(2) == name and scope == ["kz_top"]:
            sid = m.group(1)
        elif ln.startswith("#"):
            t = int(ln[1:])
        elif sid and ln.startswith("b") and ln.split()[-1] == sid:
            b = ln.split()[0][1:]
            ch.append((t, None if "x" in b else int(b, 2)))
        elif sid and ln[:1] in "01x" and ln[1:] == sid:
            ch.append((t, None if ln[0] == "x" else int(ln[0])))
    return ch


def x_after(vcd: Path, t0: int) -> list[str]:
    """Every signal (any scope) that carries an X at or after t0: an X is never a match."""
    ids, t, bad = {}, 0, set()
    for ln in vcd.read_text().splitlines():
        m = re.match(r"\$var \S+ \d+ (\S+) (\S+)", ln)
        if m:
            ids.setdefault(m.group(1), m.group(2))
        elif ln.startswith("#"):
            t = int(ln[1:])
        elif t >= t0 and "x" in ln.split()[0] and not ln.startswith("$"):
            bad.add(ids.get(ln.split()[-1] if ln.startswith("b") else ln[1:], "?"))
    return sorted(bad)


def sample(ch, t: int):
    v = None
    for tt, vv in ch:
        if tt > t:
            break
        v = vv
    return v


def main() -> int:
    kzv, stim_p, outd = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    flip = "--flip-reset" in sys.argv
    outd.mkdir(parents=True, exist_ok=True)
    stim = json.loads(stim_p.read_text())
    inputs = [dict(i) for i in stim["inputs"]]
    if flip:
        inputs[0]["rst_n"] = 1
    write_vcd(inputs, outd / "stim.vcd")
    ys = (f"read_verilog -formal {kzv}; prep -top kz_top; async2sync; hierarchy -smtcheck; "
          f"sim -r {outd / 'stim.vcd'} -scope kz_top -vcd {outd / 'replay.vcd'}")
    p = subprocess.run(["yosys", "-p", ys], capture_output=True, text=True)
    (outd / "yosys_sim.log").write_text(p.stdout + p.stderr)
    log = p.stdout + p.stderr
    st = read_signal(outd / "replay.vcd", "state")
    # t=40k+19: before step k+1's inputs land at 40k+20 (cocotb reads before it drives)
    states = [sample(st, PERIOD * k + HALF - 1) for k in range(len(inputs))]
    alarm = next((k for k, s in enumerate(states) if s == 6), None)
    mism = [k for k, (a, b) in enumerate(zip(states, stim["state"])) if a != b]
    # Yosys 0.33 sim never drives $initstate high, so it cannot fire an `initial assume`
    # (probed: a plain assume fails, the initial one never does). So this is NOT a check by the
    # model's assume cell: it checks (1) the model still contains exactly the one expected
    # initial assume, as one $assume cell gated by one $initstate, and (2) the replayed
    # stimulus satisfies it at step 0.
    init_asm = re.findall(r"initial assume \((.*?)\)\s*;", kzv.read_text())
    cells = {c: int(n) for c, n in re.findall(r"\$(assume|initstate|assert|cover)\s+(\d+)", log)}
    structure_ok = init_asm == ["!rst_n"] and cells.get("assume") == 1 and cells.get("initstate") == 1
    v0 = sample(read_signal(outd / "replay.vcd", "rst_n"), 0)   # step-k inputs hold at t=40k
    stim_violations = [] if v0 == 0 else [f"stimulus violates initial assume (!rst_n) at step 0 (rst_n={v0})"]
    xs = x_after(outd / "replay.vcd", 2 * PERIOD)               # after reset is released
    res = {"tier": "RTL-SIM witness replayed in the formal model (NOT a solver-found cover)",
           "model": "exact sby model script: read_verilog -formal kz.v; prep -top kz_top; "
                    "async2sync; hierarchy -smtcheck", "kz_v": str(kzv), "flip_reset": flip,
           "yosys_rc": p.returncode, "cycles": len(inputs),
           "alarm_reached_at_step": alarm, "rtl_sim_alarm_entry_step": stim["alarm_entry_step"],
           "initial_assumes_in_model": init_asm, "formal_cells": cells,
           "initial_assume_structure_ok": structure_ok,
           "stimulus_initial_assume_violations": stim_violations,
           "assume_failures": re.findall(r"Assumption .*? failed", log),
           "x_signals_after_reset": xs,
           "assert_failures": re.findall(r"Assert(?:ion)? .*? failed", log),
           "cover_reached_msgs": len(re.findall(r"Cover .*? reached", log)),
           "state_mismatch_vs_rtl_sim": len(mism), "first_mismatch_step": mism[0] if mism else None}
    (outd / "replay.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
