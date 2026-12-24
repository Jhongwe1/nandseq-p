# One cocotb run of the chip behind tb.v, recorded to $(OUT)/samples.bin.
#   make -f sim.mk DIR=<folder with the test> TESTS=<module> OUT=<absolute output folder> RANDOMNESS=<64 hex digits>
SIM = icarus
TOPLEVEL_LANG = verilog
SRC_DIR = $(CURDIR)/../src
VERILOG_SOURCES = $(addprefix $(SRC_DIR)/,project.v nandseq_core.v nandseq_lane.v nandseq_host_spi.v nandseq_fifo.v) $(CURDIR)/tb.v
COMPILE_ARGS = -I$(SRC_DIR)
TOPLEVEL = tb
COCOTB_TEST_MODULES = $(TESTS)
SIM_BUILD = $(OUT)/sim
COCOTB_RESULTS_FILE = $(OUT)/results.xml
COCOTB_PLUSARGS = +samples=$(OUT)/samples.bin
export OUT RANDOMNESS CONTROL
export PYTHONPATH := $(CURDIR)/$(DIR):$(CURDIR):$(PYTHONPATH)
export PYTHONDONTWRITEBYTECODE = 1
include $(shell cocotb-config --makefiles)/Makefile.sim
