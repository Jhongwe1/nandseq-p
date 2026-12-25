# The whole chip against the model (sw/nandseq/dataplane.py), every state bit on every clock cycle, with random
# images, a random host on the SPI pins and random levels on the others (docs/isa.md 14.11).
#   make [LANES=4..1] [BUF_AW=10|9] [SEEDS=40] [SEED0=1] [CYCLES=5000]
# One seed replays with make SEEDS=1 SEED0=<seed>. From 60 seeds on, the test also fails if one of the rare moments on its
# list never came.
SIM ?= icarus
TOPLEVEL_LANG ?= verilog
export LANES ?= 4
export BUF_AW ?= 10
export SEEDS ?= 40
export SEED0 ?= 1
export CYCLES ?= 5000

ROOT = $(CURDIR)/../..
SIM_BUILD = sim_build/$(LANES)_$(BUF_AW)
VERILOG_SOURCES = $(filter-out %/sram_bb.v,$(wildcard $(ROOT)/src/*.v)) $(wildcard $(ROOT)/test/sram_model/*.v) $(CURDIR)/dp_tb.v
COMPILE_ARGS += -DSIM -DFUNCTIONAL -Pdp_tb.LANES=$(LANES) -Pdp_tb.BUF_AW=$(BUF_AW)
TOPLEVEL = dp_tb
COCOTB_TEST_MODULES = test_lockstep

include $(shell cocotb-config --makefiles)/Makefile.sim
