# SQRL Acorn CLE-215+: Xilinx XC7A200T-3FBG484E. nextpnr-xilinx and Project X-Ray are not in the OSS CAD Suite. They are in one container, and this was made in it:
#
#   docker run --rm -it -v $PWD:/work -w /work regymm/openxc7@sha256:35c910739e3a4b40850b85de31ebc8954985a66e982009f09123b70dbb0e75da make -C fpga BOARD=acorn
#
# The first time it makes nextpnr's database of this FPGA, too: one minute, 5 GB of memory, a file of 330 MB (and one of 1 GB that is not needed again).
#
# The chip's memory gets one block RAM for each of the four bytes of a word, so that the ninth bits are not used: others have seen that this nextpnr leaves those
# out (https://github.com/vignesh-nagarajan-vn/Chameleon-ASIC, fpga/acorn/README.md).
BITS    := bit
PART    := xc7a200tfbg484-3
SYNTH   := synth_xilinx -family xc7 -abc9 -nodsp -flatten
ABC     :=
DEFINES := -D RAM_BY_BYTE
SEED    ?= 1
NEXTPNR_XILINX ?= /nextpnr-xilinx
XRAY_DB ?= $(NEXTPNR_XILINX)/xilinx/external/prjxray-db/artix7
CHIPDB  ?= build/$(PART).bin

# make NAND=1 BUILD=build/acorn-nand ...: with the NAND of fpga/nand/ inside the FPGA
NAND    ?= 0
ifeq ($(NAND),1)
TOP     += $(wildcard nand/*.v)
CHPARAM := chparam -set NAND_INSIDE 1 board;
endif

$(CHIPDB):
	@mkdir -p $(@D)
	pypy3 $(NEXTPNR_XILINX)/xilinx/python/bbaexport.py --device $(PART) --bba $@.bba
	bbasm -l $@.bba $@.new
	mv $@.new $@

$(BUILD)/routed.fasm: $(BUILD)/board.json boards/$(BOARD).xdc | $(CHIPDB)
	nextpnr-xilinx --chipdb $(CHIPDB) --xdc boards/$(BOARD).xdc --json $< --fasm $@.new --write $(BUILD)/routed.json --freq $(MHZ) \
	  --seed $(SEED) --sdf $(BUILD)/delays.sdf -q -l $(BUILD)/nextpnr.log --timing-allow-fail
	python3 sta.py $(BUILD)/delays.sdf $(MHZ) $(BUILD)/routed.json
	mv $@.new $@

define BITSTREAM
fasm2frames --part $(PART) --db-root $(XRAY_DB) $< > $(@:.bit=.frames)
xc7frames2bit --part_file $(XRAY_DB)/$(PART)/part.yaml --part_name $(PART) --frm_file $(@:.bit=.frames) --output_file $@.new
mv $@.new $@
endef
$(BUILD)/nandseq.bit: $(BUILD)/routed.fasm
	$(BITSTREAM)

# The same bits but for the number by which the PLL divides 1,600 MHz. To see how much margin there is: make build/acorn-4/nandseq-32.bit has a clock of 50 MHz
# instead of 40
$(BUILD)/nandseq-%.fasm: $(BUILD)/routed.fasm
	python3 boards/acorn_divide.py $* < $< > $@.new
	mv $@.new $@
$(BUILD)/nandseq-%.bit: $(BUILD)/nandseq-%.fasm
	$(BITSTREAM)

$(BUILD)/cells.v: test/ramb18e1_body.v
	@mkdir -p $(BUILD)
	awk -v body=$< '/^module RAMB18E1 /{ram = 1} /^endmodule/ && ram{while ((getline l < body) > 0) print l; ram = 0} {print}' \
	  $(YOSYS_SHARE)/xilinx/cells_sim.v > $@

# The chip's RTL alone, for what a board should say: `build/acorn-4/ask/ask questions.txt`
$(BUILD)/ask/ask: test/ask_the_rtl.cpp sram.v $(CHIP)
	@mkdir -p $(@D)
	verilator --cc --exe --build -j 4 -O3 --x-assign fast --x-initial fast --no-assert -Wno-fatal -Wno-lint -Wno-style --top-module tt_um_jhongwe1_nandseq \
	  -GLANES=$(LANES) -GBUF_AW=10 -CFLAGS -O2 -DSIM -Mdir $(@D) -o ask $^

# The whole board in simulation, for the programs on the computer next to it: `build/acorn-4/sim-rtl/board /tmp/board`, and then
# `play.py questions.txt answers.txt --port /tmp/board --patience 30`. sim-netlist has the netlist of the bitstream in the place of the RTL
.PHONY: sims
sims: $(BUILD)/sim-rtl/board $(BUILD)/sim-netlist/board
VERILATE = verilator --cc --exe --build -j 4 -O3 --x-assign fast --x-initial fast --no-assert -Wno-fatal -Wno-lint -Wno-style -Wno-MULTIDRIVEN --top-module board \
  -CFLAGS -O2 -LDFLAGS -lutil -DSIM -Mdir $(@D) -o board test/behind_a_terminal.cpp $(BUILD)/cells.v test/acorn_clock.v
$(BUILD)/sim-rtl/board: $(BUILD)/cells.v $(CHIP) $(TOP) boards/acorn.v test/behind_a_terminal.cpp
	@mkdir -p $(@D)
	$(VERILATE) $(CHIP) $(TOP) boards/acorn.v
$(BUILD)/sim-netlist/board: $(BUILD)/cells.v $(BUILD)/board.json test/behind_a_terminal.cpp
	@mkdir -p $(@D)
	yosys -q -p 'read_json $(BUILD)/board.json; write_verilog -noattr $(BUILD)/all.v'
	$(VERILATE) $(BUILD)/all.v

load: $(BUILD)/nandseq.bit
	@echo "the card is at the other end of the internet: acorn.md says how to load it"; exit 1
