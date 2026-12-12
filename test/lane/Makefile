# Differential test: the RTL core against the Python model, cycle by cycle.
#   make                      200 seeds (SEEDS, CYCLES, SEED0 and LANES can be changed)
#   make SEEDS=1 SEED0=1234   replay one seed
SIM ?= icarus
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(CURDIR)/../../src
VERILOG_SOURCES = $(SRC_DIR)/nandseq_core.v $(SRC_DIR)/nandseq_lane.v $(SRC_DIR)/nandseq_fifo.v $(CURDIR)/lane_tb.v
SIM_BUILD = sim_build/lanes$(LANES)
TOPLEVEL = lane_tb
COCOTB_TEST_MODULES = test_diff
export SEEDS ?= 200
export CYCLES ?= 1500
export SEED0 ?= 1
export LANES ?= 4
COMPILE_ARGS += -Plane_tb.LANES=$(LANES)
include $(shell cocotb-config --makefiles)/Makefile.sim
