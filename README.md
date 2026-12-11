![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# NANDseq-P

A programmable protocol sequencer ASIC for Tiny Tapeout (IHP 130 nm CMOS5L, 8×4 tiles), built for the
[Jane Street protocol-emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
Small deterministic cores, called lanes, run programs that a host loads at run time. Every instruction takes
an exact number of cycles, so serial protocols and NAND-flash interface timing come from software, and a
Python model predicts the pins cycle by cycle.

**Status: spike.** One lane runs four instructions of ISA v0 (`JMP`, `OUT`, `PULL`, `SET`). It sends UART
correctly in simulation, and the RTL and the Python model agree on every pin, every cycle. Multiple lanes,
the full ISA and the NAND features come next. Part of [ssdFW](https://github.com/Jhongwe1/ssdFW).

| Path | What it is |
|---|---|
| [docs/info.md](docs/info.md) | Datasheet: pins, host SPI protocol, how to test |
| [src/](src) | RTL: `project.v` (top), `nandseq_lane.v`, `nandseq_host_spi.v`, `nandseq_fifo.v` |
| [sw/nandseq/](sw/nandseq) | `isa.py` (assembler), `iss.py` (cycle-accurate model) |
| [test/test.py](test/test.py) | cocotb tests, RTL and gate level: UART at two rates, RTL vs model lockstep, FIFO overflow |

Run the tests locally with [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build):

```sh
source <oss-cad-suite>/environment
cd test && make -B && python -m cocotb_tools.check_results results.xml
```

AI tools help with this project; the write-up will describe how, as the competition asks.

---

Built from the [Tiny Tapeout IHP Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template).
Tiny Tapeout resources: [FAQ](https://tinytapeout.com/faq/) ·
[local hardening](https://www.tinytapeout.com/guides/local-hardening/) ·
[enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part) ·
[Discord](https://tinytapeout.com/discord)
