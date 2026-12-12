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
| ISA decisions D1-D6 (`isa.md` section 12) | proposed and wrote them down with reasons | reviewed; can veto |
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
