#!/usr/bin/env python3
"""
fpga_v84_capture.py — Capture V8.4 UART frames from the Nexys A7-100T.

Reads 6-byte UART frames streamed by v84_fpga_top at 115200 baud:
  [0xA5, core_sel, group, pp_hi, pp_lo, 0x5A]

Writes hw_sim/fpga_sca_traces.json with four trace arrays:
  unmasked_fixed, unmasked_random, masked_fixed, masked_random

Usage:
  python vlsi/capture/fpga_v84_capture.py            # auto-detect port
  python vlsi/capture/fpga_v84_capture.py --port COM5
  python vlsi/capture/fpga_v84_capture.py --port COM5 --frames 2000

IMPORTANT:  After programming the bitstream and opening the serial port,
            press the BTNU button (M18) on the Nexys A7 to start the
            campaign.  LED[0] turns on while running; LED[2] when done.
"""
import serial
import serial.tools.list_ports
import json
import time
import argparse
import sys
from pathlib import Path

FRAME_LEN = 7          # [0xA5, core, group, pp_hi, pp_lo, ct_xor, 0x5A]
SOF       = 0xA5
EOF       = 0x5A
N_FRAMES  = 2000        # 1000 per core × 2 cores
BAUD      = 115_200
TIMEOUT_S = 120         # 2-minute capture window

ROOT = Path(__file__).resolve().parents[2]


def auto_port():
    """Return the most likely Nexys A7 COM port (FTDI/CP210x)."""
    for p in serial.tools.list_ports.comports():
        desc = (p.description or "").upper()
        if any(x in desc for x in ("FTDI", "CP210", "USB", "DIGILENT", "UART")):
            return p.device
    ports = list(serial.tools.list_ports.comports())
    if ports:
        print(f"[capture] no obvious UART device found; trying {ports[0].device}")
        return ports[0].device
    raise RuntimeError("No serial ports found. Is the Nexys A7 USB cable connected?")


def capture_frames(port: str, baud: int, n_frames: int, timeout_s: float):
    print(f"[capture] opening {port} at {baud} baud…")
    with serial.Serial(port, baud, timeout=2) as ser:
        print(f"[capture] port open. Press BTNU (M18) on the Nexys A7 to start.")
        frames = []
        buf    = bytearray()
        t0     = time.monotonic()
        last_print = t0

        while len(frames) < n_frames:
            elapsed = time.monotonic() - t0
            if elapsed > timeout_s:
                print(f"[capture] timeout after {elapsed:.0f}s")
                break

            chunk = ser.read(64)
            if chunk:
                buf.extend(chunk)

            # extract complete frames
            while len(buf) >= FRAME_LEN:
                idx = buf.find(SOF)
                if idx < 0:
                    buf.clear()
                    break
                if idx > 0:
                    buf = buf[idx:]
                if len(buf) < FRAME_LEN:
                    break
                candidate = buf[:FRAME_LEN]
                if candidate[-1] == EOF:
                    frames.append(bytes(candidate))
                buf = buf[FRAME_LEN:]

            now = time.monotonic()
            if now - last_print >= 5.0 or len(frames) % 200 == 0 and len(frames) > 0:
                print(f"  {len(frames)}/{n_frames} frames  ({elapsed:.1f}s)")
                last_print = now

    print(f"[capture] received {len(frames)} frames total")
    return frames


def parse(frames):
    counts = {"unprotected_fixed": 0, "unprotected_random": 0,
              "pt_masked_fixed":  0, "pt_masked_random":  0}
    traces = {k: [] for k in counts}
    errors = 0

    for f in frames:
        try:
            _, phase, grp, pp_hi, pp_lo, ct_xor, _ = f
            pp      = (int(pp_hi) << 8) | int(pp_lo)
            phase_s = "pt_masked"    if phase else "unprotected"
            grp_s   = "random"       if grp   else "fixed"
            key     = f"{phase_s}_{grp_s}"
            traces[key].append(pp)
        except Exception:
            errors += 1

    if errors:
        print(f"[capture] {errors} malformed frames discarded")

    for k, v in traces.items():
        print(f"  {k}: {len(v)} traces")
    return traces


def main():
    ap = argparse.ArgumentParser(
        description="Capture V8.4 UART frames from Nexys A7-100T")
    ap.add_argument("--port",   default=None,      help="Serial port (auto-detect)")
    ap.add_argument("--baud",   type=int, default=BAUD)
    ap.add_argument("--frames", type=int, default=N_FRAMES,
                    help=f"Total frames to capture (default {N_FRAMES})")
    ap.add_argument("--timeout", type=float, default=TIMEOUT_S)
    args = ap.parse_args()

    port = args.port or auto_port()
    frames = capture_frames(port, args.baud, args.frames, args.timeout)

    if len(frames) < int(args.frames * 0.8):
        print(f"ERROR: only {len(frames)} frames (< 80% of {args.frames}). "
              "Campaign may not have completed.", file=sys.stderr)
        sys.exit(1)

    traces = parse(frames)

    result = {
        "board":  "Nexys A7-50T (xc7a50t-1csg324)",
        "source": ("real silicon — on-chip power_proxy_sensor SIM_MODE=0 "
                   "(N_RO=16 inverter-ring edge counter, SENSOR_WINDOW=8 cycles)"),
        "key":    "000102030405060708090a0b0c0d0e0f"
                  "101112131415161718191a1b1c1d1e1f",
        "pt_fixed":              "00112233445566778899aabbccddeeff",
        "sensor_window_cycles":  8,
        "captures_per_enc":      1,
        "n_fixed_per_phase":     len(traces["unprotected_fixed"]),
        "n_random_per_phase":    len(traces["unprotected_random"]),
        "traces": {
            "unprotected_fixed":  traces["unprotected_fixed"],
            "unprotected_random": traces["unprotected_random"],
            "pt_masked_fixed":    traces["pt_masked_fixed"],
            "pt_masked_random":   traces["pt_masked_random"],
        },
    }

    out = ROOT / "hw_sim" / "fpga_sca_traces.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(f"[capture] saved -> {out}")
    print("Next: python vlsi/sca/v84_analysis.py")


if __name__ == "__main__":
    main()
