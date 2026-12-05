# VLSI Track — Hardware Zero-Trust IoT Security SoC

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                    SECURITY SoC (FPGA / ASIC top)               │
│  PUF │ TRNG │ AES-256-masked │ SHA-256 ←→ AXI4-Lite bus         │
│                    Secure Control FSM                            │
│              SCA MONITOR (patent differentiator)                 │
│  [Power proxy] [Timing counters] [FFT-lite feature extractor]   │
│              → feature vector → CNN-LSTM inference              │
└─────────────────────────────────────────────────────────────────┘
```

## Toolchain (Hybrid — Windows + Docker)

| Tool | Where | Purpose |
|------|-------|---------|
| Vivado 2025.2 | Windows native (`F:\2025.2\`) | FPGA synthesis, P&R, power |
| Verilator 5.x | Docker (`ztiot-vlsi:v0`) | RTL simulation |
| GTKWave | Docker | Waveform viewing |
| Yosys | Docker | Open synthesis, formal prep |
| cocotb | Docker | Python testbench framework |
| iverilog | Docker | Alt simulator |
| SymbiYosys (sby) | Docker | Formal verification |

## Quick Start

```powershell
# Build Docker image (one-time, ~5-10 min)
cd vlsi
make build

# Verify Phase V0 toolchain
cd ..   # project root
python3 vlsi/verify_vphase0.py

# Run a simulation (once RTL is written in Phase V1)
cd vlsi
make sim-puf

# Run all simulations
make sim-all

# Vivado synthesis (native Windows, once RTL + constraints are ready)
make synth-vivado
```

## Nightly RTL regression

From the repository root, run the same command that GitHub Actions uses. The
prerequisites are Docker with Linux containers and Bash (Git Bash on Windows).

```bash
bash scripts/ci/nightly-rtl.sh
```

The command builds the VLSI image, lints the Security SoC with Verilator, and
runs the existing `sim-all` RTL-SIM target. Make checks the cocotb results
after each simulation so a failed assertion fails the regression. The
combined transcript and per-bench logs go to `vlsi/sim/`. The scheduled
workflow uploads those logs. A failed or cancelled scheduled or dispatched run
opens one incident issue, and each later one adds a comment to it. The issue is
closed by hand.

The workflow also runs on every push to `phase-r3-fixes`. The image build is
not digest-pinned: the base image tag, apt and pip packages and the latest
Verible release can differ between two builds.

The workflow keeps a GitHub `schedule` for 02:00 IST, but GitHub's scheduler
created no schedule events for this repository (issue #23). An external cron
service therefore starts the nightly at 02:00 IST through the
`workflow_dispatch` API (`POST /repos/V1702/hw-zerotrust-iot/actions/workflows/nightly-rtl.yml/dispatches`,
body `{"ref":"phase-r3-fixes"}`) with a fine-grained token limited to this
repository with Actions read and write. The token lives only in that service.
Both triggers need the workflow file on the default branch. The command uses an isolated Docker container
with networking disabled for lint and simulation.

## Directory Structure

```
vlsi/
├── docker/           Dockerfiles + compose for VLSI toolchain
├── rtl/              RTL source (written in Phase V1)
│   ├── puf/          Ring-oscillator PUF
│   ├── trng/         True RNG
│   ├── crypto/       AES-256 (masked) + SHA-256
│   ├── sca_monitor/  SCA Monitor — power proxy + timing + FFT-lite
│   ├── control/      Secure Control FSM
│   ├── bus/          AXI4-Lite interconnect
│   ├── top/          Security SoC top-level
│   └── misc/         Utility modules
├── tb/               Testbenches (cocotb Python)
├── sim/              Simulation outputs, waveforms
├── syn/
│   ├── yosys/        Yosys synthesis scripts
│   └── vivado/       Vivado TCL scripts (synth + impl + power)
├── constraints/      XDC constraint files for Nexys A7-50T
├── formal/           SymbiYosys .sby formal specs
├── reports/          Synthesis / timing / power / verify JSON reports
├── Makefile          Master makefile (run from vlsi/)
└── requirements-vlsi.txt  Python deps for cocotb testbenches
```

## Vivado Setup

Vivado 2025.2 is already installed at `F:\2025.2\Vivado\bin\vivado.bat`.
It runs **natively on Windows** for `make synth-vivado`, `make impl-vivado`, `make power-vivado`.
No Docker needed for Vivado targets.

Target board: **Digilent Nexys A7-50T** (Xilinx Artix-7 XC7A50T).
XDC constraints go in `vlsi/constraints/nexys_a7_50t.xdc`.

## Phase Sequence

- **Phase V0** (current): Toolchain setup and verification
- **Phase V1**: RTL implementation — PUF, TRNG, AES-256, SHA-256, SCA Monitor, FSM, AXI bus, top
- **Phase V2**: FPGA synthesis + P&R on Nexys A7-50T, bitstream, on-board XADC
- **Phase V3**: ASIC — Yosys + OpenLane + SKY130 PDK → GDSII
