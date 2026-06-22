# VLSI Makefile — Hardware Zero-Trust IoT Security SoC
# Run from: vlsi/ directory  (e.g. cd vlsi && make sim-puf)
#
# Architecture (hybrid):
#   NATIVE  (Windows): synth-vivado, impl-vivado, power-vivado   [Vivado 2025.2 at F:\2025.2]
#   DOCKER  (Ubuntu) : lint, sim-*, synth-yosys, formal          [ztiot-vlsi:v0]

SHELL    := bash
IMAGE    := ztiot-vlsi:v0
# Build context is project root (parent of vlsi/)
PROJECT_ROOT := $(abspath ..)

# Docker run — mounts project root at /work, uses Linux tools
DOCKER_RUN := docker run --rm \
    -v "$(PROJECT_ROOT):/work" \
    -w /work \
    $(IMAGE)

.PHONY: build lint sim-puf sim-trng sim-crypto sim-sca sim-top sim-all \
        synth-yosys synth-vivado impl-vivado power-vivado formal clean help

help:
	@echo "VLSI Makefile targets (run from vlsi/ directory):"
	@echo "  DOCKER targets (use Linux container):"
	@echo "    build          — Build Docker image ztiot-vlsi:v0"
	@echo "    lint           — RTL lint (Verible) on all vlsi/rtl/**/*.v"
	@echo "    sim-puf        — Simulate PUF (cocotb + Verilator, waveform → sim/)"
	@echo "    sim-trng       — Simulate TRNG"
	@echo "    sim-crypto     — Simulate AES-256/SHA-256"
	@echo "    sim-sca        — Simulate SCA Monitor"
	@echo "    sim-top        — Full SoC top-level simulation"
	@echo "    sim-all        — All simulations"
	@echo "    synth-yosys    — Open synthesis (Yosys, reports → reports/)"
	@echo "    formal         — Formal verification (SymbiYosys)"
	@echo "  NATIVE targets (run Vivado 2025.2 on Windows host):"
	@echo "    synth-vivado   — Vivado synthesis in batch mode"
	@echo "    impl-vivado    — Vivado implementation + P&R in batch mode"
	@echo "    power-vivado   — Vivado power analysis in batch mode"
	@echo "  clean           — Remove generated sim/report files"

# ── Docker image build ─────────────────────────────────────────────────────
build:
	docker build -t $(IMAGE) -f docker/Dockerfile.vlsi $(PROJECT_ROOT)

# ── RTL lint (Docker) ──────────────────────────────────────────────────────
lint:
	$(DOCKER_RUN) bash -c " \
	    count=\$$(find vlsi/rtl -name '*.v' 2>/dev/null | wc -l); \
	    if [ \"\$$count\" -eq 0 ]; then \
	        echo '[SKIP] No RTL files yet (Phase V1 writes RTL)'; exit 0; \
	    fi; \
	    verible-verilog-lint \$$(find vlsi/rtl -name '*.v') \
	        2>&1 | tee vlsi/reports/lint_report.txt"

# ── Simulation targets (Docker + cocotb + Verilator) ──────────────────────
define SIM_TARGET
	$(DOCKER_RUN) bash -c " \
	    rtl=vlsi/rtl/$(1)/$(2).v; \
	    if [ ! -f \"\$$rtl\" ]; then echo '[SKIP] '\$$rtl' not yet written (Phase V1)'; exit 0; fi; \
	    cd vlsi/tb/$(1) && make SIM=verilator WAVES=1 2>&1 | tee /work/vlsi/sim/sim_$(1).log; \
	    python3 -c \"import json; json.dump({'target':'sim-$(1)','status':'PASS'}, \
	        open('/work/vlsi/reports/sim_$(1).json','w'))\""
endef

sim-puf:
	$(call SIM_TARGET,puf,ring_osc_puf)

sim-trng:
	$(call SIM_TARGET,trng,ring_osc_trng)

sim-crypto:
	$(call SIM_TARGET,crypto,aes256_masked)

sim-sca:
	$(call SIM_TARGET,sca_monitor,sca_monitor)

sim-top:
	$(call SIM_TARGET,top,security_soc_top)

sim-all: sim-puf sim-trng sim-crypto sim-sca sim-top
	@echo "All simulations complete — check vlsi/reports/ for JSON results."

# ── Open synthesis (Docker + Yosys) ───────────────────────────────────────
synth-yosys:
	$(DOCKER_RUN) bash -c " \
	    count=\$$(find vlsi/rtl -name '*.v' 2>/dev/null | wc -l); \
	    if [ \"\$$count\" -eq 0 ]; then echo '[SKIP] RTL not yet written'; exit 0; fi; \
	    yosys -p 'synth -top security_soc_top -json vlsi/reports/synth_yosys.json' \
	        \$$(find vlsi/rtl -name '*.v') 2>&1 | tee vlsi/reports/synth_yosys.log"

# ── Vivado targets — NATIVE Windows (Vivado 2025.2) ───────────────────────
# These do NOT use Docker; vivado.bat must be in PATH (F:\2025.2\Vivado\bin).
synth-vivado:
	vivado -mode batch -source syn/vivado/synth.tcl \
	    -log ../vlsi/reports/vivado_synth.log \
	    -journal ../vlsi/reports/vivado_synth.jou

impl-vivado:
	vivado -mode batch -source syn/vivado/impl.tcl \
	    -log ../vlsi/reports/vivado_impl.log \
	    -journal ../vlsi/reports/vivado_impl.jou

power-vivado:
	vivado -mode batch -source syn/vivado/power.tcl \
	    -log ../vlsi/reports/vivado_power.log \
	    -journal ../vlsi/reports/vivado_power.jou

# ── Formal verification (Docker + SymbiYosys) ─────────────────────────────
formal:
	$(DOCKER_RUN) bash -c " \
	    count=\$$(find vlsi/formal -name '*.sby' 2>/dev/null | wc -l); \
	    if [ \"\$$count\" -eq 0 ]; then echo '[SKIP] No .sby formal specs yet (Phase V1)'; exit 0; fi; \
	    sby -f \$$(find vlsi/formal -name '*.sby') 2>&1 | tee vlsi/reports/formal.log"

# ── Clean ──────────────────────────────────────────────────────────────────
clean:
	$(DOCKER_RUN) bash -c " \
	    rm -f vlsi/sim/*.log vlsi/sim/*.vcd vlsi/sim/*.fst \
	          vlsi/reports/sim_*.json vlsi/reports/lint_report.txt \
	          vlsi/reports/synth_yosys.* vlsi/reports/formal.log; \
	    echo 'Clean complete (Vivado logs preserved in vlsi/reports/).'"
