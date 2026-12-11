# NANDseq-P ISA v0 (draft)

Status: draft. The spike implements the subset marked below; the decisions at the end set the direction for
v1 (full ISA, assembler, four lanes), which replaces this page.

## Goals, in priority order

1. **Flexibility.** A protocol nobody planned for should need a new program, not new silicon.
2. **Determinism.** Every instruction takes an exact number of lane ticks. A Python model (the ISS) then
   predicts every pin on every cycle, which makes differential testing against the RTL possible and makes
   timing a property of the program that can be reviewed on paper.
3. **Storage-oriented features** for NAND flash (ONFI) and power-loss experiments: timeouts, timestamps,
   CRC, pattern match, and cycle-exact triggers.
4. **Fits 8×4 tiles** (about 1 mm², about 32 k cells) with room for several lanes.

## Machine model

| Part | v0 spike | v1 target |
|---|---|---|
| Lanes | 1 | 4 (D3) |
| Instruction memory | 32 × 16 flip-flops, reset to 0 (`JMP 0`) | 64 × 16 in two 32-word banks; each lane runs from one bank (D3) |
| Registers per lane | X, Y, OSR: 16 bits | X, Y, OSR, ISR: 32 bits (D2) |
| FIFOs per lane | TX (host to lane), 4 entries | TX and RX, 4 entries each |
| Clock | one lane tick every `CLKDIV` cycles (integer, 16 bits) | same, per lane |
| Pins | OUT and SET write `uo_out[6:0]`; JMP PIN reads `ui_in` | 24-pin space (8 in, 8 out, 8 bidirectional with per-pin output enable), per-lane mapping |
| Host | SPI target: load memory, write config, push TX, read status | adds RX reads and per-lane control |

## Encoding

16 bits: `[15:13]` opcode, `[12:8]` delay (v1: delay and side-set, split per lane), `[7:0]` operands.

| Opcode | Instruction | Operands `[7:0]` | Spike |
|---|---|---|---|
| 000 | `JMP cond, target` | cond[7:5]: always, !X, X--, !Y, Y--, X!=Y, PIN, !OSRE; target[4:0] in the window | yes |
| 001 | `WAIT pol, source, index` | polarity, source (pin, lane pin, IRQ), index | v1 |
| 010 | `IN source, n` | source (pins, X, Y, null, ISR, OSR, v1: TS, CRC), bit count | v1 |
| 011 | `OUT dest, n` | dest[7:5]: pins, X, Y, null (v1: pindirs, PC, ISR, EXEC); n[4:0], 0 = 16 | yes |
| 100 | `PUSH`/`PULL` | [7] 1 = PULL, [6] if-full / if-empty, [5] block | PULL only |
| 101 | `MOV dest, op, source` | v1 | v1 |
| 110 | `IRQ` | set, clear, wait; index | v1 |
| 111 | `SET dest, value` | dest[7:5]: pins, X, Y (v1: pindirs); value[4:0] | yes |

This is the RP2040 PIO's encoding (D1); the spike already uses it for its four instructions.
Instructions outside the spike run as a no-op that still takes 1 + delay ticks, and set a sticky `illegal` status bit.

## Timing rules

- An instruction takes **1 + delay** lane ticks. `JMP`, `OUT` and `SET` never stall.
- A blocking `PULL` on an empty FIFO **holds**: the PC stays, and the delay starts only after data arrives.
  v1 applies the same rule to `PUSH` on a full FIFO and to `WAIT`.
- Conditions use register values from before the tick (`JMP X--` tests X, then decrements it).
- `OUT PINS, n` writes the n bits it shifted out, zero-extended, to all `OUT_COUNT` pins. `SET PINS` does
  the same with its 5-bit value and `SET_COUNT`. Pin ranges wrap at 8.

## FIFO and error behavior

