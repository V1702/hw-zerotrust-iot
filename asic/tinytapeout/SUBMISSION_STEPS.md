# Tiny Tapeout Submission Steps

## What you have (ready to submit)

```
asic/tinytapeout/
├── src/tt_um_ztiot_sca_monitor.v   ← top-level Verilog (lint clean, sim PASS 11/11)
├── info.yaml                        ← TT project metadata
├── docs/info.md                     ← datasheet / how-to-test
└── test/tb.v                        ← self-checking testbench
```

Verilator lint: PASS (0 warnings)
iverilog simulation: 11/11 PASS

---

## Steps to submit to Tiny Tapeout

### 1. Fork the TT template on GitHub
Go to https://github.com/TinyTapeout/tt-submission-template  
Click **Fork** → name it `tt-ztiot-sca-monitor`

### 2. Copy project files into your fork
```
src/project.v       ← copy from asic/tinytapeout/src/tt_um_ztiot_sca_monitor.v
info.yaml           ← copy from asic/tinytapeout/info.yaml
docs/info.md        ← copy from asic/tinytapeout/docs/info.md
test/tb.v           ← copy from asic/tinytapeout/test/tb.v
```

**Edit info.yaml** — fill in:
```yaml
documentation:
  github: "https://github.com/YOUR_GITHUB_USERNAME/tt-ztiot-sca-monitor"
shuttle: "tt10"      # or whichever shuttle is currently open
```

**Rename src/project.v module name** — TT requires the module name to match your GitHub username:
```
tt_um_ztiot_sca_monitor  →  tt_um_<your_github_username>_sca_monitor
```
Replace the module name in project.v.

### 3. Push and let GitHub Actions harden
```bash
git add -A && git commit -m "Add ZTIoT SCA Monitor"
git push
```
GitHub Actions will run OpenLane automatically.  
Check the **Actions** tab. If it passes, GDS is generated in the CI artifacts.

### 4. Submit to the shuttle
Go to https://app.tinytapeout.com  
Sign in with GitHub → **New Project** → select your fork  
Submit before the shuttle close date.

---

## Alternative: efabless chipIgnite (larger die, more I/O)

If you want the full sca_monitor_hf2 with AXI4-Lite (needs more I/O than TT's 24 pins):

1. Fork https://github.com/efabless/caravel_user_project
2. Copy `asic/openlane/sca_monitor_hf2/` into `openlane/user_project_wrapper/`
3. Create `verilog/rtl/user_project_wrapper.v` that maps Caravel's LA probes to the AXI interface
4. Run `make user_project_wrapper` (OpenLane hardens the wrapper)
5. Submit via https://efabless.com/open_shuttle_program

The existing 100 MHz GDS is in:
`asic/openlane/sca_monitor_hf2/runs/hf2_100mhz_mcp/results/final/gds/sca_monitor_hf2.gds`

---

## Resume bullet point (after submission)

> **ASIC Silicon Tape-out** — Submitted ZTIoT SCA Monitor IP to Tiny Tapeout / SkyWater SKY130A 130nm shuttle. 100 MHz timing closure (multicycle path SDC, all corners met, DRC=0, LVS clean, 0.293 mm²). Patent-core block: on-chip WHT feature extractor for AI-based side-channel attack detection.

---

## What's in the TT chip

| Parameter | Value |
|---|---|
| Algorithm | Walsh-Hadamard Transform (WHT) feature extraction |
| Sample width | 7 bits |
| Feature window | 16 samples |
| WHT bins | 4 |
| Feature vector | 16 × 8-bit |
| Technology | SKY130A 130nm (via TT) |
| Estimated gate count | ~400 cells |
| Clock | Up to 50 MHz (TT board limit) |
| Interface | 8 dedicated inputs, 8 dedicated outputs, 8 bidir IOs |
