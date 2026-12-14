# How AI tools were used

The competition asks entrants to describe their use of AI tools. This page is kept as the work
happens, not written from memory at the end.

## Tools

- **Claude Code** (Anthropic), model Claude Opus 5.5, running on the author's MacBook with access to
  this repository, a terminal and the local simulators. No other AI tool was used.
- Non-AI tools: Icarus Verilog, Verilator, Yosys, cocotb, pytest, the Tiny Tapeout GitHub Actions
  flow (LibreLane, KLayout, Magic, Netgen), all from OSS CAD Suite or the Tiny Tapeout template.

## Who did what

| Part | AI | Author (Chung-Wei Lan) |
|---|---|---|
| Goals and scope (a PIO-compatible sequencer for storage protocols) | proposed options | chose, and delegated design decisions to the AI with the reasoning recorded |
| ISA decisions D1-D10 (`isa.md` section 12) | proposed and wrote them down with reasons | reviewed; can veto |
| RTL, model, assembler, tests, documents | wrote them | reviews, runs the tests, owns the result |
| Verification method (differential test, mutation test, protocol tests) | designed and built | reviewed |
| What goes public, and when | — | decides |

Every number in the documents comes from a test or tool run recorded in the commit that adds it, not
from the AI's memory.

## Log

| Date | What the AI did | How it was checked |
|---|---|---|
| 2026-12-11 | Spike: one lane with four instructions, SPI loader, UART TX test, Tiny Tapeout flow bring-up; ISA v0 | cocotb on RTL and gate level; Actions run 48784897358 (GDS, precheck, gate-level 4/4) |
| 2026-12-12 | ISA v1 (`isa.md`), checked clause by clause against the RP2040 and RP2350 datasheets, chapter on PIO; the assembler syntax follows pioasm's grammar file (`parser.yy`), read as a reference | assembler output equals the pioasm output printed in the RP2040 datasheet; 26 pico-examples files assemble |
| 2026-12-12 | Python model of the core (`iss.py`), 36 rule tests | pytest |
| 2026-12-12 | RTL for the full one-lane ISA, host port v1, whole-chip tests with unmodified pico-examples programs | Verilator `-Wall` clean; 9/9 cocotb tests |
| 2026-12-12 | Differential test and mutation test | 200 seeds × 1,500 cycles agree; 10/10 mutants caught. The mutation test first caught 8/10: two gaps in the random generator (STATUS thresholds, bidirectional pin read-back), fixed by biasing the generator, then 10/10 |
| 2026-12-12 | One model bug found by its own tests: a forced instruction sent while the lane ran was dropped without setting FORCE_ERR | fixed in the model before the RTL was written |
| 2026-12-12 | CI found a bug in the mutation test itself: in CI every mutant failed to build (the lane Makefile used `$(PWD)`, which a child process inherits from its parent), and the script counted build failures as misses, so CI reported 0/10. Fixed with `$(CURDIR)`, one temporary copy per mutant, and a separate ERROR verdict | first CI run 48963423538: 0/10; after the fix, CI run 48963830086: 10/10 caught, 0 missed, 0 errors |
| 2026-12-13 | Found why the v1 GDS run failed timing: the flow repaired setup only against wire estimates made before routing (the post-route repair step is off by default) and never buffered long wires, so the slow corner was never repaired. Ran the Tiny Tapeout flow locally (same LibreLane, in Docker) to try fixes without waiting for CI | the local run of the unchanged v1 reproduced CI exactly: −4.8969 ns, TNS −1306.1 ns |
| 2026-12-13 | ISA v1.1: four lanes, PIO's register map, a prefetched instruction register and an early divider tick (timing only), `PAD_OEINV` | differential test 200 seeds × 1,500 cycles with four lanes: 0 differences, and the prefetch invariant checked every cycle; mutation test 15/15 (5 new multi-lane bugs); 15/15 whole-chip tests |
| 2026-12-13 | Formal proofs (SymbiYosys, k-induction) of five properties, written into the RTL under `ifdef FORMAL` | all four proofs and their cover tasks pass. The first lane proof failed: the solver found a host push and a flag clear on the same cycle, which the core's bus cannot issue; the core's guarantee became an explicit assumption of the lane proof |
| 2026-12-13 | Ported Raspberry Pi's `pio_i2c.c` to the SPI host. The AI's first port came from memory of an older version without the `mov isr, null` after START, and reads came back shifted by one bit | the AI computed the expected wrong bytes by hand from PIO's rules (ISR count saturates at 32 while autopush is off), and the chip returned exactly those; the port was then redone line by line from the current source file, and all I2C tests pass. The chip was right; the AI's memory was not |
| 2026-12-13 | Corrected the diagnosis above: the main cause was the wire model. The IHP sg13cmos5l PDK leaves `LAYERS_RC` empty, so the estimates during placement and routing take wire capacitance from the tech LEF, about half of what OpenRCX extracts, and the repair steps saw no problem (+0.25 ns after global routing, −4.8 ns at signoff, two lanes). The AI fitted capacitance per layer from this design's routed DEF against its SPEF (least squares over every signal net) and put it in `src/config.json`. Upstream already had the report (IHP-Open-PDK issue 1282), with fits close to ours, so nothing was sent | extracted / estimated capacitance 1.94 with two lanes (27,231 nets) and 2.05 with four (44,609 nets), the same for short and long nets; resistance within 1 % of the LEF. With the fitted values, four lanes at 60 MHz went from −8.10 to −1.66 ns at the slow corner |
| 2026-12-13 | Clock. With honest wire estimates, four lanes missed the slow corner by 1.66 ns at 60 MHz. The AI tried 50 MHz with three flow settings; its first one (larger hold margins) added about 6,900 delay buffers and made detailed routing fail, which it then undid. The best 50 MHz result was −1.32 ns, on paths from the host bus registers (the register-read mux, and forced instructions into the prefetch and the pins): logic depth, not flow settings. The author chose 40 MHz (the demo board's 120 MHz divided by 3). At 40 MHz a different problem showed: the IHP cells allow 2.5 ns of slew, and minimum-size gates were left on long wires (one `a221oi_1` reached 4.9 ns of slew after routing). A 1 ns slew limit fixed it | local LibreLane runs with the Tiny Tapeout flow (the unchanged v1 had reproduced CI exactly): at 40 MHz setup +0.19 / +9.29 / +14.51 ns and hold +0.83 / +0.40 / +0.12 ns at the slow, typical and fast corners, 0 routing violations, 47,813 cells, 51 % of the tiles. 13 pins remain above the library's 2.5 ns slew limit, none on a failing path |
| 2026-12-13 | The gate-level test of the 40 MHz GDS run failed 1 of 15 tests: a register read returned X. The AI found the cause in the CI waveform, which holds every net of the netlist: one flop (lane 3's TX FIFO level, bit 1) was X from power-up to the end. Synthesis had merged the synchronous reset into the flop's D logic in a form that gives 0 during reset whatever the flop holds, but X in simulation while the flop is X. The silicon would have reset; the simulation could not show it. The AI changed the reset to asynchronous assert and synchronous release (two flops), so every flop resets through its own reset pin (`isa.md` D10) | the failure reproduced locally in 4 seconds (same test, same simulated time, 29,425 ns). The flop's D input was traced through the netlist, and its inputs during reset read from the CI waveform. After the change: lint clean; 15/15 whole-chip tests with the same simulated time per test as before; formal 4/4; differential 200 seeds, 307,341 cycles; mutation 15/15; 15/15 gate-level tests on a Yosys netlist, with no net X after reset. The local LibreLane run (on the previous design its slack values matched the CI run's exactly, every digit): every flop's reset pin is driven by the reset tree, 15/15 gate-level tests on the routed netlist with no net X after reset, and better timing because no D input carries the reset any more: setup +1.41 ns at the slow corner (was +0.19), worst hold +0.15 ns, 43,789 cells (was 47,813). The reset tree came out as a chain of 26 small buffers, 15.3 ns long at the slow corner; it meets recovery by 10.7 ns |
| 2026-12-14 | Read the CI GDS run of the reset change (commit `7f430cb`) and filled its numbers into the README and the write-up | GDS run 49143411588: every slack value equals the local run above, to the last digit; gate-level 15/15 on the routed netlist; precheck passes; DRC, LVS and antenna clean. The README's other numbers were read again from CI run 49143411678 |
