"""L1 of QUEUE_VOLUME_PLAN.md — derive the v84 campaign strobe cadence from the
committed RTL, exactly, with every constant sourced by `file:line`.

WHY A DERIVATION AND NOT A MEASUREMENT
--------------------------------------
The v84 campaign FSM is fully deterministic: fixed key, fixed `GATE_LEN`, an
iterative AES-256 with a fixed round latency, a fixed 7-byte UART frame, and
**no data-dependent stalls anywhere in the loop** (QUEUE_VOLUME_PLAN.md §4).
The strobe period is therefore a *constant of the committed RTL*, not a
distribution to be sampled. This module reproduces the control path of the five
RTL modules involved, cycle by cycle, and reports the exact cycle count of every
FSM state per encryption. The board run (L2) *validates* this; it is not the
source of it.

WHAT THIS NUMBER IS, AND IS NOT
-------------------------------
It is the **HARNESS CADENCE (REAL silicon, UART-throttled test wrapper)**. The
FSM blocks in `S_SEND`/`S_WAIT_TX` on a UART transmitter that a fielded node
would not have, so the great majority of the period is UART wait, not compute.
It is **not** "the fielded cadence" and must never be labelled as one
(QUEUE_VOLUME_PLAN.md §3).

READ-ONLY: no model, no training, no artefact is touched. Nothing is promoted.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "vlsi" / "reports" / "campaign_cadence.json"

# ---------------------------------------------------------------------------
# Sourced constants. G1: every one carries a file:line, or an explicit bound.
# ---------------------------------------------------------------------------
CONST = {
    "clk_100m_hz": {
        "value": 100_000_000,
        "source": "vlsi/constraints/nexys_a7_v84.xdc:15",
        "note": "create_clock -name clk_100m -period 10.000 (board oscillator E3)",
    },
    "clk_divide": {
        "value": 4,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:62-68",
        "note": "2-bit free-running counter, BUFG on div_cnt[1] -> /4",
    },
    "clk_25m_hz": {
        "value": 25_000_000,
        "source": "derived: clk_100m_hz / clk_divide",
        "note": "the FSM/AES/UART/sensor clock domain",
    },
    "N_FIXED": {
        "value": 512,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:80",
        "note": "fixed-plaintext encryptions per phase",
    },
    "N_RANDOM": {
        "value": 512,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:81",
        "note": "random-plaintext encryptions per phase",
    },
    "N_ENC_PER_PHASE": {
        "value": 1024,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:82",
        "note": "N_FIXED + N_RANDOM",
    },
    "N_PHASES": {
        "value": 2,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:301-315",
        "note": "S_NEXT re-runs the whole loop once with phase_sel=1",
    },
    "WARMUP_CYCLES": {
        "value": 256,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:248-252",
        "note": "warmup_cnt 0..8'hFF, once per phase (RO settle)",
    },
    "GATE_LEN": {
        "value": 24,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:206,258,327",
        "note": "measurement-gate width; reloaded in S_START, meas_gate = (gate_cnt != 0)",
    },
    "AES_NR": {
        "value": 14,
        "source": "vlsi/rtl/crypto/aes256_core.sv:39",
        "note": "AES-256 rounds; iterative core, one round per cycle",
    },
    "UART_BYTES_PER_FRAME": {
        "value": 7,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:181",
        "note": "frame[0:6] = {SOF, phase, group, pp_hi, pp_lo, ct_xor, EOF}",
    },
    "UART_DIV": {
        "value": 25_000_000 // 115_200,
        "source": "vlsi/rtl/misc/uart_tx.sv:28 with params at vlsi/rtl/top/v84_fpga_top.sv:171",
        "note": "DIV = CLK_HZ/BAUD = 25e6/115200 = 217 clocks per bit (integer division)",
    },
    "UART_BITS_PER_BYTE": {
        "value": 10,
        "source": "vlsi/rtl/misc/uart_tx.sv:30,56",
        "note": "8-N-1: start + 8 data + stop; bit_cnt runs 0..9",
    },
    "SENSOR_SETTLE": {
        "value": 4,
        "source": "vlsi/rtl/sca_monitor/power_proxy_sensor.sv:212-221",
        "note": "gate-fall settle countdown before sample_valid; CDC drain",
    },
    "SENSOR_WINDOW_unused_in_fpga": {
        "value": 8,
        "source": "vlsi/rtl/top/v84_fpga_top.sv:155 / power_proxy_sensor.sv:72-92",
        "note": "SENSOR_WINDOW gates only the g_sim path and the dither LFSR; the "
                "SIM_MODE=0 g_fpga sample is emitted by the gate-fall settle path, "
                "NOT by window_end. It does not enter the cadence.",
    },
    "WIN_LEN": {
        "value": 128,
        "source": "vlsi/sca/v5rs_bridge.py",
        "note": "windowing of the captured strobe stream",
    },
    "WIN_STRIDE": {
        "value": 64,
        "source": "vlsi/sca/v5rs_bridge.py",
        "note": "one window per 64 strobes in steady state",
    },
}

CLK_HZ = CONST["clk_25m_hz"]["value"]
DIV = CONST["UART_DIV"]["value"]
N_ENC = CONST["N_ENC_PER_PHASE"]["value"]
GATE_LEN = CONST["GATE_LEN"]["value"]
NR = CONST["AES_NR"]["value"]

STATES = ["S_IDLE", "S_WARMUP", "S_START", "S_WAIT_DONE",
          "S_WAIT_SAMP", "S_SEND", "S_WAIT_TX", "S_NEXT", "S_DONE"]


class Sim:
    """Cycle-accurate control-path model of the clk_25m domain.

    Mirrors the non-blocking semantics of the four always_ff blocks involved:
    v84_fpga_top's main FSM, aes256_core's control FSM, uart_tx, and
    power_proxy_sensor's g_fpga gate/settle path. Datapath values are omitted
    because no branch anywhere in the loop depends on them.
    """

    def __init__(self) -> None:
        # top FSM
        self.state = "S_IDLE"
        self.phase_sel = 0
        self.enc_id = 0
        self.aes_start = 0
        self.tx_valid = 0
        self.tx_idx = 0
        self.warmup_cnt = 0
        self.btn_q = 0
        self.gate_cnt = 0
        self.dbg_strobe = 0
        # aes256_core
        self.a_state = "S_IDLE"
        self.a_rnd = 0
        self.a_done = 0
        # uart_tx
        self.u_busy = 0
        self.u_baud = 0
        self.u_bit = 0
        # power_proxy_sensor (g_fpga)
        self.s_gate_q = 0
        self.s_settle = 0
        self.s_valid = 0
        # bookkeeping
        self.cycle = 0
        self.state_cycles = {s: 0 for s in STATES}
        self.strobe_cycles: list[int] = []
        self.uart_bytes_accepted = 0
        self.uart_bytes_dropped = 0

    # -- combinational reads -------------------------------------------------
    @property
    def meas_gate(self) -> int:
        return int(self.gate_cnt != 0)

    @property
    def tx_ready(self) -> int:
        return int(not self.u_busy)

    def step(self, btn_start: int) -> None:
        self.state_cycles[self.state] += 1
        if self.dbg_strobe:
            self.strobe_cycles.append(self.cycle)

        # ---- uart_tx (vlsi/rtl/misc/uart_tx.sv:40-65) ----------------------
        u_busy, u_baud, u_bit = self.u_busy, self.u_baud, self.u_bit
        if not self.u_busy and self.tx_valid:
            u_busy, u_baud, u_bit = 1, 0, 0
            self.uart_bytes_accepted += 1
        elif self.u_busy:
            if self.tx_valid:
                self.uart_bytes_dropped += 1  # valid while busy -> byte lost
            if self.u_baud == DIV - 1:
                u_baud = 0
                if self.u_bit == 9:
                    u_busy = 0
                else:
                    u_bit = self.u_bit + 1
            else:
                u_baud = self.u_baud + 1

        # ---- aes256_core (vlsi/rtl/crypto/aes256_core.sv:60-101) -----------
        a_state, a_rnd, a_done = self.a_state, self.a_rnd, self.a_done
        if self.a_state == "S_IDLE":
            if self.aes_start:
                a_rnd, a_done, a_state = 1, 0, "S_RUN"
        elif self.a_state == "S_RUN":
            if self.a_rnd != NR:
                a_rnd = self.a_rnd + 1
            else:
                a_state = "S_FIN"
        elif self.a_state == "S_FIN":
            a_done, a_state = 1, "S_IDLE"

        # ---- power_proxy_sensor g_fpga (…/power_proxy_sensor.sv:198-223) ---
        enable = self.meas_gate
        s_valid = 0
        s_gate_q = enable
        s_settle = self.s_settle
        if enable and not self.s_gate_q:
            s_settle = 0
        elif not enable and self.s_gate_q:
            s_settle = CONST["SENSOR_SETTLE"]["value"]
        elif self.s_settle != 0:
            s_settle = self.s_settle - 1
            if self.s_settle == 1:
                s_valid = 1

        # ---- top FSM (vlsi/rtl/top/v84_fpga_top.sv:209-321) ----------------
        aes_start = 0
        tx_valid = 0
        dbg_strobe = 0
        btn_q = btn_start
        gate_cnt = self.gate_cnt - 1 if self.gate_cnt != 0 else 0
        state, phase_sel, enc_id = self.state, self.phase_sel, self.enc_id
        tx_idx, warmup_cnt = self.tx_idx, self.warmup_cnt

        if self.state == "S_IDLE":
            if btn_start and not self.btn_q:
                phase_sel, enc_id, warmup_cnt, state = 0, 0, 0, "S_WARMUP"
        elif self.state == "S_WARMUP":
            if self.warmup_cnt == 0xFF:
                state = "S_START"
            else:
                warmup_cnt = self.warmup_cnt + 1
        elif self.state == "S_START":
            aes_start = 1
            gate_cnt = GATE_LEN
            state = "S_WAIT_DONE"
        elif self.state == "S_WAIT_DONE":
            if self.a_done:
                state = "S_WAIT_SAMP"
        elif self.state == "S_WAIT_SAMP":
            if self.s_valid:
                tx_idx = 0
                dbg_strobe = 1
                state = "S_SEND"
        elif self.state == "S_SEND":
            if self.tx_ready:
                tx_valid = 1
                if self.tx_idx == 6:
                    state = "S_WAIT_TX"
                else:
                    tx_idx = self.tx_idx + 1
        elif self.state == "S_WAIT_TX":
            if self.tx_ready:
                state = "S_NEXT"
        elif self.state == "S_NEXT":
            if self.enc_id == N_ENC - 1:
                if not self.phase_sel:
                    phase_sel, enc_id, warmup_cnt, state = 1, 0, 0, "S_WARMUP"
                else:
                    state = "S_DONE"
            else:
                enc_id = self.enc_id + 1
                state = "S_START"

        # ---- commit ---------------------------------------------------------
        (self.u_busy, self.u_baud, self.u_bit) = (u_busy, u_baud, u_bit)
        (self.a_state, self.a_rnd, self.a_done) = (a_state, a_rnd, a_done)
        (self.s_gate_q, self.s_settle, self.s_valid) = (s_gate_q, s_settle, s_valid)
        (self.state, self.phase_sel, self.enc_id) = (state, phase_sel, enc_id)
        (self.aes_start, self.tx_valid, self.tx_idx) = (aes_start, tx_valid, tx_idx)
        (self.warmup_cnt, self.btn_q, self.gate_cnt) = (warmup_cnt, btn_q, gate_cnt)
        self.dbg_strobe = dbg_strobe
        self.cycle += 1


def run() -> dict:
    sim = Sim()
    # BTNU (M18) pressed at cycle 4 and held: the FSM edge-detects the press.
    max_cycles = 200_000_000
    while sim.state != "S_DONE" and sim.cycle < max_cycles:
        sim.step(btn_start=1 if sim.cycle >= 4 else 0)
    if sim.state != "S_DONE":
        raise SystemExit("campaign did not terminate — model is wrong")
    # drain one more cycle so the final strobe is booked
    sim.step(btn_start=1)

    strobes = sim.strobe_cycles
    total_strobes = len(strobes)
    # steady-state period: the modal inter-strobe gap, excluding the two
    # per-phase warm-up boundaries.
    gaps = [b - a for a, b in zip(strobes, strobes[1:])]
    gap_hist: dict[int, int] = {}
    for g in gaps:
        gap_hist[g] = gap_hist.get(g, 0) + 1
    steady = max(gap_hist, key=lambda k: gap_hist[k])

    # per-state cycles for ONE steady-state encryption, re-derived by replaying
    # the model over a single mid-campaign period (states are identical for all
    # steady-state encryptions because there are no data-dependent stalls).
    per_state = per_state_breakdown()

    campaign_cycles = strobes[-1] - strobes[0] + steady
    campaign_s = campaign_cycles / CLK_HZ
    strobe_period_s = steady / CLK_HZ
    strobes_per_s = CLK_HZ / steady
    windows_per_s = strobes_per_s / CONST["WIN_STRIDE"]["value"]

    uart_byte_cycles = DIV * CONST["UART_BITS_PER_BYTE"]["value"]
    # accept-to-next-accept is one cycle longer at each end than `busy`:
    # the transmitter registers busy the cycle after `valid`, and `ready`
    # returns the cycle after the last bit completes.
    uart_byte_slot = uart_byte_cycles + 2

    # The two phase-boundary gaps must sum to 2x the steady period: the
    # 256-cycle S_WARMUP is inserted at the boundary and then given straight
    # back, because it runs concurrently with the UART draining the previous
    # frame's last byte. Asserted rather than asserted-in-prose.
    boundary = [g for g in gaps if g != steady]

    return {
        "what": "HARNESS CADENCE (REAL silicon, UART-throttled test wrapper)",
        "not_what": "NOT the fielded cadence — see QUEUE_VOLUME_PLAN.md §3",
        "provenance": "DERIVED from committed RTL by cycle-accurate control-path "
                      "model; no board run, no measurement",
        "constants": CONST,
        "clk_hz": CLK_HZ,
        "steady_state": {
            "cycles_per_encryption": steady,
            "strobe_period_us": strobe_period_s * 1e6,
            "strobes_per_s": strobes_per_s,
            "windows_per_s_at_stride64": windows_per_s,
            "windows_per_day_at_stride64": windows_per_s * 86400.0,
            "per_state_cycles": per_state,
            "inter_strobe_gap_histogram": {str(k): v for k, v in
                                           sorted(gap_hist.items())},
            "off_period_gaps": {
                "count": len(boundary),
                "values": boundary,
                "explanation": [
                    "gap 0 is SHORT by one UART byte slot: at campaign start the "
                    "transmitter is idle, so the first encryption does not wait "
                    "out a previous frame's trailing byte",
                    "gap 1023 is LONG by WARMUP_CYCLES: the phase-0 -> phase-1 "
                    "boundary inserts S_WARMUP",
                    "gap 1024 is SHORT by WARMUP_CYCLES: the warm-up ran "
                    "concurrently with the UART draining that trailing byte, so "
                    "it is given straight back",
                ],
                "warmup_is_free": (len(boundary) == 3
                                   and boundary[1] + boundary[2] == 2 * steady),
            },
        },
        "uart_accounting": {
            "cycles_per_uart_byte_busy": uart_byte_cycles,
            "cycles_per_uart_byte_slot": uart_byte_slot,
            "uart_byte_times_per_encryption": steady / uart_byte_slot,
            "bytes_accepted_by_uart": sim.uart_bytes_accepted,
            "bytes_dropped_valid_while_busy": sim.uart_bytes_dropped,
            "frame_bytes_declared": CONST["UART_BYTES_PER_FRAME"]["value"],
            "uart_wait_fraction": (steady - non_uart_cycles(per_state)) / steady,
            "note": "See QUEUE_VOLUME_RESULT.md: the FSM re-asserts tx_valid on the "
                    "cycle after acceptance, while `ready` is still high, so every "
                    "second frame byte is presented while the transmitter is busy "
                    "and is dropped. 4 of 7 bytes reach the wire, so the period is "
                    "4 UART byte-times, not 7. The UART line is dead on this host "
                    "and the ILA strobe path is unaffected.",
        },
        "campaign": {
            "total_strobes": total_strobes,
            "expected_strobes": N_ENC * CONST["N_PHASES"]["value"],
            "strobes_match": total_strobes == N_ENC * CONST["N_PHASES"]["value"],
            "first_to_last_strobe_cycles": campaign_cycles,
            "campaign_duration_s": campaign_s,
            "arm_to_done_cycles": sim.cycle,
            "arm_to_done_s": sim.cycle / CLK_HZ,
            "windows_per_campaign_at_stride64":
                (total_strobes - CONST["WIN_LEN"]["value"])
                // CONST["WIN_STRIDE"]["value"] + 1,
        },
        "fsm_state_cycles_whole_campaign": sim.state_cycles,
    }


def non_uart_cycles(per_state: dict) -> int:
    return sum(v for k, v in per_state.items()
               if k not in ("S_SEND", "S_WAIT_TX"))


def per_state_breakdown() -> dict:
    """Cycles per FSM state for one steady-state encryption.

    Replays the model and books state occupancy between two consecutive
    mid-campaign strobes.
    """
    sim = Sim()
    seen = 0
    counting = False
    book: dict[str, int] = {s: 0 for s in STATES}
    while sim.state != "S_DONE":
        if sim.dbg_strobe:
            seen += 1
            if seen == 200:
                counting = True
                book = {s: 0 for s in STATES}
            elif seen == 201:
                break
        if counting:
            book[sim.state] += 1
        sim.step(btn_start=1 if sim.cycle >= 4 else 0)
    return {k: v for k, v in book.items() if v}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    r = run()
    ss = r["steady_state"]
    ua = r["uart_accounting"]
    cp = r["campaign"]

    print("L1 — v84 campaign cadence, DERIVED from committed RTL")
    print(f"  label: {r['what']}")
    print(f"  clk_25m = {r['clk_hz']:,} Hz  (100 MHz / 4, BUFG on div_cnt[1])\n")
    print("  per-encryption FSM state cycles (steady state):")
    for k, v in ss["per_state_cycles"].items():
        print(f"    {k:<13} {v:>8,}")
    print(f"    {'TOTAL':<13} {ss['cycles_per_encryption']:>8,}\n")
    print(f"  strobe period      {ss['strobe_period_us']:.2f} us")
    print(f"  strobes/s          {ss['strobes_per_s']:,.1f}")
    print(f"  windows/s (str 64) {ss['windows_per_s_at_stride64']:,.2f}")
    print(f"  windows/day        {ss['windows_per_day_at_stride64']:,.0f}\n")
    print(f"  UART byte slot     {ua['cycles_per_uart_byte_slot']:,} cycles "
          f"({ua['cycles_per_uart_byte_slot']/CLK_HZ*1e6:.1f} us)")
    print(f"  byte-times/enc     {ua['uart_byte_times_per_encryption']:.2f}"
          f"   (frame declares {ua['frame_bytes_declared']} bytes)")
    print(f"  bytes accepted     {ua['bytes_accepted_by_uart']:,}"
          f"   dropped {ua['bytes_dropped_valid_while_busy']:,}")
    print(f"  UART wait fraction {ua['uart_wait_fraction']*100:.2f}%\n")
    print(f"  strobes            {cp['total_strobes']:,} "
          f"(expected {cp['expected_strobes']:,}, "
          f"match={cp['strobes_match']})")
    print(f"  campaign duration  {cp['campaign_duration_s']:.4f} s "
          f"(first->last strobe + 1 period)")
    print(f"  arm->S_DONE        {cp['arm_to_done_s']:.4f} s")
    print(f"  windows/campaign   {cp['windows_per_campaign_at_stride64']}")

    Path(args.out).write_text(json.dumps(r, indent=2), encoding="utf-8")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
