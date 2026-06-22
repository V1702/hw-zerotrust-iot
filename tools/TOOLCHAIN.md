# VLSI Toolchain Status
# Generated: 2026-06-22 (from docker run ztiot-vlsi:v0 bash tools/check_toolchain.sh)

## Architecture — Hybrid

| Layer | Where | Rationale |
|-------|-------|-----------|
| FPGA synthesis / P&R | **Windows native** | Vivado 2025.2 is a Windows .bat binary; cannot run in Linux container |
| RTL sim / lint / formal | **Docker** `ztiot-vlsi:v0` | Keeps Linux tools off Windows; reproducible environment |

## TIER 1 — Required (all PASS for verify_vphase0)

| Tool | Location | Version | Status |
|------|----------|---------|--------|
| vivado | Windows host `F:\2025.2\Vivado\bin\vivado.BAT` | 2025.2 | **PASS** |
| verilator | Docker (Ubuntu 24.04 apt) | 5.020 (2024-01-01) | **PASS** |
| gtkwave | Docker (Ubuntu 24.04 apt) | 3.3.116 | **PASS** |
| cocotb | Docker (Python venv pip) | 1.9.2 | **PASS** |

## TIER 2 — Recommended

| Tool | Location | Version | Status |
|------|----------|---------|--------|
| yosys | Docker (Ubuntu 24.04 apt) | 0.33 (git sha1 2584903a060) | **PASS** |
| iverilog | Docker (Ubuntu 24.04 apt) | 12.0 | **PASS** |
| verible-verilog-lint | Docker (stub) | stub | WARN — download real binary |
| sby (SymbiYosys) | — | — | WARN — not in Ubuntu 24.04 apt |
| numpy | Docker (pip) | 1.26.2 | **PASS** |
| scipy | Docker (pip) | 1.11.4 | **PASS** |
| pytest | Docker (pip) | 7.4.3 | **PASS** |

## Notes

- **gtkwave**: Binary present in Docker. "Could not initialize GTK" in headless mode is normal — use with `-x` (VcXsrv) for GUI waveforms, or export .vcd and view on Windows.
- **sby**: `symbiyosys` not in Ubuntu 24.04 standard repos. Install via `pip install sby` or build from source inside container if formal proofs needed in Phase V2+.
- **verible-verilog-lint**: Download release binary from https://github.com/chipsalliance/verible/releases and add to Docker image for full lint.

## Refresh

```powershell
# From project root
docker run --rm -v "${PWD}:/work" -w /work ztiot-vlsi:v0 bash tools/check_toolchain.sh
```
