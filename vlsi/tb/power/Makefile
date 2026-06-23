# cocotb Makefile — Phase V8 real-RTL power/TVLA campaign (Verilator backend).
TOPLEVEL_LANG   ?= verilog
SIM             ?= verilator

THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)
RTL      := $(PROJ)/vlsi/rtl

VERILOG_INCLUDE_DIRS := $(RTL)

MODULE   ?= test_aes_power
TOPLEVEL ?= aes_power_tb_top
VERILOG_SOURCES ?= $(RTL)/security_pkg.sv \
                   $(RTL)/crypto/aes_pkg.sv \
                   $(RTL)/crypto/aes256_core.sv \
                   $(RTL)/crypto/aes256_masked.sv \
                   $(THIS_DIR)aes_power_tb_top.sv

# Verilator: expose internal signals to the VPI so hierarchical taps read.
EXTRA_ARGS += --public-flat-rw

export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
