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
IMAGE        := ztiot-vlsi:v0
PROJECT_ROOT := $(abspath ..)

SIM_DIR := $(PROJECT_ROOT)/vlsi/sim
RPT_DIR := $(PROJECT_ROOT)/vlsi/reports
RTL_DIR := $(PROJECT_ROOT)/vlsi/rtl
MISC_TB := $(PROJECT_ROOT)/vlsi/tb/misc
PUF_TB  := $(PROJECT_ROOT)/vlsi/tb/puf
TRNG_TB := $(PROJECT_ROOT)/vlsi/tb/trng

IN_DOCKER := $(wildcard /.dockerenv)

# Targets that must run inside the Linux container.
DOCKER_TARGETS := lint formal synth-yosys clean \
                  sim-heartbeat sim-puf sim-trng sim-crypto sim-sca sim-top sim-all

.PHONY: help build $(DOCKER_TARGETS) synth-vivado impl-vivado power-vivado

help:
	@echo "VLSI Makefile targets (run from vlsi/ directory):"
	@echo "  DOCKER (auto-run in ztiot-vlsi:v0):"
	@echo "    build         — build the Docker image"
	@echo "    lint          — Verible lint on vlsi/rtl/**/*.sv"
	@echo "    sim-heartbeat — smoke test (heartbeat counter over AXI4-Lite)"
	@echo "    sim-puf/-trng/-crypto/-sca/-top — block sims (skip until RTL exists)"
	@echo "    sim-all       — every block sim"
	@echo "    synth-yosys   — open synthesis (Yosys)"
	@echo "    formal        — formal verification (SymbiYosys)"
	@echo "    clean         — remove generated sim/report files"
	@echo "  NATIVE Vivado 2025.2 (Windows host):"
	@echo "    synth-vivado / impl-vivado / power-vivado"

build:
	docker build -t $(IMAGE) -f docker/Dockerfile.vlsi $(PROJECT_ROOT)

# ── Vivado targets — NATIVE Windows (never delegated to Docker) ────────────
synth-vivado:
	vivado -mode batch -source syn/vivado/synth.tcl \
	    -log $(RPT_DIR)/vivado_synth.log -journal $(RPT_DIR)/vivado_synth.jou

impl-vivado:
	vivado -mode batch -source syn/vivado/impl.tcl \
	    -log $(RPT_DIR)/vivado_impl.log -journal $(RPT_DIR)/vivado_impl.jou

power-vivado:
	vivado -mode batch -source syn/vivado/power.tcl \
	    -log $(RPT_DIR)/vivado_power.log -journal $(RPT_DIR)/vivado_power.jou

ifeq ($(IN_DOCKER),)
# ─────────────────────────────────────────────────────────────────────────
# HOST context: delegate every Docker target into the container.
# ─────────────────────────────────────────────────────────────────────────
$(DOCKER_TARGETS):
	docker run --rm -v "$(PROJECT_ROOT):/work" -w /work $(IMAGE) \
	    bash -lc "cd vlsi && make $@"

else
# ─────────────────────────────────────────────────────────────────────────
# CONTAINER context: the real recipes.
# ─────────────────────────────────────────────────────────────────────────

# Smoke test — heartbeat: build+run cocotb, dump VCD, write JSON result.
sim-heartbeat:
	@mkdir -p $(SIM_DIR) $(RPT_DIR)
	@rm -f $(MISC_TB)/dump.vcd
	@if $(MAKE) -C $(MISC_TB) SIM=verilator VERILATOR_TRACE=1 \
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
	@rm -f $(2)/dump.vcd
	@if $(MAKE) -C $(2) SIM=verilator VERILATOR_TRACE=1 \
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

# Remaining block sims — skip gracefully until their RTL exists (Phase V3+).
sim-crypto sim-sca sim-top:
	@mkdir -p $(RPT_DIR)
	@echo "[$@] RTL/testbench not present yet (Phase V3+) — skipping"
	@python3 -c "import json; json.dump({'target':'$@','passed':None, \
	    'status':'skipped (Phase V3+ RTL not written)'}, \
	    open('$(RPT_DIR)/$(@:sim-%=sim_%).json','w'))"

sim-all: sim-heartbeat sim-puf sim-trng sim-crypto sim-sca sim-top
	@echo "[sim-all] complete — see vlsi/reports/sim_*.json"

# Lint — Verible on all SystemVerilog RTL (uses vlsi/.rules.verible_lint).
lint:
	@mkdir -p $(RPT_DIR)
	@count=$$(find $(RTL_DIR) -name '*.sv' 2>/dev/null | wc -l); \
	  if [ "$$count" -eq 0 ]; then echo "[lint] no RTL yet — skip"; exit 0; fi; \
	  verible-verilog-lint --rules_config=$(PROJECT_ROOT)/vlsi/.rules.verible_lint \
	    $$(find $(RTL_DIR) -name '*.sv') 2>&1 | tee $(RPT_DIR)/lint_report.txt

# Open synthesis — skip until a synthesizable top exists.
synth-yosys:
	@mkdir -p $(RPT_DIR)
	@if [ ! -f $(RTL_DIR)/top/security_soc_top.sv ]; then \
	    echo "[synth-yosys] no synthesizable top yet (Phase V2+) — skip"; exit 0; fi; \
	  yosys -p 'read_verilog -sv $(RTL_DIR)/security_pkg.sv $(RTL_DIR)/top/security_soc_top.sv; \
	    synth -top security_soc_top; stat' 2>&1 | tee $(RPT_DIR)/synth_yosys.log

# Formal — skip until .sby specs exist.
formal:
	@mkdir -p $(RPT_DIR)
	@count=$$(find $(PROJECT_ROOT)/vlsi/formal -name '*.sby' 2>/dev/null | wc -l); \
	  if [ "$$count" -eq 0 ]; then echo "[formal] no .sby specs yet (Phase V2+) — skip"; exit 0; fi; \
	  for f in $$(find $(PROJECT_ROOT)/vlsi/formal -name '*.sby'); do sby -f $$f; done \
	    2>&1 | tee $(RPT_DIR)/formal.log

clean:
	@rm -rf $(MISC_TB)/sim_build $(MISC_TB)/dump.vcd $(MISC_TB)/results.xml
	@rm -f $(SIM_DIR)/*.log $(SIM_DIR)/*.vcd $(SIM_DIR)/*.fst \
	       $(RPT_DIR)/sim_*.json $(RPT_DIR)/lint_report.txt \
	       $(RPT_DIR)/synth_yosys.* $(RPT_DIR)/formal.log
	@echo "[clean] done (Vivado logs + verify JSON preserved)"

endif