- A host push into a full TX FIFO is dropped and sets a sticky `overflow` bit. Data loss is never silent.
- A non-blocking `PULL` on an empty FIFO copies X into the OSR. A `PULL` with if-empty does nothing unless
  the OSR is empty (16 bits shifted out).
- RESTART returns the lane to its reset state and empties its FIFO.

## Reset and deselection

Every flip-flop has a defined reset value: PC 0, X = Y = 0, OSR empty, output pins 0, all bidirectional pins
inputs, instruction memory 0. When the Tiny Tapeout mux deselects the design it loses power, so the host
reloads the program after every selection; the SPI interface is the only way in.

## Storage features (v1 candidates)

| Feature | Use | Sketch |
|---|---|---|
| WAIT with timeout | NAND R/B# busy wait that must not hang | X counts down while waiting; `JMP !X` then branches to a timeout handler |
| Timestamp source | measure tR, tPROG, tBERS | `IN`/`MOV` from a free-running tick counter |
| CRC engine | ONFI parameter-page CRC-16, data checks | updated by every bit shifted through ISR or OSR |
| MATCH condition | poll a status register until a pattern appears | `JMP` condition: ISR equals a match register |
| Cycle-exact trigger | power-loss experiments: cut power N ticks after a NAND command | one lane raises a pin at an exact tick count after another lane's event |

## Decisions (2026-12-11)

The author asked for these to be decided on engineering grounds; the reasoning is recorded so it can be
revisited.

**D1: the base instructions are binary-compatible with the RP2040 PIO; storage features are extensions.**
Compatibility turns flexibility from a claim into a measurement: unmodified programs written by other people,
for another chip, for protocols this design never considered, either run or they do not. It also gives a
second, independent oracle for verification (an existing PIO emulator next to our ISS). What PIO lacks is
where this design differs: timeouts, timestamps, CRC, cycle-exact cross-lane triggers, NAND (ONFI) programs,
and a proof that the ISS and the RTL agree. Extensions use only encodings that both the RP2040 and the RP2350
leave reserved, or lane configuration bits (a WAIT timeout is a mode of the lane, so the WAIT encoding is
unchanged). Rejected: a new encoding (more freedom, but no existing programs to show flexibility with), and
PIO's layout without its semantics (loses both advantages).

**D2: 32-bit registers and FIFO entries.** Required for PIO programs to run unchanged (32-bit OSR and ISR,
autopull thresholds, X and Y counters). Four lanes need about 1.8 k flip-flops for registers and FIFOs.

**D3: four lanes, 64 instruction words in two 32-word banks, in flip-flops.** Each lane runs from one bank
with PIO's absolute 5-bit addresses, so PIO programs keep working; two banks let four protocols be loaded at
once. Every lane fetches every cycle, so the memory needs four read ports: about 4 k multiplexer cells at 64
words, against about 8 k at 128 words, which would push the estimate (about 22 k cells for the whole chip at
64 words) toward the 8×4 budget of about 32 k. A single-port IHP SRAM macro cannot feed four lanes per cycle.

**Measured on the spike (2026-12-11, run 48784897358, IHP sg13cmos5l, 60 MHz):** 6,854 standard cells (755 flip-flops), 0.082 mm² of cell area, 8.5 % utilization of the 8×4 core; setup slack +5.05 ns at the slow corner (1.08 V, 125 °C), hold slack +0.08 ns; 0 DRC, LVS and antenna errors. The estimates above used Tiny Tapeout's conservative 1 k cells per tile; scaled from this measurement, four 32-bit lanes with 64 words land near 25-35 % utilization, so D3 is revisited with a synthesized four-lane skeleton in v1 (128 words may fit).

**D4 (open): integer or 16.8 fractional clock divider.** Integer in the spike; decide in v1 once the area of
four lanes is known. PIO programs do not encode the divider, so either choice keeps compatibility.

Compatibility details (side-set, autopush and autopull, wrap, EXEC, IRQ indexing, OUT PINS zero-extension) are
checked against the RP2040 datasheet, chapter 3, in v1.
