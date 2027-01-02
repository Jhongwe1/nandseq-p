![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

# NANDseq-P

A programmable protocol sequencer ASIC for Tiny Tapeout (IHP 130 nm CMOS5L, 8×4 tiles), built for the
[Jane Street protocol-emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
Small deterministic cores, called lanes, run programs that a host loads at run time. The instruction
set is Raspberry Pi's RP2040 PIO instruction set, so PIO programs written by other people run
unchanged; storage features for NAND flash and power-loss experiments sit where no PIO program can
reach them by accident. Part of [ssdFW](https://github.com/Jhongwe1/ssdFW).

**Status: ISA v1.2, four lanes and the storage extensions at 40 MHz.** Every RP2040 PIO instruction,
side-set, autopush and autopull, wrap, EXEC, plus three RP2350 additions. Four lanes share one 32-word
instruction memory, the pins and eight IRQ flags, behind PIO's register map. The storage extensions
([docs/isa.md](docs/isa.md) section 9): a timestamp, a timeout for `WAIT`, a trigger that pulses a
pin a set number of clock cycles after an IRQ flag (to cut a device's power), a match unit that
watches a bus for a byte, and a CRC-32C engine. Raspberry Pi's own `uart_tx`, `uart_rx`,
`spi_cpha0`, `spi_cpha1` and `i2c` programs run unchanged in the tests, several at once on different
lanes, and `programs/onfi.pio` drives a NAND flash model that checks 22 minimum times of ONFI timing
mode 0 on every edge.

The RTL on this branch is frozen at the tag `v1.2-rc1`, and the held-out trial below runs on it. v2 adds
a data plane and is on the branch `v2-rc-4-1024`. It becomes the competition entry only if it passes
every check below before the deadline; otherwise v1.2 is the entry.

## Quick start

You need Icarus Verilog, and Python 3.11 with cocotb 2.1 and pytest. Either:

- on Ubuntu or Debian, as CI does: `sudo apt-get install -y iverilog`, then
  `pip install -r test/requirements.txt`; or
- on any system: unpack [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases) and
  `source <oss-cad-suite>/environment`. It brings Icarus Verilog, Verilator, Yosys, SymbiYosys and a
  Python with cocotb and pytest.

Then:

```sh
git clone https://github.com/Jhongwe1/nandseq-p && cd nandseq-p
(cd sw && python3 -m pytest -q tests)                  # 203 unit tests, a few seconds
cd test && make -B COCOTB_TESTCASE=test_uart_tx_fast   # one test through the chip's pins: UART
```

The test prints `TESTS=1 PASS=1 FAIL=0`. `make -B` alone runs all 23 whole-chip tests in about three
minutes, and `test/tb.fst` is the waveform (open it with GTKWave or Surfer). To run your own PIO
program, assemble it with `python3 -m nandseq.asm <file>` (from `sw/`) and load it the way
[test/test.py](test/test.py) does.

## How it is checked

Results from CI run [49624013266](https://github.com/Jhongwe1/nandseq-p/actions/runs/49624013266) and GDS
run [49624013140](https://github.com/Jhongwe1/nandseq-p/actions/runs/49624013140) (commit `f2c2dad`).

| Check | What | Result |
|---|---|---|
| Differential test | random programs, configuration, pins and host traffic on all four lanes, and random settings of the storage extensions; RTL and Python model compared on every register, pin and FIFO entry and every extension's state, every cycle | 200 seeds, 308,039 cycles, 0 differences. CI also runs 2,000 new seeds every night |
| Mutation test | 25 known bugs put into the model one at a time; the differential test must catch each | 25/25 caught |
| Formal proofs | six properties proven by k-induction with SymbiYosys, each with a cover task that shows it is not vacuous ([formal/](formal)) | 4/4 proofs pass |
| Protocol tests | through the chip's pins: UART TX at two rates, UART RX with framing errors, SPI modes 0 and 1, I2C at 96.2 and 312.5 kHz with clock stretching, two lanes at once, four lanes started together, lanes waiting for each other, pin-by-pin lockstep with the model; ONFI NAND flash: READ ID, the parameter page, PROGRAM with a power cut at three delays, ERASE, status polling, busy times measured with the timestamp, a `WAIT` timeout, and a power cut on another controller's command | 23/23 on the RTL, 23/23 on the gate-level netlist |
| Unit tests | assembler (every encoding; 26 pico-examples files assemble), model (every rule in the ISA), the NAND model (each timing violation caught alone), the datasheet's demo frames | 203/203 |
| Lint | Verilator `-Wall`, with four lanes and with two | 0 warnings |
| Physical design | LibreLane on IHP sg13cmos5l at 40 MHz, with the wire RC, slew limit, margins and placement density in `src/config.json`, each with its reason there (the wire RC: [flow/](flow)) | DRC, LVS, antenna and precheck clean. Setup slack +1.19 ns at the slow corner (1.08 V, 125 °C), +9.54 ns typical, +14.50 ns fast; hold +0.11 ns at worst. 45,072 cells (3,294 flip-flops), 51.9% of the 8×4 tiles |

## Map

| Path | What it is |
|---|---|
| [docs/isa.md](docs/isa.md) | The ISA v1.2 contract: state, cycle timing, every instruction, the rules between lanes, the storage extensions, boundary cases, reserved encodings |
| [docs/info.md](docs/info.md) | Datasheet: pins, host SPI protocol, the clock, how to test |
| [docs/writeup.md](docs/writeup.md) | The competition write-up |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI tools were used, as the competition asks |
| [src/](src) | RTL: `project.v` (top), `nandseq_core.v`, `nandseq_lane.v`, `nandseq_host_spi.v`, `nandseq_fifo.v`; `config.json` for the flow |
| [sw/nandseq/](sw/nandseq) | `asm.py` (pioasm-compatible assembler), `iss.py` (cycle-accurate model), `host.py` (SPI frames), `onfi.py` (ONFI NAND flash model that checks every timing), `randprog.py`, `trace.py` |
| [programs/](programs) | Example programs: Raspberry Pi's pico-examples, unchanged, and `onfi.pio` for ONFI NAND flash |
| [test/](test) | whole-chip cocotb tests (`test_onfi.py`: the NAND flows, with `nand_model.py` putting the NAND model on the chip's pins); `lane/` differential test; `mutation/` checker check; `corpus/` pico-examples |
| [formal/](formal) | SymbiYosys proofs of six properties |
| [heldout/](heldout) | A test registered before its result: a public random number drew eight protocols from a list of 44 that others wrote, and new AI sessions programmed them on the frozen RTL. sigrok's decoders judged them: [all eight pass](heldout/results/README.md), and by a stricter count six. Of the other 36, 35 pass too, and one is still running |
| [flow/](flow) | `rc_fit.py`: fits the wire RC that the flow's estimates use to the extracted parasitics; `gl_xcheck.py`: the gate-level X check; `figures.py`, `area.py`: the write-up's waveform figures and area estimates |

Every check that CI runs, locally, with [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build):

```sh
source <oss-cad-suite>/environment
(cd sw && python3 -m pytest -q tests)
(cd test && make -B && python3 -m cocotb_tools.check_results results.xml)
(cd test/lane && make && python3 -m cocotb_tools.check_results results.xml)
(cd test/mutation && python3 run_mutants.py 40)
(cd formal && for f in fifo lane host_spi core; do sby -f $f.sby; done)
```

I use Claude Code for this project; [docs/ai-usage.md](docs/ai-usage.md) says how.

---

Built from the [Tiny Tapeout IHP Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template).
Tiny Tapeout resources: [FAQ](https://tinytapeout.com/faq/) ·
[local hardening](https://www.tinytapeout.com/guides/local-hardening/) ·
[enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part) ·
[Discord](https://tinytapeout.com/discord)
