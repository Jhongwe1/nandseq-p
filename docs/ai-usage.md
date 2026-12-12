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
