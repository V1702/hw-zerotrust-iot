# cocotb Makefile — crypto cores (AES-256 + SHA-256), Verilator backend.
#
# Generic: the caller (vlsi/Makefile : sim-crypto) selects WHICH core to
# build by passing MODULE / TOPLEVEL / VERILOG_SOURCES / SIM_BUILD on the
# command line, so AES and SHA share this one Makefile with separate build
# dirs.  Defaults below build the AES pair if invoked directly.
TOPLEVEL_LANG   ?= verilog
SIM             ?= verilator
VERILATOR_TRACE ?= 1

THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
PROJ     := $(abspath $(THIS_DIR)../../..)
RTL      := $(PROJ)/vlsi/rtl

VERILOG_INCLUDE_DIRS := $(RTL)

# ---- defaults: AES-256 reference + masked pair ----
MODULE   ?= test_aes256
TOPLEVEL ?= aes_tb_top
VERILOG_SOURCES ?= $(RTL)/security_pkg.sv \
                   $(RTL)/crypto/aes_pkg.sv \
                   $(RTL)/crypto/aes256_core.sv \
                   $(RTL)/crypto/aes256_masked.sv \
                   $(THIS_DIR)aes_tb_top.sv

export PYTHONPATH := $(PROJ)/vlsi/tb/common:$(THIS_DIR):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
