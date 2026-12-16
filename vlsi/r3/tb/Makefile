# R3 cocotb benches. Run inside ztiot-vlsi:v9:  make TB=aes   (aes | sha | ...)
# Sources are sv2v-normalised to one Verilog file first (iverilog 12 + the SV packages).
TB ?= aes
SIM ?= icarus
TOPLEVEL_LANG = verilog
RTL = ../rtl
PKG = ../../rtl
SRCS_aes = $(PKG)/crypto/aes_pkg.sv $(RTL)/aes256_r3.sv
TOP_aes  = aes256_r3
SRCS_sha = $(PKG)/security_pkg.sv $(RTL)/sha256_r3.sv
TOP_sha  = sha256_r3
SRCS_det = $(RTL)/detector_r3.sv
TOP_det  = detector_r3
SRCS_fd = $(RTL)/detector_r3.sv $(RTL)/fsm_r3.sv fd_top.sv
TOP_fd  = fd_top
SRCS_core = $(PKG)/security_pkg.sv $(PKG)/crypto/aes_pkg.sv $(RTL)/aes256_r3.sv 	$(RTL)/sha256_r3.sv $(RTL)/hkdf_r3.sv $(RTL)/ro_bank_r3.sv $(RTL)/sensor_r3.sv 	$(RTL)/feat_r3.sv $(RTL)/detector_r3.sv $(RTL)/puf_r3.sv $(RTL)/fsm_r3.sv 	$(RTL)/rec_r3.sv $(RTL)/waster_r3.sv $(RTL)/xadc_r3.sv $(RTL)/r3_core.sv
TOP_core = r3_core
DEFS_core = -DR3_SIM
# without R3_SIM: the real DRP reader against a behavioural XADC (C-42)
SRCS_xadc = $(RTL)/xadc_r3.sv xadc_model.sv
TOP_xadc = xadc_r3
R3_PUF_LOG2 ?= 10
export R3_PUF_LOG2
# sim rings advance 31..47 counts/clk: a PUF sub-window must stay < 2^14 counts (47 x 2^8 = 12032)
R3_PUF_SUB_LOG2 ?= 8
export R3_PUF_SUB_LOG2
R3_ENROL ?= 0
ifeq ($(TB),core)
COMPILE_ARGS += -Pr3_core.PUF_LOG2=$(R3_PUF_LOG2) -Pr3_core.PUF_SUB_LOG2=$(R3_PUF_SUB_LOG2) -Pr3_core.ENROL=$(R3_ENROL)
endif
VERILOG_SOURCES = $(CURDIR)/build_$(TB)/dut.v
TOPLEVEL = $(TOP_$(TB))
MODULE = test_$(TB)
COMPILE_ARGS += -g2012
SIM_BUILD = build_$(TB)/sim
COCOTB_HDL_TIMEUNIT = 1ns
COCOTB_HDL_TIMEPRECISION = 1ps
export R3_VECTORS ?= $(CURDIR)/vectors.json
export R3_TB_RESULT ?= $(CURDIR)/result_$(TB).json

include $(shell cocotb-config --makefiles)/Makefile.sim

# after the include: the first rule in this file must not become the default goal
$(CURDIR)/build_$(TB)/dut.v: $(SRCS_$(TB))
	mkdir -p build_$(TB)
	sv2v $(DEFS_$(TB)) -I $(PKG) -I $(RTL) $(SRCS_$(TB)) > $@
