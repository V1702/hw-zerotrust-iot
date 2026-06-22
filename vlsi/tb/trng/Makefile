# cocotb Makefile — ring-oscillator TRNG (Verilator backend)
TOPLEVEL_LANG   ?= verilog
SIM             ?= verilator
VERILATOR_TRACE ?= 1

THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)

VERILOG_SOURCES := $(PROJ)/vlsi/rtl/security_pkg.sv \
                   $(PROJ)/vlsi/rtl/trng/trng_ring_osc.sv
VERILOG_INCLUDE_DIRS := $(PROJ)/vlsi/rtl

TOPLEVEL := trng_ring_osc
MODULE   := test_trng

export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
