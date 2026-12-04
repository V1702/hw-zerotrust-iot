# VLSI Makefile — Hardware Zero-Trust IoT Security SoC
# Run from: vlsi/ directory  (e.g. make sim-heartbeat)
#
# Architecture (hybrid + auto-detect):
#   NATIVE  (Windows): synth-vivado, impl-vivado, power-vivado  [Vivado 2025.2 @ F:\2025.2]
#   DOCKER  (Ubuntu) : lint, sim-*, synth-yosys, formal         [ztiot-vlsi:v0]
#
# The sim/lint/formal targets auto-detect their context:
#   - On the host (no /.dockerenv): they re-invoke themselves INSIDE the
#     ztiot-vlsi:v0 container (so nothing but Vivado touches Windows directly).
#   - Inside the container: they run the real Verilator/cocotb/Yosys recipes.

SHELL        := bash
# On a Windows host (outside the Linux container), gnuwin make would otherwise
# fall back to cmd.exe for recipes (breaking `mkdir -p`, the docker delegation,
# and the vivado.bat call). Point SHELL at git-bash via its space-free 8.3
# short path so recipes run under bash. Inside the container OS is unset, so
# the default `bash` above is kept.
ifeq ($(OS),Windows_NT)
SHELL := C:/PROGRA~1/Git/bin/bash.exe
endif
IMAGE        := ztiot-vlsi:v0
FORMAL_IMAGE := ztiot-vlsi:v9
PROJECT_ROOT := $(abspath ..)

SIM_DIR := $(PROJECT_ROOT)/vlsi/sim
RPT_DIR := $(PROJECT_ROOT)/vlsi/reports
RTL_DIR := $(PROJECT_ROOT)/vlsi/rtl
MISC_TB := $(PROJECT_ROOT)/vlsi/tb/misc
PUF_TB  := $(PROJECT_ROOT)/vlsi/tb/puf
TRNG_TB := $(PROJECT_ROOT)/vlsi/tb/trng
CRYPTO_TB := $(PROJECT_ROOT)/vlsi/tb/crypto
SCA_TB  := $(PROJECT_ROOT)/vlsi/tb/sca_monitor
TOP_TB  := $(PROJECT_ROOT)/vlsi/tb/top
POWER_TB := $(PROJECT_ROOT)/vlsi/tb/power

IN_DOCKER := $(wildcard /.dockerenv)

# Targets that must run inside the Linux container (ztiot-vlsi:v0).
# `formal` is handled by its own rule below — it needs the ztiot-vlsi:v9 image
# (Yosys + SymbiYosys + z3 + sv2v), not the base v0 image.
DOCKER_TARGETS := lint verilator-lint synth-yosys tools-sv2v clean \
                  sim-heartbeat sim-puf sim-trng sim-crypto sim-sca sim-top sim-all \
                  sim-power

.PHONY: help build build-formal formal $(DOCKER_TARGETS) synth-vivado impl-vivado \
        power-vivado synth-v84 impl-v84 program-v84

help:
	@echo "VLSI Makefile targets (run from vlsi/ directory):"
	@echo "  DOCKER (auto-run in ztiot-vlsi:v0):"
	@echo "    build         — build the Docker image"
	@echo "    lint          — Verible lint on vlsi/rtl/**/*.sv"
	@echo "    verilator-lint — Verilator lint of the Security SoC RTL"
	@echo "    sim-heartbeat — smoke test (heartbeat counter over AXI4-Lite)"
	@echo "    sim-puf/-trng/-crypto/-sca/-top — block sims (skip until RTL exists)"
	@echo "    sim-all       — every block sim"
	@echo "    synth-yosys   — open synthesis (Yosys)"
	@echo "    formal        — formal verification (SymbiYosys)"
	@echo "    clean         — remove generated sim/report files"
	@echo "  NATIVE Vivado 2025.2 (Windows host):"
	@echo "    synth-vivado / impl-vivado / power-vivado"
	@echo "  PHASE V8.4 — real FPGA SCA capture (Nexys A7-100T):"
	@echo "    synth-v84   — synthesise v84_fpga_top (AES+RO+UART wrapper)"
	@echo "    impl-v84    — P&R + generate bitstream"
	@echo "    program-v84 — program board via Vivado hw_manager"
	@echo "    (then) python vlsi/capture/fpga_v84_capture.py --port COMx"
	@echo "    (then) python vlsi/verify_vphase8_4.py"

build:
	docker build -t $(IMAGE) -f docker/Dockerfile.vlsi $(PROJECT_ROOT)

