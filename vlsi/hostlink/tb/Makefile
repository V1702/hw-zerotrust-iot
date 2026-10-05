# cocotb run for the host-link bridge. Run inside ztiot-vlsi (iverilog 12, cocotb 1.9):
#   make            -> results/hl_cocotb_result.json + results.xml
SIM ?= icarus
TOPLEVEL_LANG = verilog
RTL = ../rtl
VERILOG_SOURCES = $(RTL)/hl_uart.sv $(RTL)/hl_bridge.sv $(RTL)/hl_axil_regbank.sv $(RTL)/hl_core.sv
TOPLEVEL = hl_core
MODULE = test_hl_bridge
COMPILE_ARGS += -g2012
COCOTB_HDL_TIMEUNIT = 1ns
COCOTB_HDL_TIMEPRECISION = 1ps
export HL_RESULT ?= $(CURDIR)/hl_cocotb_result.json
include $(shell cocotb-config --makefiles)/Makefile.sim
