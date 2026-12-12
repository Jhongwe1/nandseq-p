![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# NANDseq-P

A programmable protocol sequencer ASIC for Tiny Tapeout (IHP 130 nm CMOS5L, 8×4 tiles), built for the
[Jane Street protocol-emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
Small deterministic cores, called lanes, run programs that a host loads at run time. The instruction
set is Raspberry Pi's RP2040 PIO instruction set, so PIO programs written by other people run
unchanged; storage features for NAND flash and power-loss experiments come next, in encodings PIO
leaves reserved. Part of [ssdFW](https://github.com/Jhongwe1/ssdFW).

**Status: ISA v1, one lane.** Every RP2040 PIO instruction, side-set, autopush and autopull, wrap, EXEC,
plus three RP2350 additions. Raspberry Pi's own `uart_tx`, `uart_rx`, `spi_cpha0` and `spi_cpha1`
programs run unchanged in the tests. Next: four lanes, then the NAND (ONFI) features.

## How it is checked

Results from CI run [48963830086](https://github.com/Jhongwe1/nandseq-p/actions/runs/48963830086)
(commit `97de8b3`).

| Check | What | Result |
|---|---|---|
| Differential test | random programs, configuration, pins and host traffic; RTL and Python model compared on every register, pin and FIFO entry, every cycle | 200 seeds, 304,373 cycles, 0 differences |
| Mutation test | 10 known bugs put into the model one at a time; the differential test must catch each | 10/10 caught |
| Protocol tests | UART TX (two rates), UART RX with framing errors, SPI modes 0 and 1, pin-by-pin lockstep with the model | 9/9 on the RTL. The gate-level rerun waits for the timing fix below |
| Unit tests | assembler (every encoding; 26 pico-examples files assemble) and model (every rule in the ISA) | 121/121 |
| Lint | Verilator `-Wall` | 0 warnings |
| Physical design | LibreLane on IHP sg13cmos5l, GDS run [48963830017](https://github.com/Jhongwe1/nandseq-p/actions/runs/48963830017) | DRC, LVS and antenna clean. Setup timing fails at the slow corner (1.08 V, 125 °C): −4.90 ns at 60 MHz, so about 46 MHz there; the typical corner has +3.05 ns. 17,865 cells, 19.8% of the 8×4 tiles. Being fixed |

## Map

| Path | What it is |
|---|---|
| [docs/isa.md](docs/isa.md) | The ISA v1 contract: state, cycle timing, every instruction, boundary cases, reserved encodings |
| [docs/info.md](docs/info.md) | Datasheet: pins, host SPI protocol, how to test |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI tools were used, as the competition asks |
| [src/](src) | RTL: `project.v` (top), `nandseq_core.v`, `nandseq_lane.v`, `nandseq_host_spi.v`, `nandseq_fifo.v` |
| [sw/nandseq/](sw/nandseq) | `asm.py` (pioasm-compatible assembler), `iss.py` (cycle-accurate model), `host.py` (SPI frames), `randprog.py`, `trace.py` |
| [programs/](programs) | Example programs (Raspberry Pi pico-examples, unchanged) |
| [test/](test) | whole-chip cocotb tests; `lane/` differential test; `mutation/` checker check; `corpus/` pico-examples |

Run everything locally with [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build):

```sh
source <oss-cad-suite>/environment
(cd sw && python -m pytest -q tests)
(cd test && make -B && python -m cocotb_tools.check_results results.xml)
(cd test/lane && make && python -m cocotb_tools.check_results results.xml)
(cd test/mutation && python run_mutants.py 40)
```

AI tools help with this project; [docs/ai-usage.md](docs/ai-usage.md) says how.

---

Built from the [Tiny Tapeout IHP Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template).
Tiny Tapeout resources: [FAQ](https://tinytapeout.com/faq/) ·
[local hardening](https://www.tinytapeout.com/guides/local-hardening/) ·
[enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part) ·
[Discord](https://tinytapeout.com/discord)
