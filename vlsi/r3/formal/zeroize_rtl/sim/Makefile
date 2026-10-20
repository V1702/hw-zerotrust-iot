# make V=<variant> PROP=strict|relaxed   (ztiot-vlsi:v9-r3; variants from ../gen_variants.py)
# Every output goes under ../build (gitignored).
SIM ?= icarus
TOPLEVEL_LANG = verilog
PKG = $(CURDIR)/../../../../rtl
KZ = $(CURDIR)/../build
VD = $(KZ)/$(V)
VERILOG_SOURCES = $(KZ)/sim_$(V)/dut.v
TOPLEVEL = kz_top
MODULE = test_kz
COMPILE_ARGS += -g2012
SIM_BUILD = $(KZ)/sim_$(V)/sim
COCOTB_HDL_TIMEUNIT = 1ns
COCOTB_HDL_TIMEPRECISION = 1ps
export COCOTB_RESULTS_FILE = $(KZ)/results_$(V)_$(PROP).xml
export KZ_VARIANT = $(V)
export KZ_PROP = $(PROP)
export KZ_OUT = $(KZ)/res_$(V)_$(PROP).json
include $(shell cocotb-config --makefiles)/Makefile.sim
$(KZ)/sim_$(V)/dut.v:
	mkdir -p $(KZ)/sim_$(V)/src
	# the formal assert/assume/cover lines are re-implemented line for line in test_kz.py; strip them for icarus
	for f in sha256_r3.sv hkdf_r3.sv fsm_r3.sv kz_top.sv; do grep -vE '\b(assert|assume|cover) \(' $(VD)/$$f > $(KZ)/sim_$(V)/src/$$f; done
	sv2v -I $(PKG) -I $(VD) $(PKG)/security_pkg.sv $(addprefix $(KZ)/sim_$(V)/src/,sha256_r3.sv hkdf_r3.sv fsm_r3.sv kz_top.sv) > $@
