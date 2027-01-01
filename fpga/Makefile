# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
#
# The chip on an FPGA board, with open-source tools only: Yosys, nextpnr and Apicula. All of them are in
# the OSS CAD Suite (2026-12-10 here): source its `environment` first.
#
#   make                the bitstream for BOARD: build/<board>-<lanes>/nandseq.fs. Fails if it is slower than 40 MHz
#   make load           into the FPGA, until its power goes; make flash: into the board's flash, for good
#   make netlist-test   the chip's own tests (test/) on the netlist that is in that bitstream; -j4 runs them side by side
#   make board-test     the whole board in simulation, from the USB serial port to a NAND that loses its power
#   make LANES=2 ...    a chip with two lanes: enough for the power-cut experiments, and half as large
#
# Another board needs three files in boards/, like tangnano20k's. SEED moves the placement: with another version of the tools
# another one may be needed, and with another computer as well: the result depends on it.
BOARD ?= acorn
LANES ?= 4
BUILD ?= build/$(BOARD)-$(LANES)
MHZ   := 40

YOSYS_SHARE = $(shell yosys-config --datdir)

# make WRONG=28 BUILD=build/wrong-28 ...: the chip with one of the planted mistakes of test/mutation in it. A test that it passes has not looked
SRC  := ../src
ifdef WRONG
SRC  := $(BUILD)/src
endif
CHIP := $(addprefix $(SRC)/,project.v nandseq_core.v nandseq_lane.v nandseq_host_spi.v nandseq_fifo.v nandseq_dp.v \
          nandseq_feed.v nandseq_drain.v nandseq_sniff.v nandseq_script.v)
SRAM := sram.v
TOP  := $(SRAM) text_host.v self_test.v top.v
include boards/$(BOARD).mk
.DEFAULT_GOAL := all
ifdef WRONG
$(CHIP): test/mistakes.py
	python3 test/mistakes.py plant $(WRONG) $(SRC)
endif

.PHONY: all load flash netlist-test board-test clean
all: $(BUILD)/nandseq.$(BITS)

# The chip stays a module of its own, so that its netlist can be taken out again and tested. ABC's script is one that finds
# less logic and shorter paths on the Gowin parts than the usual one
ABC ?= +&scorr;&sweep;&syn3;&syn3;&dch,-f;&if,{W},{D},{R},-v;&mfs
YOSYS_SCRIPT = scratchpad -set abc9.script "$(ABC)"; read_verilog $(DEFINES) $(CHIP) $(TOP) boards/$(BOARD).v; \
  chparam -set LANES $(LANES) nandseq_fpga; $(CHPARAM) hierarchy -top board; \
  setattr -mod -set keep_hierarchy 1 *tt_um_jhongwe1_nandseq*; $(SYNTH) -top board; \
  tee -q -o $(BUILD)/size.txt stat; write_json $(BUILD)/board.json
$(BUILD)/board.json: $(CHIP) $(TOP) boards/$(BOARD).v
	@mkdir -p $(BUILD)
	yosys -q -l $(BUILD)/yosys.log -p '$(YOSYS_SCRIPT)'

# test/ on the chip's netlist: yosys has models of the cells, but none of the block RAM
$(BUILD)/chip.v: $(BUILD)/board.json
	yosys -q -p 'read_json $<; write_verilog -noattr $(BUILD)/all.v'
	sed -E 's/^module \\\$$paramod[^ ]*\\tt_um_jhongwe1_nandseq[^ ]* /module tt_um_jhongwe1_nandseq /' $(BUILD)/all.v \
	  | awk '/^module tt_um_jhongwe1_nandseq /{p = 1} p{print} /^endmodule/{p = 0}' > $@.new
	@grep -q '^module tt_um_jhongwe1_nandseq ' $@.new && mv $@.new $@ && rm $(BUILD)/all.v

TESTS := $(shell sed -n 's/^COCOTB_TEST_MODULES *= *//p' ../test/Makefile | tr ',' ' ')
netlist-test: $(addprefix on-the-netlist-,$(TESTS))
	@grep -h '<testcase' $(foreach t,$(TESTS),$(BUILD)/$t.xml) | wc -l | xargs echo tests:
on-the-netlist-%: $(BUILD)/chip.v $(BUILD)/cells.v
	cd ../test && LANES=$(LANES) $(MAKE) LANES=$(LANES) FST=-none SIM_BUILD=$(CURDIR)/$(BUILD)/sim-$* COMPILE_ARGS="-DSIM -DFUNCTIONAL" \
	  COCOTB_RESULTS_FILE=$(CURDIR)/$(BUILD)/$*.xml COCOTB_TEST_MODULES=$* \
	  VERILOG_SOURCES="$(CURDIR)/$(BUILD)/cells.v $(CURDIR)/$(BUILD)/chip.v $(CURDIR)/../test/tb.v"
	python3 -m cocotb_tools.check_results $(BUILD)/$*.xml

board-test:
	$(MAKE) -C test LANES=$(LANES)

clean:
	rm -rf build test/sim_build test/results.xml test/__pycache__
