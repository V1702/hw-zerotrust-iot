# cocotb Makefile — RO-PUF (Verilator backend)
TOPLEVEL_LANG   ?= verilog
SIM             ?= verilator
VERILATOR_TRACE ?= 1

THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)

VERILOG_SOURCES := $(PROJ)/vlsi/rtl/security_pkg.sv \
                   $(PROJ)/vlsi/rtl/puf/ro_puf.sv
VERILOG_INCLUDE_DIRS := $(PROJ)/vlsi/rtl

TOPLEVEL := ro_puf
MODULE   := test_ro_puf

export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
