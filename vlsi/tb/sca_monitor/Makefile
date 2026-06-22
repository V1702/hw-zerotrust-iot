# cocotb Makefile — SCA Monitor (patent core), Verilator backend.
TOPLEVEL_LANG   ?= verilog
SIM             ?= verilator
VERILATOR_TRACE ?= 1

THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)
RTL      := $(PROJ)/vlsi/rtl

VERILOG_SOURCES := $(RTL)/security_pkg.sv \
                   $(RTL)/sca_monitor/power_proxy_sensor.sv \
                   $(RTL)/sca_monitor/timing_counter.sv \
                   $(RTL)/sca_monitor/feature_extractor_hw.sv \
                   $(RTL)/sca_monitor/sca_monitor.sv
VERILOG_INCLUDE_DIRS := $(RTL)

TOPLEVEL := sca_monitor
MODULE   := test_sca_monitor

export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
