# cocotb Makefile — Security SoC top integration, Verilator backend.
TOPLEVEL_LANG   ?= verilog
SIM             ?= verilator
VERILATOR_TRACE ?= 1

THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)
RTL      := $(PROJ)/vlsi/rtl

VERILOG_SOURCES := $(RTL)/security_pkg.sv \
                   $(RTL)/crypto/aes_pkg.sv \
                   $(RTL)/puf/ro_puf.sv \
                   $(RTL)/trng/trng_ring_osc.sv \
                   $(RTL)/crypto/aes256_masked.sv \
                   $(RTL)/crypto/sha256_core.sv \
                   $(RTL)/sca_monitor/power_proxy_sensor.sv \
                   $(RTL)/sca_monitor/timing_counter.sv \
                   $(RTL)/sca_monitor/feature_extractor_hw.sv \
                   $(RTL)/sca_monitor/sca_monitor.sv \
                   $(RTL)/control/secure_fsm.sv \
                   $(RTL)/control/entropy_gate.sv \
                   $(RTL)/bus/axi4lite_slave.sv \
                   $(RTL)/top/security_soc_top.sv
VERILOG_INCLUDE_DIRS := $(RTL)

# Wider unpacked-array / part-select handling; allow the SoC's wide nets.
EXTRA_ARGS += --trace-structs

TOPLEVEL := security_soc_top
MODULE   := test_soc_top

export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
