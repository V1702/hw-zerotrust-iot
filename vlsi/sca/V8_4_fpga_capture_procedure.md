# V8.4 — Real-FPGA power-side-channel capture (procedure)

**Status: RUN — real silicon captured on Nexys A7-50T (xc7a50t-1csg324).**
Executed 2026-06-25 (baseline, tag `vV8.4`) and re-run 2026-07-01 as a 6-campaign
pooled acquisition (tag `vV8.4-factor3`). `hw_sim/fpga_sca_traces.json` holds the
pooled real ILA-over-JTAG data (UART is dead on this host — see ENG_NOTES). Result:
unprotected |t|=8.94 LEAKS, PT-masked |t|=2.44 suppressed, reduction 3.67× (≥2×,
all 5 V8.4 checks PASS). This is real silicon leakage measured by the SoC's *own*
on-chip RO power-proxy monitor — the strongest patent evidence in the project.

> **Note on the actual flow used.** The steps below describe the original
> AXI/UART-bridge plan. The realized capture used an on-chip **ILA over JTAG**
> instead (UART FTDI Ch B is dead on this host): synth `syn/vivado/v84_synth.tcl`
> → ILA impl `syn/vivado/v84_ila_impl.tcl` → capture. For the multi-campaign
> pooled measurement use `syn/vivado/v84_ila_multicapture.tcl` (K campaigns in one
> hw session) then `vlsi/sca/v84_multirun.py --write-pooled` → `v84_analysis.py`.
> Single N=512 campaigns are under-powered on real silicon (per-campaign |t_u|
> ranged 0.8–7.5); pooling gives the stable estimate (standard TVLA practice).

## Steps
1. **Program the V7 bitstream.** Build a board-level wrapper that instantiates
   `security_soc_top` with `power_proxy_sensor` in `SIM_MODE=0` (real N_RO
   inverter-ring edge counter, not the modelled droop) and routes the SCA
   monitor AXI4-Lite slave to a UART/JTAG bridge. Generate the bitstream from
   `post_route.dcp` (write_bitstream) and program with `open_hw_manager`.
2. **Trigger AES encryptions.** Drive `aes256_masked` (and a second build with
   `aes256_core`) over AXI with a fixed key and a fixed-vs-random plaintext
   schedule (mirror tb/power/tb_aes_power.sv), pulsing a GPIO trigger at the
   start of each encryption.
3. **Capture the on-chip RO-sensor power-proxy stream.** Read the SCA monitor
   feature/sample registers (base `BASE_SCA`) over AXI per encryption, OR tap
   `power_proxy_sample` to a BRAM ILA. Save N fixed + N random traces.
4. **Save** raw traces to `hw_sim/fpga_sca_traces.json`
   `{board, key, group(F/R), per_encryption_samples[...]}`.
5. **Re-run** `vlsi/sca/tvla.py` (point it at the captured traces instead of the
   model) to obtain the *measured-silicon* TVLA t-curve, and compare to the
   model-derived `tvla_proxy.json`. Re-run `hw_ai_crosscheck.py` on real
   features.

## Why the model is sound evidence in the meantime
- `aes_rt_model` is **bit-exact** with the RTL datapath (reproduces every NIST
  AES-256 KAT ciphertext for both cores — the same check the RTL passes).
- `hw_feature_model` reproduces the **RTL V4/V5 sim_sca centroids** within a
  couple of LSB.
- Power numbers come from **real Vivado `report_power`** on the synthesised
  netlists.
The only gap vs silicon is real analog supply-droop noise, which this procedure
closes once a board is available.

## Note on the simulator
Gate-level SAIF from xsim was the intended switching-activity source, but this
Vivado install's xsim **simulation kernel does not build on the host** (even a
trivial module fails to compile the generated simulation-bridge C file), so the
activity is taken from the RT-faithful model instead. Vivado synthesis,
place&route and `report_power` are unaffected and used directly.
