#!/usr/bin/env python3
"""
uart_probe.py — low-level UART diagnostic for V8.4 bring-up.

Listens on a COM port and reports RAW bytes received (count + hex sample),
trying several baud rates.  This distinguishes:
  - 0 raw bytes            -> wrong TX pin / electrical / not transmitting
  - garbled bytes @115200  -> baud/clock mismatch (try other bauds here)
  - clean 0xA5..0x5A frames -> link OK

Usage:
  python vlsi/capture/uart_probe.py --port COM3 --secs 8
  python vlsi/capture/uart_probe.py --port COM3 --secs 8 --baud 115200

Re-trigger the board between runs: press CPU-RESET (red, C12) then BTNU (M18).
"""
import serial
import time
import argparse

# Bauds to sweep if --baud not given. If the FPGA clock is off by an integer
# factor, the true byte rate shows up clean at one of these.
SWEEP = [115200, 57600, 230400, 9600, 460800, 28800, 38400]


def probe(port, baud, secs):
    try:
        ser = serial.Serial(port, baud, timeout=0.3)
    except Exception as e:
        print(f"  [baud {baud}] open FAILED: {e}")
        return 0, b""
    raw = bytearray()
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        chunk = ser.read(256)
        if chunk:
            raw.extend(chunk)
    ser.close()
    return len(raw), bytes(raw)


def report(baud, n, raw):
    print(f"  [baud {baud:>6}] {n} raw bytes")
    if n:
        sample = raw[:48]
        print(f"            hex: {sample.hex(' ')}")
        # count occurrences of the frame markers
        a5 = raw.count(0xA5)
        x5a = raw.count(0x5A)
        print(f"            0xA5(SOF)={a5}  0x5A(EOF)={x5a}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM3")
    ap.add_argument("--secs", type=float, default=8.0)
    ap.add_argument("--baud", type=int, default=None,
                    help="single baud; omit to sweep common bauds")
    args = ap.parse_args()

    if args.baud:
        print(f"Probing {args.port} @ {args.baud} for {args.secs}s …")
        print("  (press CPU-RESET then BTNU on the board now)")
        n, raw = probe(args.port, args.baud, args.secs)
        report(args.baud, n, raw)
    else:
        print(f"Sweeping bauds on {args.port}, {args.secs}s each.")
        print("Press CPU-RESET then BTNU at the START of EACH line below:\n")
        for b in SWEEP:
            input(f"  >> press CPU-RESET then BTNU, then ENTER to probe @ {b} … ")
            n, raw = probe(args.port, b, args.secs)
            report(b, n, raw)


if __name__ == "__main__":
    main()
