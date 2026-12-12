# NANDseq-P ISA v1

Status: v1.0, one lane. This page is the contract. The assembler (`sw/nandseq/asm.py`), the model
(`sw/nandseq/iss.py`) and the RTL (`src/`) all implement this page, and the differential test checks
that the model and the RTL agree on every register, pin and FIFO entry, every clock cycle.
Version 0 (the spike) is kept in [isa-v0.md](isa-v0.md) for history.

Scope of v1: everything one lane does. Several lanes (shared instruction memory, lane IDs other than 0,
FIFO joining) come in v1.1. The storage extensions (timeouts, timestamps, CRC, cross-lane triggers) come
in v1.2; their encodings are reserved here (section 9).

## 1. Goals

1. **Flexibility.** A protocol nobody planned for needs a new program, not new silicon.
2. **Determinism.** Every instruction takes an exact number of lane ticks. A model predicts every pin
   on every cycle, so timing is a property of the program that can be checked on paper and in tests.
3. **Storage features** for NAND flash (ONFI) and power-loss experiments (v1.2).
4. **Fits 8×4 Tiny Tapeout tiles** with room for several lanes.

## 2. Compatibility

The instruction set is the Raspberry Pi RP2040 PIO instruction set (PIO version 0, RP2040 datasheet
chapter 3), plus three additions from RP2350 (PIO version 1). A program assembled by the official
`pioasm` runs unchanged. The configuration registers use PIO's field layout, so the values `pioasm`
puts in a program's default configuration can be written as they are; only pin numbers change,
because this chip has its own pins (section 4).

Why this matters: flexibility becomes a measurement instead of a claim. Programs written by other
people, for another chip, for protocols this design never considered, either run or they do not.

