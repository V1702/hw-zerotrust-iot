#!/usr/bin/env python3
"""
ila_csv_to_json.py — convert the Vivado ILA capture CSV into
hw_sim/fpga_sca_traces.json (same schema the TVLA analysis expects).

The ILA captured one qualified sample per AES encryption over JTAG:
  dbg_sample (power-proxy reading), dbg_phase (0=unprotected,1=pt-masked),
  dbg_group  (0=fixed PT, 1=random PT), dbg_ctxor, dbg_strobe(=1).

Usage:
  python vlsi/capture/ila_csv_to_json.py [vlsi/reports/v84_ila_capture.csv]
"""
import sys
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CSV_DEFAULT = ROOT / "vlsi" / "reports" / "v84_ila_capture.csv"


def find_header_and_rows(path):
    """Vivado prepends comment/metadata lines; find the row that names the probes."""
    text = Path(path).read_text().splitlines()
    header_idx = None
    for i, line in enumerate(text):
        low = line.lower()
        if "dbg_sample" in low and "dbg_phase" in low:
            header_idx = i
            break
    if header_idx is None:
        raise SystemExit(f"ERROR: no probe header found in {path}")
    reader = csv.reader(text[header_idx:])
    rows = list(reader)
    header = [h.strip() for h in rows[0]]
    return header, rows[1:]


def col(header, name):
    for i, h in enumerate(header):
        if h.strip().lower() == name:
            return i
    # tolerate names like "dbg_sample[15:0]"
    for i, h in enumerate(header):
        if h.strip().lower().startswith(name):
            return i
    raise SystemExit(f"ERROR: column '{name}' not found in {header}")


def parse_int(s):
    s = s.strip()
    if s == "":
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return int(s, 16)   # fallback if a hex radix slipped through
    except ValueError:
        return None          # non-numeric (e.g. the "Radix - UNSIGNED" line)


def main():
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else CSV_DEFAULT
    header, rows = find_header_and_rows(csv_path)
    i_s = col(header, "dbg_sample")
    i_p = col(header, "dbg_phase")
    i_g = col(header, "dbg_group")
    try:
        i_str = col(header, "dbg_strobe")
    except SystemExit:
        i_str = None

    traces = {"unprotected_fixed": [], "unprotected_random": [],
              "pt_masked_fixed": [],  "pt_masked_random": []}
    n = 0
    for r in rows:
        if not r or len(r) <= max(i_s, i_p, i_g):
            continue
        if i_str is not None and parse_int(r[i_str]) not in (1, None):
            continue   # only qualified (strobe=1) samples
        samp = parse_int(r[i_s])
        ph   = parse_int(r[i_p])
        gp   = parse_int(r[i_g])
        if samp is None or ph is None or gp is None:
            continue
        phase = "pt_masked" if ph else "unprotected"
        grp   = "random"    if gp else "fixed"
        traces[f"{phase}_{grp}"].append(samp)
        n += 1

    for k, v in traces.items():
        print(f"  {k}: {len(v)} samples")
    print(f"  total: {n}")

    result = {
        "board":  "Nexys A7-50T (xc7a50t-1csg324)",
        "source": ("real silicon — on-chip power_proxy_sensor SIM_MODE=0 "
                   "(V8.4 GATED INTEGRATED-ENERGY RO sensor: N_RO=16 clean "
                   "3-stage rings, ÷4 ripple-prescaled, each clocking a "
                   "Gray-coded counter, 2-FF CDC-synced. A measurement gate "
                   "held high for exactly the AES computation integrates each "
                   "ring's edge count over the whole encryption; summed across "
                   "rings = one energy-per-encryption sample). Higher sample == "
                   "faster rings == less droop. Read back over JTAG via on-chip "
                   "ILA (UART link unavailable on host FTDI)."),
        "key":    "000102030405060708090a0b0c0d0e0f"
                  "101112131415161718191a1b1c1d1e1f",
        "pt_fixed": "00112233445566778899aabbccddeeff",
        "capture":  "Vivado ILA over JTAG, storage-qualified one sample/encryption",
        "n_fixed_per_phase":  len(traces["unprotected_fixed"]),
        "n_random_per_phase": len(traces["unprotected_random"]),
        "traces": traces,
    }
    out = ROOT / "hw_sim" / "fpga_sca_traces.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(f"-> {out}")
    print("Next: python vlsi/sca/v84_analysis.py")


if __name__ == "__main__":
    main()