# Formal-verification image: base v0 + SymbiYosys + z3 + sv2v (Phase V9).
build-formal:
	cd $(PROJECT_ROOT)/vlsi && MSYS_NO_PATHCONV=1 docker build -t $(FORMAL_IMAGE) \
	    -f docker/Dockerfile.formal .

# ── Vivado targets — NATIVE Windows (never delegated to Docker) ────────────
# Native Vivado 2025.2 launcher (git-bash runs the .bat directly). Override
# with VIVADO=... if installed elsewhere.
VIVADO ?= F:/2025.2/Vivado/bin/vivado.bat

synth-vivado:
	@mkdir -p $(RPT_DIR)
	$(VIVADO) -mode batch -source syn/vivado/synth.tcl \
	    -log "$(RPT_DIR)/vivado_synth.log" -journal "$(RPT_DIR)/vivado_synth.jou"
	@echo "[synth-vivado] done -> reports/vivado_synth.json, syn/vivado/post_synth.dcp"

# Implementation (place & route + timing closure). Routes at the 10 ns target,
# then reports at the achieved Fmax (WNS >= 0). See syn/vivado/impl.tcl header.
impl-vivado:
	@mkdir -p $(RPT_DIR)
	$(VIVADO) -mode batch -source syn/vivado/impl.tcl \
	    -log "$(RPT_DIR)/vivado_impl.log" -journal "$(RPT_DIR)/vivado_impl.jou"
	@echo "[impl-vivado] done -> reports/vivado_impl.json, syn/vivado/post_route.dcp"

# Phase V8.1 power comparison: aes256_core (unmasked) vs aes256_masked.
# One Vivado process PER core (re-synth after close_design trips a Vivado
# path-with-spaces bug), each with switching activity from the RT-faithful
# model (sca/gen_activity.py); power_merge.py -> reports/power_compare.json.
power-vivado:
	@mkdir -p $(RPT_DIR)
	cd sca && python gen_activity.py
	$(VIVADO) -mode batch -source syn/vivado/power.tcl -tclargs unmasked \
	    -log "$(RPT_DIR)/vivado_power_u.log" -journal "$(RPT_DIR)/vivado_power_u.jou"
	$(VIVADO) -mode batch -source syn/vivado/power.tcl -tclargs masked \
	    -log "$(RPT_DIR)/vivado_power_m.log" -journal "$(RPT_DIR)/vivado_power_m.jou"
	cd sca && python power_merge.py
	@echo "[power-vivado] done -> reports/power_compare.json"

# ── Phase V8.4: real-FPGA SCA capture ────────────────────────────────
# synth-v84  : synthesise v84_fpga_top (AES × 2 + power_proxy SIM_MODE=0 + UART)
# impl-v84   : place, route, write bitstream  syn/vivado/v84_security_soc.bit
# program-v84: program the connected Nexys A7-100T via Vivado hw_manager
synth-v84:
	@mkdir -p $(RPT_DIR)
	$(VIVADO) -mode batch -source syn/vivado/v84_synth.tcl \
	    -log "$(RPT_DIR)/v84_synth.log" -journal "$(RPT_DIR)/v84_synth.jou"
	@echo "[synth-v84] done -> syn/vivado/v84_post_synth.dcp"

impl-v84:
	@mkdir -p $(RPT_DIR)
	$(VIVADO) -mode batch -source syn/vivado/v84_impl.tcl \
	    -log "$(RPT_DIR)/v84_impl.log" -journal "$(RPT_DIR)/v84_impl.jou"
	@echo "[impl-v84] done -> syn/vivado/v84_security_soc.bit"

program-v84:
	@mkdir -p $(RPT_DIR)
	$(VIVADO) -mode batch -source syn/vivado/v84_impl.tcl -tclargs program \
	    -log "$(RPT_DIR)/v84_prog.log" -journal "$(RPT_DIR)/v84_prog.jou"
	@echo "[program-v84] Nexys A7 programmed — press BTNU to start campaign"

ifeq ($(IN_DOCKER),)
# ─────────────────────────────────────────────────────────────────────────
# HOST context: delegate every Docker target into the container.
# ─────────────────────────────────────────────────────────────────────────
$(DOCKER_TARGETS):
	MSYS_NO_PATHCONV=1 docker run --rm -v "$(PROJECT_ROOT):/work" -w /work $(IMAGE) \
	    bash -lc "cd vlsi && make $@"

