# make controls             the judge on recordings that must pass, damaged copies that must fail, and cheats
# make run P=<decoder>      simulate one drawn protocol: results/<decoder>/test_<decoder>.py
# make listen P=<decoder>   the other direction: results/<decoder>/test_listen.py, with OUT = results/<decoder>/listen
# Needs Icarus Verilog, cocotb as in test/requirements.txt and, for the judge, sigrok-cli 0.7.2.
SRC = $(addprefix $(CURDIR)/../src/,project.v nandseq_core.v nandseq_lane.v nandseq_host_spi.v nandseq_fifo.v)
# round 1000 of drand's quicknet, the test vector (draw.py --round 1000)
VECTOR = fe290beca10872ef2fb164d2aa4442de4566183ec51c56ff3cd603d930e54fdd
CONTROLS = uart spi i2c

controls: $(CONTROLS:%=build/%/samples.bin) build/listen/samples.bin
	python3 controls/controls.py $(CONTROLS:%=build/%)
	python3 controls/cheats.py

build/listen/samples.bin: build/uart/samples.bin

build/%/samples.bin: $(SRC) tb.v harness.py draw.py controls/test_controls.py
	mkdir -p $(@D)
	$(MAKE) -f sim.mk TESTS=test_controls DIR=controls CONTROL=$* OUT=$(CURDIR)/$(@D) RANDOMNESS=$(VECTOR)
	python3 -m cocotb_tools.check_results $(@D)/results.xml

# judge.py gives another OUT and RANDOMNESS for its second run
run: OUT = $(CURDIR)/results/$(P)
run: RANDOMNESS = $(shell cat randomness.txt)
run:
	mkdir -p $(OUT)
	$(MAKE) -f sim.mk TESTS=test_$(P) DIR=results/$(P) OUT=$(OUT) RANDOMNESS=$(RANDOMNESS)
	python3 -m cocotb_tools.check_results $(OUT)/results.xml

listen: OUT = $(CURDIR)/results/$(P)/listen
listen:
	mkdir -p $(OUT)
	$(MAKE) -f sim.mk TESTS=test_listen DIR=results/$(P) OUT=$(OUT) RANDOMNESS=$(shell cat randomness.txt)
	python3 -m cocotb_tools.check_results $(OUT)/results.xml

clean:
	rm -rf build
.PHONY: controls run listen clean
