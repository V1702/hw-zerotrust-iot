# hostlink — fast UART → AXI4-Lite host link (Nexys A7-50T)

Replaces the ~20 s/access JTAG path. Self-contained, so a consumer project (e.g. the
SmartNIC) copies `rtl/hl_uart.sv` + `rtl/hl_bridge.sv` + `host/` and hangs its own
AXI4-Lite slaves on `hl_bridge`.

| file | what |
|---|---|
| `rtl/hl_uart.sv` | 8N1 TX/RX, fractional baud accumulator (100 MHz / 12 Mbaud = 8.33 clk/bit, exact on average) |
| `rtl/hl_bridge.sv` | deframer + CRC-8 + 16-deep command FIFO + SEQ replay cache + in-order check + AXI4-Lite master + response framer. **Wire format v3 is in its header.** |
| `rtl/hl_axil_regbank.sv` | test slave: 16 KB RAM, ID/CLK/BAUD/cycle counter/link counters/scratch/DOORBELL/BUILD/EXT |
| `rtl/hl_top.sv` | **quiet** board top: bridge + regbank only |
| `rtl/hl_emi_top.sv` | **EMI** board top: the same + v84's aggressor verbatim (25 MHz AES-256, 16-RO sensor gated 24 cycles per encryption, v84's 115200-baud pacing; looped forever). `syn/compare_v84.tcl` synthesizes HEAD's v84_fpga_top and measures both (check V4c) |
| `constraints/hl_nexys_a7.xdc` (+ `hl_emi.xdc`) | **C4 = host→FPGA, D4 = FPGA→host**, E3 100 MHz |
| `host/hl_driver.py` | `HostLink`: `read_reg`, `write_reg`, `read_block`, `stream_in`, `transact_many`, `sync` |
| `host/hl_selftest.py` | 100k known-pattern pairs, exactly-once, stream, latency, block throughput, raw link quality (`--fake` = no board) |
| `tb/` | cocotb (iverilog) — run in `ztiot-vlsi:v9` |
| `syn/build_hl.tcl`, `syn/program_hl.tcl` | Vivado non-project build (`quiet` or `emi`) / JTAG program |

## Delivery guarantees (wire format v3, 13-byte frames)
- **Every request carries an 8-bit SEQ; every response echoes it.** The host matches by SEQ.
- **Exactly-once.** The bridge caches the last 16 responses by SEQ. A resent SEQ is
  *replayed*, not re-executed, so a lost acknowledgement + retry cannot fire a
  side-effect register (doorbell, FIFO push, AES start, zeroize) twice.
- **In order.** A new SEQ executes only if it is the next one; otherwise `0xE8`, not
  executed. Without this, a READ pipelined behind a corrupted WRITE returned stale data
  (found by the known-pattern check in SIM-HOST, 48 mismatches in 20k pairs at 2e-4 flips).
  The host resends from the first unanswered SEQ (go-back-N). `SYNC` (op 0x05) resets the
  SEQ space; the driver sends it on open and after any abandoned transaction.
- **Nothing silent.** CRC/framing faults (`0xE1`/`0xE2`), FIFO overflow (`0xE6`, the 17th
  queued frame), out-of-order (`0xE8`) and duplicate bursts (`0xE7`) are all answered.
- A burst is not replayable: the driver resumes a block read from the first missing word
  as a new request.
- **Streams are replayable (v3).** A BURST_FIXED (FIFO pop) response carries its word index,
  and the bridge keeps the popped words of the last BURST_FIXED (<= 256) in a buffer.
  `stream_in` re-fetches lost words with `RESEND` (op 0x06) from that buffer, so a FIFO is
  never popped twice and nothing is lost; only an unrecoverable word counts in
  `stats["stream_lost"]`. Chosen because R3 streams per-round sensor samples through it.

## Run
```
python verify_hl.py            # sim + both builds + driver; INCOMPLETE (exit 2) without --hw
python verify_hl.py --hw       # board attached: programs quiet then EMI, 100k round trips on each
cd vlsi/hostlink && F:\2026.1\Vivado\bin\vivado.bat -mode batch -source syn/build_hl.tcl -tclargs 12000000 quiet|emi
```
`overall_status` is PASS only from `--hw` with **both** builds run in that invocation and
passing, each result tied to the current bitstream SHA-256: 0 unrecovered, 0 mismatches
against the known pattern, exactly-once DOORBELL, `stream_lost == 0`, mean and p99 latency
< 5 ms with the FTDI latency timer read as 1 ms (before and after), and on the EMI build the
aggressor at v84's pacing (2877.5 enc/s ±3 %, derived from v84's RTL and validated on the board by an ILA fill-rate fit of 2850.7/s in Aug 2026; v84 drops 3 of its 7 UART bytes). Raw frame failures, retries, the raw error rate and the stream
FER (each with a 95 % upper bound) and p50/p95/p99/max latency are reported per build.

## Before the first hardware run
1. **FTDI latency timer → 1 ms** (Device Manager → the channel-B COM port → Port Settings →
   Advanced). At the 16 ms default every single access waits ~16 ms and the < 5 ms target
   cannot be met. The value is read from the registry and recorded in the result.
2. Dead link: check the bitstream (`REG_BUILD`: 0 quiet, 1 EMI) and the pins (C4/D4 as above;
   every older XDC in this repo has them swapped — CONFIRMED on hardware, see ENG_NOTES). Then
   lower the baud (`-tclargs 3000000 quiet` + `--baud 3000000`).
3. CRC errors: `REG_CRC_ERR`/`REG_FRAME_ERR`/`REG_FIFO_OVF` (0x0001_0010..18) say which
   direction is failing; LD2 lights on any of them. On the EMI build LD3 blinks while AES runs.
