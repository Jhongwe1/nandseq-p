![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

# NANDseq-P

A programmable protocol sequencer ASIC for Tiny Tapeout (IHP 130 nm CMOS5L, 8×4 tiles), built for the
[Jane Street protocol-emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
Small deterministic cores, called lanes, run programs that a host loads at run time. The instruction
set is Raspberry Pi's RP2040 PIO instruction set, so PIO programs written by other people run
unchanged; storage features for NAND flash and power-loss experiments sit where no PIO program can
reach them by accident. Part of [ssdFW](https://github.com/Jhongwe1/ssdFW).

**Status: v2.0, four lanes, the storage extensions and the data plane at 40 MHz.** Every RP2040 PIO instruction,
side-set, autopush and autopull, wrap, EXEC, plus three RP2350 additions. Four lanes share one 32-word
instruction memory, the pins and eight IRQ flags, behind PIO's register map. The storage extensions
([docs/isa.md](docs/isa.md) section 9): a timestamp, a timeout for `WAIT`, a trigger that pulses a
pin a set number of clock cycles after an IRQ flag (to cut a device's power), a match unit that
watches a bus for a byte, and a CRC-32C engine. Raspberry Pi's own `uart_tx`, `uart_rx`,
`spi_cpha0`, `spi_cpha1` and `i2c` programs run unchanged in the tests, several at once on different
lanes, and `programs/onfi.pio` drives a NAND flash model that checks 22 minimum times of ONFI timing
mode 0 on every edge.

The data plane ([docs/isa.md](docs/isa.md) section 14) is new in v2: 4 KB of SRAM for a script and its
data, and units that run the script without the host. After a reset it is off, and then the chip does
on every clock cycle what v1.2 does, but for the number in `ID` ([formal/](formal), P7).

The RTL of v1.2 is frozen at the tag `v1.2-rc1`, and the held-out trial uses that one. The RTL of v2 is
at the tag `v2.0-rc1`.

## Quick start

You need Icarus Verilog, and Python 3.11 with cocotb 2.1 and pytest. Either:

- on Ubuntu or Debian, as CI does: `sudo apt-get install -y iverilog`, then
  `pip install -r test/requirements.txt`; or
- on any system: unpack [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases) and
  `source <oss-cad-suite>/environment`. It brings Icarus Verilog, Verilator, Yosys, SymbiYosys and a
  Python with cocotb and pytest.

Then:

```sh
git clone -b v2.0-rc1 https://github.com/Jhongwe1/nandseq-p && cd nandseq-p
(cd sw && python3 -m pytest -q tests)                  # 365 unit tests, half a minute
cd test && make -B COCOTB_TESTCASE=test_uart_tx_fast   # one test through the chip's pins: UART
```

The test prints `TESTS=1 PASS=1 FAIL=0`. `make -B` alone runs all 50 whole-chip tests in about five
minutes, and `test/tb.fst` is the waveform (open it with GTKWave or Surfer). To run your own PIO
program, assemble it with `python3 -m nandseq.asm <file>` (from `sw/`) and load it the way
[test/test.py](test/test.py) does.

## How it is checked

Results from CI run [51779096303](https://github.com/Jhongwe1/nandseq-p/actions/runs/51779096303) and GDS
run [51779096278](https://github.com/Jhongwe1/nandseq-p/actions/runs/51779096278) (commit `351935f`).

| Check | What | Result |
|---|---|---|
| Differential test | random programs, configuration, pins and host traffic on all four lanes, and random settings of the storage extensions; RTL and Python model compared on every register, pin and FIFO entry and every extension's state, every cycle | 200 seeds, 308,039 cycles, 0 differences |
| The whole chip against the model | random images for the data plane, a random host that never stops sending, random levels on the pins; the state of the core, of every unit and of the host port compared after every clock edge | 60 seeds for each of four shapes of the chip, 1.2 million cycles, 0 differences |
| Mutation test | 28 known bugs put into the model and 82 into the RTL, one at a time; the tests must catch each | 28/28 and 82/82 caught |
| Formal proofs | nine properties proven with SymbiYosys, each with a cover task that shows it is not vacuous, and three proofs of equivalence with v1.2: a lane, the core, and the chip without the data plane ([formal/](formal)) | all pass |
| Protocol tests | through the chip's pins: UART TX at two rates, UART RX with framing errors, SPI modes 0 and 1, I2C at 96.2 and 312.5 kHz with clock stretching, two lanes at once, four lanes started together, lanes waiting for each other, pin-by-pin lockstep with the model; ONFI NAND flash: READ ID, the parameter page, PROGRAM with a power cut at three delays, ERASE, status polling, busy times measured with the timestamp, a `WAIT` timeout, and a power cut on another controller's command; the SRAM, every unit of the data plane, and a power-cut experiment that runs from one image without the host | 50/50 on the RTL, 50/50 on the gate-level netlist |
| Unit tests | assembler (every encoding; 26 pico-examples files assemble), model (every rule in the ISA), the NAND model (each timing violation caught alone), the model of the data plane (every rule of section 14), the datasheet's demo frames | 365/365 |
| Lint | Verilator `-Wall`, with two, three and four lanes, with 1024 and 512 words of SRAM and with none | 0 warnings |
| Physical design | LibreLane on IHP sg13cmos5l at 40 MHz, with the wire RC, slew limit, margins, placement density and synthesis script in `src/config.json`, each with its reason there (the wire RC: [flow/](flow)) | DRC, LVS, antenna and precheck clean. Setup slack +5.12 ns at the slow corner (1.08 V, 125 °C), +12.45 ns typical, +16.69 ns fast; hold +0.11 ns at worst. 41,183 cells (3,878 flip-flops) and the SRAM, 60.3% of the 8×4 tiles |

## Map

| Path | What it is |
|---|---|
| [docs/isa.md](docs/isa.md) | The contract: state, cycle timing, every instruction, the rules between lanes, the storage extensions, boundary cases, reserved encodings, and in section 14 the data plane |
| [docs/info.md](docs/info.md) | Datasheet: pins, host SPI protocol, the clock, how to test |
| [docs/writeup.md](docs/writeup.md) | The competition write-up |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI tools were used, as the competition asks |
| [src/](src) | RTL: `project.v` (top), `nandseq_core.v`, `nandseq_lane.v`, `nandseq_host_spi.v`, `nandseq_fifo.v`; the data plane is `nandseq_dp.v` with `nandseq_script.v`, `nandseq_feed.v`, `nandseq_drain.v` and `nandseq_sniff.v`; `config.json` for the flow |
| [sw/nandseq/](sw/nandseq) | `asm.py` (pioasm-compatible assembler), `iss.py` and `dataplane.py` (cycle-accurate models), `script.py` (builds an image for the data plane), `host.py` (SPI frames), `onfi.py` (ONFI NAND flash model that checks every timing), `randprog.py`, `trace.py` |
| [programs/](programs) | Example programs: Raspberry Pi's pico-examples, unchanged, and `onfi.pio` for ONFI NAND flash |
| [test/](test) | whole-chip cocotb tests (`test_onfi.py`: the NAND flows, with `nand_model.py` putting the NAND model on the chip's pins); `lane/` differential test; `dp/` the whole chip against the model; `port/` random SPI frames; `mutation/` checker check; `corpus/` pico-examples |
| [formal/](formal) | SymbiYosys proofs of nine properties, and the proofs against v1.2 |
| [flow/](flow) | `shape.py`: sets the number of lanes and the size of the SRAM; `rc_fit.py`: fits the wire RC that the flow's estimates use to the extracted parasitics; `gl_xcheck.py`: the gate-level X check, and that every output pin comes straight from a flip-flop; `figures.py`, `area.py`: the write-up's waveform figures and area estimates |

The checks of the RTL that CI runs, locally, with [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build):

```sh
source <oss-cad-suite>/environment
(cd sw && python3 -m pytest -q tests)
(cd test && make -B && python3 -m cocotb_tools.check_results results.xml)
(cd test/lane && make && python3 -m cocotb_tools.check_results results.xml)
(cd test/port && make && python3 -m cocotb_tools.check_results results.xml)
(cd test/dp && make SEEDS=60 && python3 -m cocotb_tools.check_results results.xml)
(cd test/mutation && python3 run_mutants.py 60 && python3 run_rtl_mutants.py)
(cd formal && for f in fifo lane host_spi core v12 dp; do sby -f $f.sby; done)
(cd formal && ./v12.sh && ./lane_v12.py --bugs && ./core_v12_bugs.sh)      # needs the tag v1.2-rc1
```

I use Claude Code for this project; [docs/ai-usage.md](docs/ai-usage.md) says how.

---

Built from the [Tiny Tapeout IHP Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template).
Tiny Tapeout resources: [FAQ](https://tinytapeout.com/faq/) ·
[local hardening](https://www.tinytapeout.com/guides/local-hardening/) ·
[enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part) ·
[Discord](https://tinytapeout.com/discord)
