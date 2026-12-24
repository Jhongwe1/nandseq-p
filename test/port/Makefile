# The host port and the data plane against the model of BUF (docs/isa.md 14.11), random SPI frames.
#   make [BUF_AW=10|9|0] [SEEDS=20] [SEED0=1] [FRAMES=60]
# One seed replays with make SEEDS=1 SEED0=<seed>.
SIM ?= icarus
TOPLEVEL_LANG ?= verilog
BUF_AW ?= 10
export BUF_AW
export SEEDS ?= 20
export SEED0 ?= 1
export FRAMES ?= 60

ROOT = $(CURDIR)/../..
SIM_BUILD = sim_build/$(BUF_AW)
VERILOG_SOURCES = $(addprefix $(ROOT)/src/,nandseq_host_spi.v nandseq_dp.v nandseq_feed.v nandseq_drain.v nandseq_sniff.v nandseq_script.v) $(wildcard $(ROOT)/test/sram_model/*.v) $(CURDIR)/port_tb.v
COMPILE_ARGS += -DSIM -DFUNCTIONAL -Pport_tb.BUF_AW=$(BUF_AW)
TOPLEVEL = port_tb
COCOTB_TEST_MODULES = test_port

include $(shell cocotb-config --makefiles)/Makefile.sim
