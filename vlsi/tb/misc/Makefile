# cocotb classic Makefile — heartbeat smoke test (Verilator backend)
# Invoked by the top vlsi/Makefile `sim-heartbeat` target inside Docker.
#
# Key cocotb vars (the #1 smoke-test failure mode is getting these wrong):
#   TOPLEVEL = heartbeat        (HDL top module name, must match RTL)
#   MODULE   = test_heartbeat   (Python test module, no .py)

TOPLEVEL_LANG  ?= verilog
SIM            ?= verilator
VERILATOR_TRACE ?= 1   # cocotb knob: adds --trace --trace-structs => dump.vcd

# Resolve this Makefile's directory, then the project root (../../.. from tb/misc).
THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)

VERILOG_SOURCES := $(PROJ)/vlsi/rtl/security_pkg.sv \
                   $(PROJ)/vlsi/rtl/misc/heartbeat.sv
VERILOG_INCLUDE_DIRS := $(PROJ)/vlsi/rtl

TOPLEVEL := heartbeat
MODULE   := test_heartbeat

# tb_utils lives in tb/common; test module lives here.
export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