# formal runs in the dedicated v9 image (sby + z3 + sv2v)
formal:
	MSYS_NO_PATHCONV=1 docker run --rm -v "$(PROJECT_ROOT):/work" -w /work $(FORMAL_IMAGE) \
	    bash -lc "cd vlsi && make formal"

else
# ─────────────────────────────────────────────────────────────────────────
# CONTAINER context: the real recipes.
# ─────────────────────────────────────────────────────────────────────────

# cocotb 1.x checks that XML exists without using its assertions as the exit status.
CHECK_COCOTB := python3 $(PROJECT_ROOT)/scripts/ci/check_cocotb_results.py

# Smoke test — heartbeat: build+run cocotb, dump VCD, write JSON result.
sim-heartbeat:
	@mkdir -p $(SIM_DIR) $(RPT_DIR)
	@rm -f $(MISC_TB)/dump.vcd $(MISC_TB)/results.xml
	@if { $(MAKE) -C $(MISC_TB) SIM=verilator VERILATOR_TRACE=1 && \
	      $(CHECK_COCOTB) $(MISC_TB)/results.xml; } \
	        > $(SIM_DIR)/sim_heartbeat.log 2>&1; then PASSED=true; else PASSED=false; fi; \
	  if [ -f $(MISC_TB)/dump.vcd ]; then cp $(MISC_TB)/dump.vcd $(SIM_DIR)/heartbeat.vcd; fi; \
	  HB_PASS=$$PASSED python3 -c "import json,os; \
	    json.dump({'target':'sim-heartbeat','passed':os.environ['HB_PASS']=='true', \
	      'waveform':'vlsi/sim/heartbeat.vcd', \
	      'wave_present':os.path.exists('$(SIM_DIR)/heartbeat.vcd')}, \
	      open('$(RPT_DIR)/sim_heartbeat.json','w'))"; \
	  echo "[sim-heartbeat] passed=$$PASSED  wave=$(SIM_DIR)/heartbeat.vcd"; \
	  tail -n 6 $(SIM_DIR)/sim_heartbeat.log; \
	  test "$$PASSED" = "true"

# Block sims whose cocotb test writes its own sim_<block>.json (with metrics).
# $(1)=block tag (json/log/wave name), $(2)=testbench dir.
define RUN_BLOCK_SIM
	@mkdir -p $(SIM_DIR) $(RPT_DIR)
	@rm -f $(2)/dump.vcd $(2)/results.xml
	@if { $(MAKE) -C $(2) SIM=verilator VERILATOR_TRACE=1 && \
	      $(CHECK_COCOTB) $(2)/results.xml; } \
	        > $(SIM_DIR)/sim_$(1).log 2>&1; then PASSED=true; else PASSED=false; fi; \
	  if [ -f $(2)/dump.vcd ]; then cp $(2)/dump.vcd $(SIM_DIR)/$(1).vcd; fi; \
	  echo "[sim-$(1)] passed=$$PASSED  (metrics -> vlsi/reports/sim_$(1).json)"; \
	  tail -n 6 $(SIM_DIR)/sim_$(1).log; \
	  test "$$PASSED" = "true"
endef

sim-puf:
	$(call RUN_BLOCK_SIM,puf,$(PUF_TB))

sim-trng:
	$(call RUN_BLOCK_SIM,trng,$(TRNG_TB))

# SCA Monitor (patent core) — test writes its own sim_sca.json {passed,metrics}.
sim-sca:
	$(call RUN_BLOCK_SIM,sca,$(SCA_TB))

