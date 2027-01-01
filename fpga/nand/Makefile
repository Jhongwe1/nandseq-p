# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
#
# The NAND flash that fits into the FPGA (nand.v), against the model in C that it has to be the same as (cosim/onfi.c, cosim/array.c)
#
#   make random      a random host with random power cuts, on both of them side by side: the same answer on every clock cycle. TIMES=other: another flash
#   make netlist     the same with what Yosys makes of it for the Acorn: LUTs, flip-flops and block RAMs
#   make mistakes    that comparison with one mistake at a time in nand.v: each one has to be noticed. Two minutes
#   make run NAME=   the chip's RTL runs an experiment of questions.txt with this flash, and the model in C gets the same pins. The answer has to be the one in
#                    answers.txt. 201-cuts and 2000-cuts take seconds, million-cuts two and a half hours. every-bit is the question of zero.txt: a minute
#   make run WRONG_FLASH=1 B=build/wrong NAME=   the same with a flash that has one mistake: a cell whose moment is just the limit has changed, too. That is one of 16,777,216
#   make board-test  the whole board of boards/acorn.v in simulation: question zero, and the two short experiments, over its serial port
B ?= build
ifdef WRONG_FLASH
NAND := build/wrong.v
endif
COSIM := ../../cosim
VERILATOR ?= verilator
FIRST ?= 1
FLASHES ?= 200

MODEL := $(addprefix $(B)/,onfi.o array.o keel/sim/nand.o keel/sim/rng.o)
$(B)/%.o: $(COSIM)/%.c
	@mkdir -p $(@D)
	$(CC) -std=c11 -O2 -Wall -Wextra -I$(COSIM) -I$(COSIM)/keel/include -c $< -o $@

# Another flash: other cells, other times, and it remembers four blocks. TIMES=other
TIMES ?= usual
ifeq ($(TIMES),other)
PARAMETERS := SEED=20270101 T_WB=100 T_R=1230 T_PROG=7130 T_BERS=12345 T_RST=777 T_POR=1990 KEEP_W=2
endif
NAND ?= nand.v
build/wrong.v: nand.v
	@mkdir -p $(@D)
	sed "s/{1'b0, b\[63:40\]} < limit;/{1'b0, b[63:40]} <= limit;/" $< > $@
	! cmp -s $< $@

R ?= $(B)/random-$(TIMES)
CELLS ?=
$(R)/random: $(NAND) $(CELLS) test/random.cpp test/beside.h $(MODEL)
	@mkdir -p $(@D)
	$(VERILATOR) --cc --exe --build -j 4 -O3 --x-assign unique --x-initial unique -Wno-fatal -Wno-WIDTH -DSIM --top-module fpga_nand --prefix Vflash \
	  $(addprefix -G,$(PARAMETERS)) -CFLAGS "-std=c++17 -O2 -I$(abspath $(COSIM)) -I$(abspath $(COSIM))/keel/include $(addprefix -D,$(PARAMETERS))" \
	  --Mdir $(@D) -o random $(CELLS) $(NAND) test/random.cpp $(abspath $(MODEL)) > $(@D)/verilator.log 2>&1 || { cat $(@D)/verilator.log; exit 1; }

# The chip's RTL and the flash, and the host of the co-simulation
CHIP := $(addprefix ../../src/,project.v nandseq_core.v nandseq_lane.v nandseq_host_spi.v nandseq_fifo.v nandseq_dp.v nandseq_feed.v nandseq_drain.v \
          nandseq_sniff.v nandseq_script.v) ../sram.v
$(B)/image/image: $(NAND) $(CHIP) test/chip_and_flash.v test/image.cpp test/beside.h $(MODEL) $(B)/host.o
	@mkdir -p $(@D)
	$(VERILATOR) --cc --exe --build -j 4 -O3 --no-assert --x-assign fast --x-initial fast -Wno-fatal -Wno-WIDTH -DSIM --top-module chip_and_flash --prefix Vboth \
	  -CFLAGS "-std=c++17 -O3 -I$(abspath $(COSIM)) -I$(abspath $(COSIM))/keel/include" --Mdir $(@D) -o image \
	  $(NAND) $(CHIP) test/chip_and_flash.v test/image.cpp $(abspath $(MODEL) $(B)/host.o) > $(@D)/verilator.log 2>&1 || { cat $(@D)/verilator.log; exit 1; }
NAME ?= 201-cuts
ZERO := $(filter every-bit,$(NAME))
run: $(B)/image/image
	$< $(if $(ZERO),zero,questions).txt $(NAME) $(B)/$(NAME).txt $(if $(WRONG_FLASH),wrong-flash)
	grep '^$(NAME) ' answers$(if $(ZERO),-zero,$(if $(WRONG_FLASH),-wrong-flash)).txt | cmp - $(B)/$(NAME).txt

BOARD := build/acorn-nand
$(B)/netlist.v: nand.v ../boards/acorn.mk
	@mkdir -p $(B)
	yosys -q -p "read_verilog nand.v; $$($(MAKE) -s -C .. BOARD=acorn NAND=1 synth-command) -top fpga_nand; write_verilog -noattr $@"
netlist: $(B)/netlist.v
	$(MAKE) -C .. BOARD=acorn NAND=1 BUILD=$(BOARD) $(BOARD)/cells.v
	$(MAKE) random NAND=$(B)/netlist.v CELLS=../$(BOARD)/cells.v R=$(B)/random-netlist FLASHES=$(FLASHES)

board-test:
	$(MAKE) -C .. BOARD=acorn NAND=1 BUILD=$(BOARD) $(BOARD)/sim-rtl/board
	sh test/board.sh ../$(BOARD)/sim-rtl/board 40

.PHONY: random netlist mistakes run board-test clean
random: $(R)/random
	$< $(FIRST) $(FLASHES)

mistakes:
	python3 test/mistakes.py

clean:
	rm -rf $(B)