| Feature | v1 |
|---|---|
| JMP, WAIT, IN, OUT, PUSH, PULL, MOV, IRQ, SET; side-set; delay | yes, RP2040 semantics |
| Autopush, autopull, shift directions, thresholds | yes |
| Program wrap | yes |
| OUT EXEC, MOV EXEC | yes |
| Forced instructions (PIO's `SMx_INSTR`) | yes, while the lane is stopped (section 10.3) |
| RP2350: `WAIT JMPPIN` | yes |
| RP2350: `MOV PINDIRS, src` | yes |
| RP2350: `MOV x, STATUS` on an IRQ flag (STATUS_SEL = 2) | yes |
| RP2350: IRQ `PREV` and `NEXT` index modes | yes; this chip has one PIO-like block, so both name this block |
| RP2350: `IN_COUNT` pin masking | yes |
| RP2350: `MOV RXFIFO[]`, `FJOIN_RX_GET`, `FJOIN_RX_PUT` | no, v1.1 |
| FIFO joining (`FJOIN_TX`, `FJOIN_RX`) | no, v1.1 |
| Fractional clock divider | no (decision D4 in section 12); the field is ignored |
| `OUT_STICKY`, `INLINE_OUT_EN` | no; the fields are ignored |
| Input synchronizer bypass | no; every input has a 2-flop synchronizer |
| `SM_RESTART` | different: RESTART resets the whole lane (section 10.2) |

## 3. Machine model

One lane has the state below. All of it has a defined reset value; nothing is X after reset.

| State | Width | Reset | Notes |
|---|---|---|---|
| PC | 5 | 0 | index into the 32-word instruction memory |
| X, Y | 32 each | 0 | scratch registers |
| OSR | 32 | 0 | output shift register |
| OSR count | 0..32 | 32 | bits shifted out since the last fill; 32 = empty |
| ISR | 32 | 0 | input shift register |
| ISR count | 0..32 | 0 | bits shifted in since the last push; 0 = empty |
| Delay counter | 5 | 0 | lane ticks still to wait before the next instruction |
| Stall flag | 1 | 0 | the current instruction has started but not finished |
| EXEC latch | 16 + valid | empty | instruction to run next, from OUT EXEC or MOV EXEC |
| Clock divider counter | 16 | 0 | |
| TX FIFO | 4 × 32 | empty | host to lane |
| RX FIFO | 4 × 32 | empty | lane to host |

Shared by all lanes (one lane in v1):

| State | Width | Reset | Notes |
|---|---|---|---|
| Instruction memory | 32 × 16 | all 0 (`JMP 0`) | written only by the host |
| Pin output levels | 15 | 0 | pins 0-14 (section 4) |
| Pin directions | 8 | 0 (inputs) | pins 0-7; the other pins have a fixed direction |
| IRQ flags | 8 | 0 | |
| Input synchronizer | 2 × 32 | 0 | |

## 4. Pins

Pin numbers are PIO-style indexes, 0 to 31, and pin ranges wrap from 31 to 0. The chip has 24 pins
(8 inputs, 8 outputs, 8 bidirectional). Three inputs and one output belong to the host SPI port, so
lanes can use 20.

| Index | Pin | Lane can write | Lane reads |
|---|---|---|---|
| 0-7 | `uio[0]`..`uio[7]` | level and direction | the pad |
| 8-14 | `uo_out[0]`..`uo_out[6]` | level (always driven) | its own output level |
| 15 | `uo_out[7]` (host MISO) | no | 0 |
| 16-23 | `ui_in[0]`..`ui_in[7]` | no | the pad (16-18 are the host SPI pins) |
| 24-31 | none | no | 0 |

- **Directions.** Pins 0-7 are inputs after reset. A pin drives `uio_out` only while its direction is 1.
  Writes to the direction of pins 8-31 are ignored.
- **Inputs are synchronized.** Every input goes through 2 flip-flops (protection against metastability).
  The lane sees the pins as they were 2 clock cycles earlier. This includes a lane reading its own
  outputs: a level written at clock edge N is seen by an instruction that runs at edge N + 3 or later.
- **Open drain.** Keep the level at 0 and switch the direction: 1 pulls the line low, 0 releases it.
  This is how I2C works on pins 0-7, as on PIO.

## 5. Timing

This section is the core of the contract.

### 5.1 Lane ticks

The lane only acts on a **lane tick**. With the lane enabled, the clock divider counter counts system
clock cycles from 0 to `CLKDIV.INT - 1` and then wraps; a tick happens on the edge where it wraps.
`INT = 1` gives a tick on every edge, and `INT = 0` means 65536. The lane is idle between ticks.

A host write that enables the lane takes effect on the next edge, so the first tick can come one edge
after the write. CLKDIV_RESTART sets the counter to 0.

### 5.2 One tick

On each tick, exactly one of these happens:

1. **Delay.** If the delay counter is not 0, it counts down by 1. Nothing else happens, except the
   autopull refill (5.6).
2. **Execute.** Otherwise the lane runs its current instruction: the EXEC latch if it holds one,
   else `imem[PC]`. The instruction either **completes** or **stalls**.
   - Completes: its effects happen, the PC moves (5.4), and the delay counter takes the instruction's
     delay value. So an instruction that does not stall takes `1 + delay` ticks.
   - Stalls: the PC stays and the delay has not started. The same instruction runs again on the next
     tick. Delay cycles begin only after the stall ends.

Every decision in a tick uses the state from before the edge: register values, FIFO levels, pins,
IRQ flags. All results appear at the edge.

### 5.3 What stalls

| Instruction | Stalls while |
|---|---|
| `WAIT` | the condition is not met |
| `PULL` with block | it must take data and the TX FIFO is empty |
| `PUSH` with block | it must push and the RX FIFO is full |
| `OUT` with autopull | the OSR count is at or above the pull threshold at the start of the tick (one tick at least, see 5.6) |
| `IN` with autopush | this IN would reach the push threshold and the RX FIFO is full; nothing changes while it stalls |
| `IRQ` with wait | always on its first tick (it sets the flag), then until the flag is 0 |

`JMP`, `SET`, `MOV`, `IRQ` set and clear, non-blocking `PUSH` and `PULL` never stall.

### 5.4 Next PC

After an instruction completes:

1. A taken `JMP` sets the PC to its target. `OUT PC` and `MOV PC` set it to the value.
2. Otherwise, if the instruction came from the EXEC latch, the PC does not change.
3. Otherwise, if PC = `WRAP_TOP`, the PC becomes `WRAP_BOTTOM`. Wrapping costs no tick.
4. Otherwise PC + 1, from 31 to 0.

### 5.5 Side-set

Side-set happens on the **first tick** an instruction runs, whether or not it stalls, and only then.
Delay ticks and later stalled ticks do not repeat it. When a side-set and an `OUT`, `SET` or `MOV`
write the same pin on the same tick, the side-set wins.

### 5.6 Autopull refill

With autopull on, the lane refills the OSR at the end of every tick where these three hold: the OSR
count is at or above the pull threshold, the TX FIFO held data before the edge, and nothing else took
data from the TX FIFO on this tick. A refill loads the OSR and sets the count to 0.

This one rule covers every case in the RP2040 datasheet's pseudocode (section 3.5.4.2):

- An `OUT` that finds the OSR empty stalls; the refill happens on that same tick, and the `OUT` runs
  on the next one. The lane never fills an empty OSR and shifts it out on the same tick.
- An `OUT` that empties the OSR is refilled on the same tick, with no stall.
- On any other tick (another instruction, a delay tick or a stall), the OSR refills as soon as data is
  there. A `PULL`, or a `MOV` into the OSR, sets the count to 0 first, so no refill follows it.

The RP2040 datasheet calls the refill "somewhat asynchronous". Here it is exact, which the
differential test needs. On real RP2040 silicon a refill during delay ticks may differ by a tick; this
changes only when a word leaves the FIFO, not what any `OUT` shifts out.

### 5.7 EXEC

`OUT EXEC` and `MOV EXEC` complete in one tick and ignore their own delay. They load the EXEC latch;
the next tick runs the latched instruction, with its own side-set and delay. The PC has already moved
past the `OUT` or `MOV`, and the latched instruction does not move it further (5.4 rule 2), unless it
is a taken `JMP` or writes the PC. A latched instruction that stalls stays latched until it completes.

### 5.8 Same edge, two writers

| Case | Result |
|---|---|
| The host pushes into the TX FIFO while the lane takes from it | both happen; the lane cannot take the word pushed on this edge |
| The host pushes into a full TX FIFO | dropped, unless the lane takes a word on the same edge; a drop sets `TXOVER` |
| The host reads an empty RX FIFO | returns 0 and sets `RXUNDER` |
| An IRQ flag is set and cleared on the same edge | set wins (PIO rule) |
| The host writes a configuration register | the lane uses the new value from the next edge |

## 6. Encoding

Every instruction is 16 bits: `[15:13]` opcode, `[12:8]` delay and side-set, `[7:0]` operands.

| Bits | 15:13 | 12:8 | 7 | 6 | 5 | 4 | 3 | 2 | 1 | 0 |
|---|---|---|---|---|---|---|---|---|---|---|
| JMP | 000 | delay/side | condition (3) ||| address (5) |||||
| WAIT | 001 | delay/side | pol | source (2) || index (5) |||||
| IN | 010 | delay/side | source (3) ||| bit count (5), 0 = 32 |||||
| OUT | 011 | delay/side | destination (3) ||| bit count (5), 0 = 32 |||||
| PUSH | 100 | delay/side | 0 | iffull | block | 0 | 0 | 0 | 0 | 0 |
| PULL | 100 | delay/side | 1 | ifempty | block | 0 | 0 | 0 | 0 | 0 |
| MOV | 101 | delay/side | destination (3) ||| op (2) || source (3) |||
| IRQ | 110 | delay/side | 0 | clear | wait | index mode (2) || index (3) |||
| SET | 111 | delay/side | destination (3) ||| data (5) |||||

**Delay and side-set field.** `SIDESET_COUNT` (0-5) of its most significant bits are side-set; the
rest are delay. With `SIDE_EN`, the top side-set bit is an enable: the instruction side-sets only when
it is 1, and one fewer pin is written. The lowest side-set data bit goes to `SIDESET_BASE`. So the delay
range is 0-31 with no side-set, and 0-7 with two side-set bits.

## 7. Instructions

Sources of values used below: `PINS` reads the synchronized pins rotated right by `IN_BASE`, so bit 0
is pin `IN_BASE`; when `IN_COUNT` is not 0, bits at and above `IN_COUNT` read 0.

### JMP

Jump to the address if the condition holds. The delay applies whether or not it jumps.

| Condition | Jumps when (values before the edge) |
|---|---|
| 000 always | always |
| 001 `!X` | X = 0 |
| 010 `X--` | X ≠ 0; X is decremented either way |
| 011 `!Y` | Y = 0 |
| 100 `Y--` | Y ≠ 0; Y is decremented either way |
| 101 `X!=Y` | X ≠ Y |
| 110 `PIN` | pin `JMP_PIN` (absolute, not mapped) is 1 |
| 111 `!OSRE` | OSR count < pull threshold |

### WAIT

Stall until the selected bit equals the polarity.

| Source | Bit |
|---|---|
| 00 `GPIO` | pin `index` (absolute) |
| 01 `PIN` | bit `index` of `PINS` (so `IN_BASE + index`, masked by `IN_COUNT`) |
| 10 `IRQ` | IRQ flag, index decoded as in `IRQ` below. With polarity 1 the flag is cleared when the wait ends |
| 11 `JMPPIN` | pin `JMP_PIN + index` for index 0-3 (RP2350). Index 4-31 is reserved |

### IN

Shift `n` bits (1-32) of the source into the ISR. The ISR count grows by `n` and saturates at 32.

- Sources: 000 `PINS`, 001 `X`, 010 `Y`, 011 `NULL` (zeros), 101 `STATUS`, 110 `ISR`, 111 `OSR`.
  100 is reserved (section 9). Both datasheets list 101 as reserved, but the official `pioasm`
  accepts `in status` and encodes it as 101, so NANDseq-P runs it with `MOV`'s meaning of `STATUS`.
- The source's `n` least significant bits are used, in the same order for both shift directions.
- Shift right (`IN_SHIFTDIR = 1`): `ISR = (ISR >> n) | (data << (32 - n))`. Shift left:
  `ISR = (ISR << n) | data`. With `n = 32`, `ISR = data`.
- Autopush: if the new count reaches `PUSH_THRESH`, the new ISR goes to the RX FIFO and the ISR and its
  count become 0, all on this tick. If the RX FIFO is full, the `IN` stalls and nothing changes.

### OUT

Shift `n` bits (1-32) out of the OSR and write them, zero-extended to 32 bits, to the destination. The
OSR count grows by `n` and saturates at 32. The OSR fills with zeros.

- Shift right (`OUT_SHIFTDIR = 1`): data = the `n` low bits; `OSR >>= n`. Shift left: data = the `n`
  high bits; `OSR <<= n`.
- Destinations: 000 `PINS` and 100 `PINDIRS` (OUT pin range), 001 `X`, 010 `Y`, 011 `NULL`,
  101 `PC` (low 5 bits), 110 `ISR` (sets the ISR count to `n`), 111 `EXEC` (section 5.7).
- Autopull: section 5.6.

### PUSH

Push the ISR into the RX FIFO, then clear the ISR and its count.

- `iffull`: do nothing unless the ISR count ≥ `PUSH_THRESH`.
- `block`: stall while the RX FIFO is full. Without `block`, a push into a full FIFO still clears the
  ISR, loses the word, and sets `RXSTALL`.

### PULL

Load the OSR from the TX FIFO and set the OSR count to 0.

- `ifempty`: do nothing unless the OSR count ≥ `PULL_THRESH`.
- With autopull on, a `PULL` does nothing when the OSR count is 0 (the OSR is full). It then works as a
  fence, as on PIO.
- `block`: stall while the TX FIFO is empty. Without `block`, an empty FIFO loads X into the OSR.

### MOV

Copy the source to the destination, with an optional operation.

- Destinations: 000 `PINS` (OUT pin range), 001 `X`, 010 `Y`, 011 `PINDIRS` (OUT pin range; RP2350),
  100 `EXEC`, 101 `PC`, 110 `ISR` (count becomes 0), 111 `OSR` (count becomes 0).
- Operations: 00 none, 01 invert (`!` or `~`), 10 bit-reverse (`::`). 11 is reserved (section 9).
- Sources: 000 `PINS`, 001 `X`, 010 `Y`, 011 `NULL`, 101 `STATUS`, 110 `ISR`, 111 `OSR`. 100 is
  reserved (section 9).
- `STATUS` is all ones or all zeros: `STATUS_SEL` 0: TX level < `STATUS_N`; 1: RX level < `STATUS_N`;
  2: IRQ flag `STATUS_N` mod 8 is set; 3: always zero.
- `nop` assembles to `mov y, y`.

### IRQ

Set or clear one IRQ flag.

- Index: flag `index`. Index mode 00 and, with one PIO-like block, 01 (`prev`) and 11 (`next`) use it
  directly. 10 (`rel`): add the lane number to the two low bits, modulo 4 (lane 0 in v1).
- `clear`: clear the flag; `wait` has no effect.
- Otherwise set the flag. With `wait`, the instruction then stalls until the flag is 0 again, cleared
  by the host or another lane. The flag is set once, on the first tick.
- Bit 7 = 1 is reserved (section 9).

### SET

Write the 5-bit data to the destination.

- Destinations: 000 `PINS` and 100 `PINDIRS` (SET pin range), 001 `X`, 010 `Y` (zero-extended).
  011, 101, 110 and 111 are reserved.

### Pin ranges

`OUT`, `MOV PINS` and `MOV PINDIRS` write `OUT_COUNT` pins from `OUT_BASE`. `SET` writes `SET_COUNT`
(0-5) pins from `SET_BASE`. Side-set writes from `SIDESET_BASE`. Bit 0 of the value goes to the base
pin, bit 1 to the next one, and so on, wrapping after pin 31. Pins outside the range keep their value.

## 8. Boundary behavior

| Case | Behavior |
|---|---|
| Count field 0 in `IN`/`OUT` | 32 bits |
| Shift counts | saturate at 32 |
| Threshold field 0 | 32 |
| `JMP X--` with X = 0 | no jump; X becomes 0xFFFFFFFF |
| `OUT PC` or `MOV PC` with a value ≥ 32 | low 5 bits |
| `OUT`/`MOV EXEC` delay field | ignored |
| `SET_COUNT` > 5 | treated as 5 |
| `OUT_COUNT` > 32 | treated as 32 |
| Write to a pin the lane cannot drive (15-31, or the direction of 8-31) | ignored |
| `PULL` non-blocking on an empty FIFO | OSR = X, count 0 (same as `MOV OSR, X`) |
| `PUSH` non-blocking into a full FIFO | word lost, ISR and count cleared, `RXSTALL` set |
| Reserved encoding | a no-op that still side-sets and takes `1 + delay` ticks; sets the sticky `ILLEGAL` bit |

## 9. Reserved encodings and the extension space

Extensions use only encodings that both RP2040 and RP2350 leave reserved, so a PIO program can never
hit one by accident. In v1 each of them is a no-op that sets `ILLEGAL` (section 8). v1.2 assigns them:

| Encoding | Planned use (v1.2) |
|---|---|
| `MOV` with op 11 | moves to and from extension registers: timeout, CRC (updated by bits shifted through the ISR or OSR), trigger, match mask |
| `IN` and `MOV` source 100 | `TS`: a free-running timestamp, to measure tR, tPROG, tBERS |
| `IRQ` with bit 7 = 1 | cross-lane trigger: fire a pin an exact number of ticks after an event |
| `SET` destinations 011, 101-111 | spare |

A `WAIT` with a timeout keeps the `WAIT` encoding. The timeout is a lane setting: while a wait stalls,
a timeout register counts down, and on 0 the wait ends and sets a flag that `JMP` can test. Existing
programs never enable it, so they still behave the same.

## 10. Registers, reset and the host

### 10.1 Registers

The host reads and writes 32-bit registers through the SPI port (`docs/info.md`). Registers 1-4 use
PIO's field layout.

| # | Name | Fields (bit ranges) | Reset |
|---|---|---|---|
| 0 | CTRL | 0 EN; 1 RESTART (write 1, self-clearing); 2 CLKDIV_RESTART (write 1, self-clearing) | 0 |
| 1 | CLKDIV | 31:16 INT (0 = 65536); 15:8 FRAC (ignored, reads 0) | `0x00010000` |
| 2 | EXECCTRL | 31 STALLED (read only); 30 SIDE_EN; 29 SIDE_PINDIR; 28:24 JMP_PIN; 16:12 WRAP_TOP; 11:7 WRAP_BOTTOM; 6:5 STATUS_SEL; 4:0 STATUS_N | `0x0001F000` |
| 3 | SHIFTCTRL | 29:25 PULL_THRESH; 24:20 PUSH_THRESH; 19 OUT_SHIFTDIR; 18 IN_SHIFTDIR; 17 AUTOPULL; 16 AUTOPUSH; 4:0 IN_COUNT | `0x000C0000` |
| 4 | PINCTRL | 31:29 SIDESET_COUNT; 28:26 SET_COUNT; 25:20 OUT_COUNT; 19:15 IN_BASE; 14:10 SIDESET_BASE; 9:5 SET_BASE; 4:0 OUT_BASE | `0x14000000` |
| 5 | IRQ | read: flags 7:0; write: 1 clears a flag | 0 |
| 6 | IRQ_FORCE | write: 1 sets a flag; reads the flags | 0 |
| 7 | FSTAT | read only: 4:0 PC; 11:8 TX level; 15:12 RX level; 16 EN; 17 stalled; 18 EXEC latch full; 23:19 delay counter | |
| 8 | FDEBUG | sticky, write 1 to clear: 0 TXSTALL; 1 TXOVER; 2 RXUNDER; 3 RXSTALL; 4 ILLEGAL; 5 FORCE_ERR | 0 |
| 9 | ID | read only: `0x4E530100` ("NS", ISA 1.0) | |
| 10-13 | X, Y, ISR, OSR | read only, for debugging | |
| 14 | SHIFTCNT | read only: 5:0 ISR count; 13:8 OSR count | |

Bits not listed read 0 and ignore writes. The reset values of 1-4 are PIO's.

### 10.2 Reset and RESTART

`rst_n` resets everything to the values in section 3 and 10.1. The instruction memory becomes all 0, so
a lane that starts too early spins on `JMP 0`.

RESTART returns the lane to its reset state: PC, X, Y, ISR, OSR and their counts, the delay, the stall
flag, the EXEC latch, the divider and both FIFOs, and it clears FDEBUG. It keeps the configuration,
the instruction memory, the pins and the IRQ flags, which other lanes may own. This differs from PIO,
whose restart keeps PC, X, Y and the OSR: a full reset is easier to reason about, and a forced `JMP`
sets any start address.

**Deselection.** When the Tiny Tapeout mux deselects the design, it loses power and every bit of
state. The host reloads the program after every selection; the SPI port is the only way in.

### 10.3 Forced instructions

The host can run one instruction on a stopped lane (EN = 0), for setup: set pin directions, load X,
jump to an entry point. It runs on the next edge and ignores the divider and its own delay. It
side-sets. It moves the PC only if it is a taken `JMP` or writes the PC. Afterwards the delay counter and
the stall flag are 0, and the EXEC latch holds a value only if the forced instruction was an EXEC.

A forced instruction that would stall (for example `PULL` with an empty FIFO, or any `IRQ` with
wait) is dropped with no effect and sets `FORCE_ERR`. So is any forced instruction while the lane runs.

### 10.4 Status flags (FDEBUG)

| Bit | Set when |
|---|---|
| TXSTALL | a blocking `PULL` or an autopull `OUT` stalls on an empty TX FIFO |
| TXOVER | the host pushes into a full TX FIFO and the word is dropped |
| RXUNDER | the host reads an empty RX FIFO |
| RXSTALL | a `PUSH` or an autopush finds the RX FIFO full (stalled or lost) |
| ILLEGAL | a reserved encoding ran |
| FORCE_ERR | a forced instruction was dropped |

Data loss is never silent.

## 11. Why PIO's encoding (the trade-off)

The first plan had 11 instruction classes, which needs a 4-bit opcode and leaves at most 4 bits for
delay and side-set. We kept PIO's 3-bit opcode and 5-bit delay/side-set field instead (decision D1):

- **For:** unmodified PIO programs run, which measures flexibility and gives a second, independent
  reference (PIO's documentation and its programs) for the model. A 5-bit delay keeps tight protocol
  timing in one instruction: 32 ticks per instruction, against 16.
- **Against:** new instructions must fit in encodings PIO leaves reserved. There are enough (section 9),
  because the storage features are mostly new sources and destinations, not new control flow.
- **Rejected:** a new encoding (more room, but no existing programs to prove flexibility with), and
  PIO's layout with different meanings (loses both advantages).

## 12. Decisions

- **D1** (2026-12-11): PIO-compatible base, extensions in reserved encodings. Kept.
- **D2** (2026-12-11): 32-bit registers and FIFO entries. Kept.
- **D3** (2026-12-11): four lanes, 64 words in two banks of 32. Revisit in v1.1 with a synthesized
  four-lane build; the one-lane v0 spike measured 6,854 cells. v1 with one lane (GDS run 48963830017):
  17,865 cells, 1,346 flip-flops, 19.8% of 8×4, and setup at the slow corner fails by 4.90 ns at
  60 MHz. The lane count waits until timing is fixed.
- **D4** (open since v0): integer or 16.8 fractional divider. v1 is integer only; the FRAC field
  exists and reads 0. Decide in v1.1 with the four-lane area. PIO programs do not encode the divider,
  so either choice keeps compatibility.
- **D5** (new): full lane reset on RESTART (10.2), and forced instructions only on a stopped lane
  (10.3). Both remove cases where the result would depend on what the lane was doing.
- **D6** (new): one exact autopull refill rule (5.6), so the model and the RTL can be compared cycle
  by cycle. Documented as the only known timing difference from PIO silicon.

## 13. How this page is checked

1. `sw/tests/`: unit tests for the assembler (every encoding) and the model (every rule above has at
   least one test).
2. `test/lane/`: the differential test. Random programs, random configuration, random pins and FIFO
   traffic; the RTL and the model are compared on every register, pin and FIFO entry, every cycle.
3. `test/`: whole-chip tests through the SPI port: UART TX and RX, SPI mode 0, and a pin-by-pin
   lockstep against the model. They also run on the gate-level netlist once the GDS flow passes
   timing; for v1 it does not yet (see D3).

If the model and the RTL disagree, the usual cause is a rule this page did not state clearly. The fix
starts here.
