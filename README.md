![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# NANDseq-P

A programmable protocol sequencer ASIC for Tiny Tapeout (IHP 130 nm CMOS5L, 8×4 tiles), built for the
[Jane Street protocol-emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
Small deterministic cores, called lanes, run programs that a host loads at run time. The instruction
set is Raspberry Pi's RP2040 PIO instruction set, so PIO programs written by other people run
unchanged; storage features for NAND flash and power-loss experiments come next, in encodings PIO
leaves reserved. Part of [ssdFW](https://github.com/Jhongwe1/ssdFW).

**Status: ISA v1.1, four lanes at 40 MHz.** Every RP2040 PIO instruction, side-set, autopush and
autopull, wrap, EXEC, plus three RP2350 additions. Four lanes share one 32-word instruction memory,
the pins and eight IRQ flags, behind PIO's register map. Raspberry Pi's own `uart_tx`, `uart_rx`,
`spi_cpha0`, `spi_cpha1` and `i2c` programs run unchanged in the tests, several at once on different
lanes. Next: the NAND (ONFI) features.

## How it is checked

Results from CI run [49143411678](https://github.com/Jhongwe1/nandseq-p/actions/runs/49143411678) and GDS
run [49143411588](https://github.com/Jhongwe1/nandseq-p/actions/runs/49143411588) (commit `7f430cb`).

| Check | What | Result |
|---|---|---|
| Differential test | random programs, configuration, pins and host traffic on all four lanes; RTL and Python model compared on every register, pin and FIFO entry, every cycle | 200 seeds, 307,341 cycles, 0 differences. CI also runs 2,000 new seeds every night |
| Mutation test | 15 known bugs put into the model one at a time; the differential test must catch each | 15/15 caught |
| Formal proofs | five properties proven by k-induction with SymbiYosys, each with a cover task that shows it is not vacuous ([formal/](formal)) | 4/4 proofs pass |
| Protocol tests | through the chip's pins: UART TX at two rates, UART RX with framing errors, SPI modes 0 and 1, I2C at 100 and 400 kHz with clock stretching, two lanes at once, four lanes started together, lanes waiting for each other, pin-by-pin lockstep with the model | 15/15 on the RTL, 15/15 on the gate-level netlist |
| Unit tests | assembler (every encoding; 26 pico-examples files assemble), model (every rule in the ISA), the datasheet's demo frames | 130/130 |
| Lint | Verilator `-Wall`, with four lanes and with two | 0 warnings |
| Physical design | LibreLane on IHP sg13cmos5l at 40 MHz, with the wire RC, slew limit and margins in `src/config.json` (why: [flow/](flow)) | DRC, LVS, antenna and precheck clean. Setup slack +1.41 ns at the slow corner (1.08 V, 125 °C), +9.79 ns typical, +14.63 ns fast; hold +0.15 ns at worst. 43,789 cells (3,029 flip-flops), 48.8% of the 8×4 tiles |

## Map

| Path | What it is |
|---|---|
| [docs/isa.md](docs/isa.md) | The ISA v1.1 contract: state, cycle timing, every instruction, the rules between lanes, boundary cases, reserved encodings |
| [docs/info.md](docs/info.md) | Datasheet: pins, host SPI protocol, the clock, how to test |
| [docs/writeup.md](docs/writeup.md) | The competition write-up |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI tools were used, as the competition asks |
| [src/](src) | RTL: `project.v` (top), `nandseq_core.v`, `nandseq_lane.v`, `nandseq_host_spi.v`, `nandseq_fifo.v`; `config.json` for the flow |
| [sw/nandseq/](sw/nandseq) | `asm.py` (pioasm-compatible assembler), `iss.py` (cycle-accurate model), `host.py` (SPI frames), `randprog.py`, `trace.py` |
| [programs/](programs) | Example programs (Raspberry Pi pico-examples, unchanged) |
| [test/](test) | whole-chip cocotb tests; `lane/` differential test; `mutation/` checker check; `corpus/` pico-examples |
| [formal/](formal) | SymbiYosys proofs of five properties |
| [flow/](flow) | `rc_fit.py`: fits the wire RC that the flow's estimates use to the extracted parasitics |

Run everything locally with [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build):

```sh
source <oss-cad-suite>/environment
(cd sw && python3 -m pytest -q tests)
(cd test && make -B && python3 -m cocotb_tools.check_results results.xml)
(cd test/lane && make && python3 -m cocotb_tools.check_results results.xml)
(cd test/mutation && python3 run_mutants.py 40)
(cd formal && for f in fifo lane host_spi core; do sby -f $f.sby; done)
```

AI tools help with this project; [docs/ai-usage.md](docs/ai-usage.md) says how.

---

Built from the [Tiny Tapeout IHP Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template).
Tiny Tapeout resources: [FAQ](https://tinytapeout.com/faq/) ·
[local hardening](https://www.tinytapeout.com/guides/local-hardening/) ·
[enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part) ·
[Discord](https://tinytapeout.com/discord)
