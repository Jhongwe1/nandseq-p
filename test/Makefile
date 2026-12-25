# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
# How vvp writes the waveform, tb.fst. -fst: compact, 2 MB for test_buf.py. FST= writes VCD under the same name, 1.4 GB
# for that test. FST=-none writes no waveform, and is the fastest
FST ?= -fst
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = project.v nandseq_core.v nandseq_lane.v nandseq_host_spi.v nandseq_fifo.v nandseq_dp.v \
                  nandseq_feed.v nandseq_drain.v nandseq_sniff.v nandseq_script.v sram_bb.v

# IHP's behavioural models of the SRAM macros BUF can use (from the PDK's sg13cmos5l_sram/verilog),
# for RTL and gate-level simulation; SIM keeps src/sram_bb.v's black boxes out. FUNCTIONAL picks the
# models without timing checks: with them, Icarus 12 (Ubuntu's, so CI's) reads only X from the SRAM.
SRAM_MODEL = $(addprefix $(PWD)/sram_model/,RM_IHPSG13_1P_1024x32_c2_bm_bist.v RM_IHPSG13_1P_512x32_c2_bm_bist.v RM_IHPSG13_1P_core_behavioral_bm_bist.v)
VERILOG_SOURCES += $(SRAM_MODEL)
COMPILE_ARGS += -DSIM -DFUNCTIONAL

ifneq ($(GATES),yes)

# RTL simulation. On the command line, LANES=3 builds a chip with three lanes, and BUF_AW=9 or 0 builds BUF
# with 512 words or not at all, instead of project.v's defaults. The tests find out by themselves (build.py),
# but a chip without BUF needs COCOTB_TEST_MODULES=test,test_onfi,test_nobuf.
SIM_BUILD				= sim_build/rtl$(if $(LANES),_lanes$(LANES))$(if $(BUF_AW),_buf$(BUF_AW))
COMPILE_ARGS += $(if $(LANES),-DTB_LANES=$(LANES)) $(if $(BUF_AW),-DTB_BUF_AW=$(BUF_AW))
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test,test_onfi,test_buf,test_dp

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