# Crypto cores — AES-256 (ref + masked) and SHA-256.  Two cocotb builds
# (separate SIM_BUILD dirs) share tb/crypto/Makefile; each test writes its
# own sim_aes256.json / sim_sha256.json {passed, metrics}.
sim-crypto:
	@mkdir -p $(SIM_DIR) $(RPT_DIR)
	@rm -f $(CRYPTO_TB)/dump.vcd $(CRYPTO_TB)/results.xml
	@echo "[sim-crypto] AES-256 (reference + masked) KAT ..."; \
	  if { $(MAKE) -C $(CRYPTO_TB) SIM=verilator VERILATOR_TRACE=1 \
	        MODULE=test_aes256 TOPLEVEL=aes_tb_top SIM_BUILD=sim_build_aes \
	        VERILOG_SOURCES="$(RTL_DIR)/security_pkg.sv $(RTL_DIR)/crypto/aes_pkg.sv \
	          $(RTL_DIR)/crypto/aes256_core.sv $(RTL_DIR)/crypto/aes256_masked.sv \
	          $(CRYPTO_TB)/aes_tb_top.sv" && \
	        $(CHECK_COCOTB) $(CRYPTO_TB)/results.xml; } \
	        > $(SIM_DIR)/sim_crypto_aes.log 2>&1; then AES_PASS=true; else AES_PASS=false; fi; \
	  if [ -f $(CRYPTO_TB)/dump.vcd ]; then cp $(CRYPTO_TB)/dump.vcd $(SIM_DIR)/aes256.vcd; fi; \
	  rm -f $(CRYPTO_TB)/dump.vcd $(CRYPTO_TB)/results.xml; \
	  echo "[sim-crypto] SHA-256 KAT ..."; \
	  if { $(MAKE) -C $(CRYPTO_TB) SIM=verilator VERILATOR_TRACE=1 \
	        MODULE=test_sha256 TOPLEVEL=sha256_core SIM_BUILD=sim_build_sha \
	        VERILOG_SOURCES="$(RTL_DIR)/security_pkg.sv $(RTL_DIR)/crypto/sha256_core.sv" && \
	        $(CHECK_COCOTB) $(CRYPTO_TB)/results.xml; } \
	        > $(SIM_DIR)/sim_crypto_sha.log 2>&1; then SHA_PASS=true; else SHA_PASS=false; fi; \
	  if [ -f $(CRYPTO_TB)/dump.vcd ]; then cp $(CRYPTO_TB)/dump.vcd $(SIM_DIR)/sha256.vcd; fi; \
	  echo "[sim-crypto] aes_pass=$$AES_PASS sha_pass=$$SHA_PASS (metrics -> vlsi/reports/sim_aes256.json, sim_sha256.json)"; \
	  tail -n 8 $(SIM_DIR)/sim_crypto_aes.log; echo "---"; tail -n 8 $(SIM_DIR)/sim_crypto_sha.log; \
	  test "$$AES_PASS" = "true" && test "$$SHA_PASS" = "true"

# Security SoC top integration (Phase V5) — test writes its own sim_top.json
# {passed, metrics:{integration_ok, aes_via_axi_ok, features_during_crypto,
#  tamper_zeroize_ok}}.
sim-top:
	$(call RUN_BLOCK_SIM,top,$(TOP_TB))

sim-all: sim-heartbeat sim-puf sim-trng sim-crypto sim-sca sim-top
	@echo "[sim-all] complete — see vlsi/reports/sim_*.json"

# Phase V8.2 real-RTL TVLA campaign — records the actual per-cycle AES working-
# state register (Verilator) for fixed-vs-random plaintext, into
# reports/saif/real_state_*.txt.  Host-side sca/tvla_real.py turns these into
# the measured-RTL TVLA t-curve.  Override count with NFIX=/NRAND=.
NFIX  ?= 2000
NRAND ?= 2000
sim-power:
	@mkdir -p $(SIM_DIR) $(RPT_DIR)
	@rm -rf $(POWER_TB)/sim_build
	$(MAKE) -C $(POWER_TB) NFIX=$(NFIX) NRAND=$(NRAND) SEED=8 \
	    > $(SIM_DIR)/sim_power.log 2>&1
	@echo "[sim-power] real TVLA traces -> reports/saif/real_state_{unmasked,masked}.txt"
	@tail -n 4 $(SIM_DIR)/sim_power.log

# Lint — Verible on all SystemVerilog RTL (uses vlsi/.rules.verible_lint).
lint:
	@mkdir -p $(RPT_DIR)
	@count=$$(find $(RTL_DIR) -name '*.sv' 2>/dev/null | wc -l); \
	  if [ "$$count" -eq 0 ]; then echo "[lint] no RTL yet — skip"; exit 0; fi; \
	  verible-verilog-lint --rules_config=$(PROJECT_ROOT)/vlsi/.rules.verible_lint \
	    $$(find $(RTL_DIR) -name '*.sv') 2>&1 | tee $(RPT_DIR)/lint_report.txt

# Open synthesis — Yosys generic synth of the full Security SoC top.
SYNTH_SRCS := $(RTL_DIR)/security_pkg.sv $(RTL_DIR)/crypto/aes_pkg.sv \
              $(RTL_DIR)/puf/ro_puf.sv $(RTL_DIR)/trng/trng_ring_osc.sv \
              $(RTL_DIR)/crypto/aes256_masked.sv $(RTL_DIR)/crypto/sha256_core.sv \
              $(RTL_DIR)/sca_monitor/power_proxy_sensor.sv \
              $(RTL_DIR)/sca_monitor/timing_counter.sv \
              $(RTL_DIR)/sca_monitor/feature_extractor_hw.sv \
              $(RTL_DIR)/sca_monitor/sca_monitor.sv \
              $(RTL_DIR)/control/secure_fsm.sv $(RTL_DIR)/control/entropy_gate.sv \
              $(RTL_DIR)/bus/axi4lite_slave.sv \
              $(RTL_DIR)/top/security_soc_top.sv
