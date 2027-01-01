# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
# make: fpga/top.v with everything in it, in simulation (test_board.py, test_board_tool.py). make LANES=2: with two lanes.
SIM ?= icarus
TOPLEVEL_LANG = verilog
LANES ?= 4
export LANES
SIM_BUILD = sim_build/lanes$(LANES)
SRC = $(CURDIR)/../../src
VERILOG_SOURCES = $(addprefix $(SRC)/,project.v nandseq_core.v nandseq_lane.v nandseq_host_spi.v nandseq_fifo.v nandseq_dp.v \
                    nandseq_feed.v nandseq_drain.v nandseq_sniff.v nandseq_script.v) \
                  $(addprefix $(CURDIR)/../,sram.v text_host.v self_test.v top.v) $(CURDIR)/board_tb.v
COMPILE_ARGS = -DSIM -Pboard_tb.LANES=$(LANES)
TOPLEVEL = board_tb
COCOTB_TEST_MODULES ?= test_board,test_board_tool
include $(shell cocotb-config --makefiles)/Makefile.sim