SV2V    := $(PROJECT_ROOT)/vlsi/tools/sv2v
BUILD   := $(PROJECT_ROOT)/vlsi/build
YS      := $(PROJECT_ROOT)/vlsi/syn/yosys/synth_generic.ys

verilator-lint:
	verilator --lint-only --timescale 1ns/1ps --top-module security_soc_top -I$(RTL_DIR) $(SYNTH_SRCS)

# Fetch the sv2v Verilog normaliser (one-time; needs network). Yosys 0.33's
# Verilog frontend cannot parse this design's SystemVerilog (module-header
# package imports + unpacked-array constant tables); sv2v converts it first.
tools-sv2v:
	@mkdir -p $(PROJECT_ROOT)/vlsi/tools
	@if [ -x $(SV2V) ]; then echo "[tools-sv2v] already present"; exit 0; fi; \
	  cd /tmp && \
	  wget -q -O sv2v.zip https://github.com/zachjs/sv2v/releases/latest/download/sv2v-Linux.zip && \
	  python3 -c "import zipfile; zipfile.ZipFile('sv2v.zip').extractall('.')" && \
	  cp $$(find . -name sv2v -type f | head -1) $(SV2V) && chmod +x $(SV2V) && \
	  echo "[tools-sv2v] installed $$($(SV2V) --version)"

# Open-source synthesis — sv2v-normalise the RTL, then Yosys generic synth.
# Writes reports/yosys_stats.txt + reports/yosys_synth.json {cell_count,...}.
synth-yosys:
	@mkdir -p $(RPT_DIR) $(BUILD) $(SIM_DIR)
	@if [ ! -x $(SV2V) ]; then \
	    echo "[synth-yosys] sv2v missing — run 'make tools-sv2v' first (needs network)"; \
	    exit 1; fi
	@echo "[synth-yosys] sv2v: normalising SystemVerilog -> $(BUILD)/soc_sv2v.v"
	@$(SV2V) -I$(RTL_DIR) $(SYNTH_SRCS) > $(BUILD)/soc_sv2v.v
	@cd $(PROJECT_ROOT)/vlsi && yosys -s $(YS) 2>&1 | tee $(SIM_DIR)/synth_yosys.log
	@python3 -c "import re,json; \
	    t=open('$(RPT_DIR)/yosys_stats.txt').read(); \
	    m=re.search(r'Number of cells:\s*(\d+)', t); \
	    cells=int(m.group(1)) if m else 0; \
	    json.dump({'tool':'yosys','top':'security_soc_top','cell_count':cells, \
	      'stats_file':'vlsi/reports/yosys_stats.txt'}, \
	      open('$(RPT_DIR)/yosys_synth.json','w'), indent=2)"
	@echo "[synth-yosys] done -> reports/yosys_synth.json"

# Formal — Phase V9: prove the SoC security properties (P1..P5).
# Driver sv2v-normalises the RTL, runs SymbiYosys (abc pdr + z3) and the P2
# cone-of-influence proof, and writes reports/formal_results.json.
formal:
	@mkdir -p $(RPT_DIR)
	@bash $(PROJECT_ROOT)/vlsi/formal/run_formal.sh

clean:
	@rm -rf $(MISC_TB)/sim_build $(MISC_TB)/dump.vcd $(MISC_TB)/results.xml
	@rm -rf $(CRYPTO_TB)/sim_build_aes $(CRYPTO_TB)/sim_build_sha \
	        $(CRYPTO_TB)/dump.vcd $(CRYPTO_TB)/results.xml
	@rm -rf $(SCA_TB)/sim_build $(SCA_TB)/dump.vcd $(SCA_TB)/results.xml
	@rm -rf $(TOP_TB)/sim_build $(TOP_TB)/dump.vcd $(TOP_TB)/results.xml
	@rm -f $(SIM_DIR)/*.log $(SIM_DIR)/*.vcd $(SIM_DIR)/*.fst \
	       $(RPT_DIR)/sim_*.json $(RPT_DIR)/lint_report.txt \
	       $(RPT_DIR)/synth_yosys.* $(RPT_DIR)/formal.log
	@echo "[clean] done (Vivado logs + verify JSON preserved)"

endif
