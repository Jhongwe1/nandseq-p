# NANDseq-P ISA v2.0

Status: v2.0. Sections 1 to 13 are v1.2: four lanes and the storage extensions. Section 14 is what v2 adds, the data
plane. This page is the contract. The assembler (`sw/nandseq/asm.py`), the model
(`sw/nandseq/iss.py`) and the RTL (`src/`) all implement this page, and the differential test checks
that the model and the RTL agree on every register, pin and FIFO entry of every lane, every clock cycle.
Version 0 (the spike) is kept in [isa-v0.md](isa-v0.md) for history.

Scope of v1.2: four lanes that share one 32-word instruction memory, the pins and eight IRQ flags, as
the four state machines of one RP2040 PIO block do; the register map is PIO's. On top of PIO, the
storage extensions (section 9): a timestamp, a timeout for `WAIT`, a delayed pulse for cutting power,
a byte comparator that watches a bus, and a CRC-32C engine. v1.1 was the four lanes alone, v1.0 one
lane. FIFO joining is still left out.

## 1. Goals

1. **Flexibility.** A protocol nobody planned for needs a new program, not new silicon.
2. **Determinism.** Every instruction takes an exact number of lane ticks. A model predicts every pin
   on every cycle, so timing is a property of the program that can be checked on paper and in tests.
3. **Storage features** for NAND flash (ONFI) and power-loss experiments (section 9).
4. **Fits 8×4 Tiny Tapeout tiles** with room for several lanes.

## 2. Compatibility

The instruction set is the Raspberry Pi RP2040 PIO instruction set (PIO version 0, RP2040 datasheet
chapter 3), plus three additions from RP2350 (PIO version 1). A program assembled by the official
`pioasm` runs unchanged. The configuration registers use PIO's field layout, so the values `pioasm`
puts in a program's default configuration can be written as they are; only pin numbers change,
because this chip has its own pins (section 4).

Why this matters: flexibility becomes a measurement instead of a claim. Programs written by other
people, for another chip, for protocols this design never considered, either run or they do not.

| Feature | v1.2 |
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
| Four state machines sharing memory, pins and IRQ flags; `rel` IRQ indexes | yes, four lanes |
| PIO's register map (CTRL, FSTAT, FDEBUG, FLEVEL, TXF, RXF, IRQ, INSTR_MEM, SMn_*) | yes, at PIO's offsets divided by 4 (section 10.1) |
| RP2350: `IN_COUNT` pin masking | yes |
| RP2350: `MOV RXFIFO[]`, `FJOIN_RX_GET`, `FJOIN_RX_PUT` | no |
| FIFO joining (`FJOIN_TX`, `FJOIN_RX`) | no; the fields are ignored |
| Fractional clock divider | no (decision D4 in section 12); the field is ignored |
| `OUT_STICKY`, `INLINE_OUT_EN` | no; the fields are ignored |
| Input synchronizer bypass | no; every input has a 2-flop synchronizer |
| `SM_RESTART` | different: RESTART resets the whole lane (section 10.2) |
| Storage extensions: timestamp, `WAIT` timeout, power-cut trigger, bus match, CRC-32C | NANDseq-P only (section 9); PIO programs never reach them |

## 3. Machine model

Each of the four lanes has the state below. All of it has a defined reset value; nothing is X after reset.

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
| Configuration | CLKDIV, EXECCTRL, SHIFTCTRL, PINCTRL, EN | PIO's | section 10.1 |
| Sticky flags | 6 | 0 | section 10.4 |

Shared by all lanes:

| State | Width | Reset | Notes |
|---|---|---|---|
| Instruction memory | 32 × 16 | all 0 (`JMP 0`) | written only by the host |
| Pin output levels | 15 | 0 | pins 0-14 (section 4) |
| Pin directions | 8 | 0 (inputs) | pins 0-7; the other pins have a fixed direction |
| Output-enable inversion | 8 | 0 | `PAD_OEINV`, pins 0-7 (section 4) |
| IRQ flags | 8 | 0 | |
| Input synchronizer | 2 × 32 | 0 | |
| Timestamp | 32 | 0 | clock edges since reset (9.1) |
| `NSCTRL` | 4 | 0 | `WAIT` timeout, one bit per lane (9.2) |
| Trigger | state, 24-bit counter, `TRIG_*` registers | off, no pin | 9.3 |
| Match | `MATCH_CTRL`, last strobe level | off | 9.4 |
| CRC engine | `CRC_CTRL`, 32-bit CRC, a one-byte input stage | off, CRC of nothing | 9.5 |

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
- **Output-enable inversion.** Bit *i* of `PAD_OEINV` inverts the output enable of pin *i* (0-7) at the
  pad: the pad drives while `direction XOR PAD_OEINV` is 1. It is what the RP2040's GPIO block offers as
  `OEOVER = INVERT`, and what Raspberry Pi's `i2c.pio` expects: with it, a direction of 1 releases the
  line and 0 pulls it low. Lanes read the pads, so they see the result. `DBG_PADOE` reports the lanes'
  directions before the inversion.
- **No glitches.** Every output, and every output enable, comes straight from a flip-flop, with no logic
  in between. A pin changes at most once per clock edge, so it never shows a level for a moment that no
  clock cycle has. The other side may take such a moment for a clock edge, or for a power cut (9.3).
- **Several lanes.** All lanes read the same synchronized pins. When lanes write the same pin on the
  same edge, the highest-numbered lane wins (5.8), as on PIO.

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
| An IRQ flag is set and cleared on the same edge | set wins (PIO rule), whoever sets and clears it |
| The host writes a configuration register | the lane uses the new value from the next edge |
| Several lanes write the same pin level or direction on the same edge | the highest-numbered lane wins; within a lane, side-set wins (5.5) |
| A lane sets an IRQ flag another lane waits for | the waiting lane sees it on the next tick: one lane's write is never seen by another on the same edge |
| The host | one register write and one RX pop per edge at most, as the SPI port issues them |
| The host forces an instruction, then RESTARTs or enables the lane on the next edge | the forced instruction runs first, on that edge; a RESTART drops it (10.3) |
| The trigger clears its flag while a lane, the match unit or the host sets it | set wins, as for any flag |
| The trigger and a lane write the trigger's pin | the trigger wins (9.3) |
| The host writes `CRC` while the engine folds in a byte | the write wins; the byte is lost (9.5) |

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

Stall until the selected bit equals the polarity. With the lane's timeout on, X is a budget: the
`WAIT` gives up when it runs out (9.2).

| Source | Bit |
|---|---|
| 00 `GPIO` | pin `index` (absolute) |
| 01 `PIN` | bit `index` of `PINS` (so `IN_BASE + index`, masked by `IN_COUNT`) |
| 10 `IRQ` | IRQ flag, index decoded as in `IRQ` below. With polarity 1 the flag is cleared when the wait ends |
| 11 `JMPPIN` | pin `JMP_PIN + index` for index 0-3 (RP2350). Index 4-31 is reserved |

### IN

Shift `n` bits (1-32) of the source into the ISR. The ISR count grows by `n` and saturates at 32.

- Sources: 000 `PINS`, 001 `X`, 010 `Y`, 011 `NULL` (zeros), 100 `TS` (9.1), 101 `STATUS`, 110 `ISR`,
  111 `OSR`. Both datasheets list 100 and 101 as reserved, but the official `pioasm` accepts
  `in status` and encodes it as 101, so NANDseq-P runs it with `MOV`'s meaning of `STATUS`.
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
- Operations: 00 none, 01 invert (`!` or `~`), 10 bit-reverse (`::`). 11 is reserved (9.6).
- Sources: 000 `PINS`, 001 `X`, 010 `Y`, 011 `NULL`, 100 `TS` (9.1), 101 `STATUS`, 110 `ISR`,
  111 `OSR`.
- `STATUS` is all ones or all zeros: `STATUS_SEL` 0: TX level < `STATUS_N`; 1: RX level < `STATUS_N`;
  2: IRQ flag `STATUS_N` mod 8 is set; 3: always zero.
- `nop` assembles to `mov y, y`.

### IRQ

Set or clear one IRQ flag.

- Index: flag `index`. Index mode 00 and, with one PIO-like block, 01 (`prev`) and 11 (`next`) use it
  directly. 10 (`rel`): add the lane number (0-3) to the two low bits, modulo 4; bit 2 is kept.
- `clear`: clear the flag; `wait` has no effect.
- Otherwise set the flag. With `wait`, the instruction then stalls until the flag is 0 again, cleared
  by the host or another lane. The flag is set once, on the first tick.
- Bit 7 = 1 is reserved (9.6).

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

## 9. Storage extensions (v1.2)

Everything in this section is either a source in an encoding that both RP2040 and RP2350 leave
reserved, or a unit the host sets up through NANDseq-P's own registers (10.1), which reset to off. A
PIO program never reaches any of it and runs as before. The units talk to the lanes and to each other
through the IRQ flags, so a lane fires the power-cut trigger with PIO's own `irq set`, and the bus
match can fire it with no lane involved.

### 9.1 TS: the timestamp

`IN` and `MOV` source 100 read TS: a 32-bit count of clock edges since reset, shared by all lanes. An
instruction reads the count from before the edge it runs on, like every value (5.2), so two
instructions that run k edges apart read values k apart. TS wraps after 2^32 edges (107 s at 40 MHz).
RESTART does not change it. The host reads it at `TS` (0x83). `MOV` can invert or bit-reverse it like
any source.

Use: `in ts, 32` with autopush puts one timestamp in the RX FIFO; two of them around a `WAIT` on a
NAND's ready pin measure its busy time (tR, tPROG, tBERS) to the clock edge.

### 9.2 WAIT timeout

Bit *n* of `NSCTRL` (0x84) turns on the timeout for lane *n*. Then a `WAIT` uses X as a budget of lane
ticks. On a tick where the `WAIT` runs:

| Condition | X | Result |
|---|---|---|
| holds | any | the `WAIT` completes as without the timeout; X is unchanged |
| does not hold | 0 | the `WAIT` completes anyway: it has timed out; X stays 0 |
| does not hold | not 0 | X decreases by 1 and the `WAIT` stalls |

So a `WAIT` stalls for at most X ticks. Afterwards `JMP !X` branches on a timeout, and the starting X
minus the final X is the number of ticks the `WAIT` stalled. X is also 0 when the condition came true
on the tick the budget ran out; a program that must tell the two apart tests the pin again. Side-set,
delay and the flag clear of `WAIT 1 IRQ` (only when the condition holds) are as without the timeout.
Other stalls (`PULL`, `PUSH`, `IRQ` with wait, autopull) are not affected. A forced `WAIT` that would
stall is dropped as before (10.3), and X does not change.

Why X: a lane that waits for a device that never answers would hang, and only the host could tell.
With a budget the program handles the failure itself, and X is already a 32-bit register with a
decrementer, so the timeout costs no counter.

### 9.3 Trigger: a pulse a set number of cycles after an IRQ flag

The trigger turns an IRQ flag into a pulse on a pin, a set number of clock cycles later. With the pin
driving a power switch, a lane cuts a device's power at an exact time after a command, for example
37 µs into a NAND page program. Lanes fire it with PIO's own `irq set`.

| Register | Fields |
|---|---|
| `TRIG_CTRL` (0x85) | 0 ARM: a write with 1 arms the trigger, with 0 turns it off; any write restarts it. 6:4 FLAG: the IRQ flag that fires it. 10:8 PIN: 0-6 drive pin 8 + PIN (`uo_out[PIN]`), 7 drives no pin. 11 INVERT: the pin is 0 during the pulse and 1 otherwise. 18:16 STATE, read only: 0 off, 1 armed, 2 delay, 3 pulse, 4 done |
| `TRIG_DELAY` (0x86) | 23:0 DELAY, in clock cycles |
| `TRIG_WIDTH` (0x87) | 23:0 WIDTH, in clock cycles; 0 holds the pulse until the host writes `TRIG_CTRL` |

On each edge, from the state before it:

| State | Condition | Next state |
|---|---|---|
| off | | off |
| armed | flag FLAG is set | delay, counter = DELAY |
| delay | counter = 0 | pulse, counter = WIDTH; the trigger clears flag FLAG |
| delay | counter ≠ 0 | delay, counter − 1 |
| pulse | WIDTH ≠ 0 and counter = 1 | done |
| pulse | otherwise | pulse, counter − 1 if WIDTH ≠ 0 |
| done | | done |

A host write to `TRIG_CTRL` wins over all of these. While PIN is not 7 the trigger drives pin
8 + PIN: active (1, or 0 with INVERT) in the pulse state, inactive otherwise. It wins over lanes that
write the same pin, and lanes read the level it drives (section 4).

Timing: when a lane's `irq set FLAG` runs on edge E, the flag is set after E, the trigger sees it on
E + 1, and the pulse starts on edge E + DELAY + 2 and lasts WIDTH cycles. A lane that uses
`irq wait FLAG` instead stalls until the trigger clears the flag as the pulse starts, and goes on at
its next tick: the program knows when the cut happened. The trigger fires once per arming, so a
program that loops cannot cut power twice by mistake. It counts clock cycles, not lane ticks, so its
resolution (25 ns at 40 MHz) does not depend on any lane's divider; 24 bits reach 0.42 s, longer than
a block erase.

### 9.4 Match: watch a bus for a byte

The match unit compares the byte on pins 0-7 with a pattern each time a strobe pin changes, and sets
an IRQ flag on a hit, at the clock rate and with no lane involved. It watches the chip's own bus or,
with every pin an input, another controller's. Pointed at the trigger's flag, it cuts power a set time
after the other controller sends a command: for example 10h, NAND's page-program confirm, with CLE
high at a rising edge of WE#.

`MATCH_CTRL` (0x88): 0 EN; 3:1 FLAG, the IRQ flag to set; 8:4 STROBE, the strobe pin; 9 FALL, 0 for
rising edges of the strobe and 1 for falling ones; 14:10 QUAL, a qualifier pin; 15 QUAL_LEVEL, the level
QUAL must have; 23:16 PATTERN; 31:24 MASK, 1 = compare this bit.

On each edge, from the state before it, with the synchronized pins (as lanes see them, section 4):

- the strobe has changed: pin STROBE differs from LAST, and is 1 (or 0 with FALL);
- pin QUAL equals QUAL_LEVEL (pins 24-31 read 0, so QUAL = 31 with QUAL_LEVEL = 0 always holds);
- (pins 7:0 XOR PATTERN) AND MASK is 0.

When EN is 1 and all three hold, flag FLAG is set on this edge. On every edge LAST takes the level of
pin STROBE (with the STROBE field from before the edge), whatever EN is.

The unit sees a strobe change at most one clock period after it happens, together with the data of
that moment. A bus that pulses its strobe for less than a period, or changes its data less than a
period after the strobe edge, can be missed: at 40 MHz that is 25 ns, so ONFI timing mode 0 is covered
when the other controller holds the data at least 25 ns after WE# rises (the minimum, tDH, is 20 ns).

### 9.5 CRC-32C engine

The CRC engine computes the CRC-32C (Castagnoli: the CRC of iSCSI, NVMe/TCP and ext4) of the bytes one
lane moves over the pins. After a NAND page read the host reads 4 bytes, not the page, to check it.

`CRC_CTRL` (0x89): 0 EN; 2:1 LANE; 3 OUT, 0 for the bytes the lane reads with `IN PINS`, 1 for those
it writes with `OUT PINS`. `CRC` (0x8A): reads the CRC-32C of the bytes taken since the last write;
a write sets it, so writing 0 starts a new CRC.

Each time the selected lane completes an `IN` from `PINS` (or, with OUT, an `OUT` to `PINS`), including
forced and EXEC'd ones, the engine takes the low 8 bits of the data the instruction moved. It holds
the byte for one edge and folds it into the CRC on the next, so the CRC includes a byte one edge after
the instruction that moved it. A host write to `CRC` on that edge wins and the byte is lost.

The CRC is the reflected CRC-32C: polynomial 0x1EDC6F41 (0x82F63B78 reflected), bytes taken least
significant bit first, start value and final XOR 0xFFFFFFFF. The bytes "123456789" give 0xE3069283.

### 9.6 Still reserved

`MOV` op 11, `IRQ` with bit 7 = 1, `SET` destinations 011 and 101-111, `PUSH`/`PULL` with bits 4:0 not
0, and `WAIT JMPPIN` index 4-31 remain no-ops that set `ILLEGAL` (section 8), for later extensions.

## 10. Registers, reset and the host

### 10.1 Registers

The host reads and writes 32-bit registers through the SPI port (`docs/info.md`). A register's index
is its RP2040 PIO byte offset divided by 4, and the fields are PIO's, so a value the Pico SDK computes
for a PIO register (for example from `pio_sm_config`) is written unchanged at PIO's own index. Lane
*n*'s registers sit at 50 + 6*n*, as `SMn_*` do on PIO.

| Index | Name | Fields (bit ranges) | Reset |
|---|---|---|---|
| 0 | CTRL | 3:0 EN, one bit per lane; 7:4 RESTART (write 1, self-clearing); 11:8 CLKDIV_RESTART (write 1, self-clearing). One write can start several lanes on the same edge with their dividers in step | 0 |
| 1 | FSTAT | read only: 3:0 RXFULL; 11:8 RXEMPTY; 19:16 TXFULL; 27:24 TXEMPTY (bit *n* = lane *n*) | |
| 2 | FDEBUG | sticky, write 1 to clear: 3:0 RXSTALL; 11:8 RXUNDER; 19:16 TXOVER; 27:24 TXSTALL | 0 |
| 3 | FLEVEL | read only: 4 bits per FIFO; lane *n*'s TX level at 8*n*, RX level at 8*n* + 4 | |
| 4-7 | TXF0-3 | write: push into lane *n*'s TX FIFO | |
| 8-11 | RXF0-3 | read: lane *n*'s RX head (0 if empty); the SPI port pops it after the 4th byte | |
| 12 | IRQ | read: flags 7:0; write: 1 clears a flag | 0 |
| 13 | IRQ_FORCE | write: 1 sets a flag | |
| 14 | INPUT_SYNC_BYPASS | not implemented: every input is synchronized; reads 0 | |
| 15 | DBG_PADOUT | read only: pin output levels 14:0, as the lanes set them (the trigger's pin is not included, 9.3) | |
| 16 | DBG_PADOE | read only: the lanes' pin directions 7:0; pins 8-14 always read 1 | |
| 17 | DBG_CFGINFO | read only: 21:16 IMEM_SIZE = 32; 11:8 SM_COUNT, the number of lanes (14.2); 5:0 FIFO_DEPTH = 4; 31:28 VERSION = 0 | |
| 18-49 | INSTR_MEM0-31 | write only: instruction memory, 15:0 | 0 |
| 50 + 6*n* | SM*n*_CLKDIV | 31:16 INT (0 = 65536); 15:8 FRAC (ignored, reads 0) | `0x00010000` |
| 51 + 6*n* | SM*n*_EXECCTRL | 31 STALLED (read only); 30 SIDE_EN; 29 SIDE_PINDIR; 28:24 JMP_PIN; 16:12 WRAP_TOP; 11:7 WRAP_BOTTOM; 6:5 STATUS_SEL; 4:0 STATUS_N | `0x0001F000` |
| 52 + 6*n* | SM*n*_SHIFTCTRL | 29:25 PULL_THRESH; 24:20 PUSH_THRESH; 19 OUT_SHIFTDIR; 18 IN_SHIFTDIR; 17 AUTOPULL; 16 AUTOPUSH; 4:0 IN_COUNT | `0x000C0000` |
| 53 + 6*n* | SM*n*_ADDR | read only: the PC | 0 |
| 54 + 6*n* | SM*n*_INSTR | read: the instruction that runs next (a forced instruction waiting for its edge, else the EXEC latch if full, else the word at the PC); write: a forced instruction (10.3) | |
| 55 + 6*n* | SM*n*_PINCTRL | 31:29 SIDESET_COUNT; 28:26 SET_COUNT; 25:20 OUT_COUNT; 19:15 IN_BASE; 14:10 SIDESET_BASE; 9:5 SET_BASE; 4:0 OUT_BASE | `0x14000000` |
| 0x80 | ID | read only: `0x4E530200` ("NS", ISA 2.0); v1.2 reads `0x4E530102` | |
| 0x81 | NSDEBUG | sticky, write 1 to clear: 3:0 ILLEGAL; 11:8 FORCE_ERR | 0 |
| 0x82 | PAD_OEINV | 7:0: invert the output enable of pins 0-7 (section 4) | 0 |
| 0x83 | TS | read only: the timestamp (9.1) | 0 |
| 0x84 | NSCTRL | 3:0 WAIT_TIMEOUT, one bit per lane (9.2) | 0 |
| 0x85 | TRIG_CTRL | 0 ARM; 6:4 FLAG; 10:8 PIN; 11 INVERT; 18:16 STATE, read only (9.3) | `0x00000700` |
| 0x86 | TRIG_DELAY | 23:0 (9.3) | 0 |
| 0x87 | TRIG_WIDTH | 23:0; 0 holds the pulse (9.3) | 0 |
| 0x88 | MATCH_CTRL | 0 EN; 3:1 FLAG; 8:4 STROBE; 9 FALL; 14:10 QUAL; 15 QUAL_LEVEL; 23:16 PATTERN; 31:24 MASK (9.4) | 0 |
| 0x89 | CRC_CTRL | 0 EN; 2:1 LANE; 3 OUT (9.5) | 0 |
| 0x8A | CRC | the CRC-32C so far; a write sets it (9.5) | 0 |
| 0x90 + 8*n* | lane *n* debug, read only | +0 X; +1 Y; +2 ISR; +3 OSR; +4 SHIFTCNT (5:0 ISR count, 13:8 OSR count); +5 STATE (4:0 delay, 8 stalled, 9 EXEC latch full, 31:16 EXEC latch); +6 divider counter | |
| 0xB0 and above | the data plane | v2 (14.3); reads 0 on v1.2 | |

Bits and indexes not listed read 0 and ignore writes. The reset values are PIO's. Writing a burst
from SM*n*_CLKDIV onward reaches SM*n*_INSTR, which forces an instruction: write PINCTRL on its own,
as `sw/nandseq/host.py` does.

### 10.2 Reset and RESTART

`rst_n` resets everything to the values in section 3 and 10.1, at once, without waiting for a clock
edge. The chip leaves reset on the second rising edge of `clk` after `rst_n` rises (D10), so the host
starts its first SPI frame no earlier than that; the whole-chip tests wait exactly two cycles. The
instruction memory becomes all 0, so a lane that starts too early spins on `JMP 0`.

RESTART returns a lane to its reset state: PC, X, Y, ISR, OSR and their counts, the delay, the stall
flag, the EXEC latch, a forced instruction that has not run yet, the divider and both FIFOs, and it
clears the lane's sticky flags. It keeps the
configuration, the instruction memory, the pins and the IRQ flags, which other lanes may own, and it
leaves the other lanes alone. This differs from PIO,
whose restart keeps PC, X, Y and the OSR: a full reset is easier to reason about, and a forced `JMP`
sets any start address.

**Deselection.** When the Tiny Tapeout mux deselects the design, it loses power and every bit of
state. The host reloads the program after every selection; the SPI port is the only way in. Until the
host enables a lane, forces an instruction, writes `PAD_OEINV` or sets up the trigger, no bidirectional pin is
driven and every output pin stays 0 (proven: `formal/`, P4).

### 10.3 Forced instructions

The host can run one instruction on a stopped lane (EN = 0), for setup: set pin directions, load X,
jump to an entry point. The lane takes it on the edge of the write and runs it on the next edge
(D16); the lane is still stopped then, since enabling it would take a second write. It ignores the
divider and its own delay. It side-sets. It moves the PC only if it is a taken `JMP` or writes the PC. Afterwards the delay counter and
the stall flag are 0, and the EXEC latch holds a value only if the forced instruction was an EXEC.

A forced instruction that would stall (for example `PULL` with an empty FIFO, or any `IRQ` with
wait) is dropped with no effect and sets `FORCE_ERR` on the edge it would have run. A forced
instruction written while the lane runs is dropped on the edge of the write and sets `FORCE_ERR`
there. A RESTART of the lane on the edge between drops it with no flag, as RESTART discards whatever
the lane does on its edge (10.2).

### 10.4 Status flags (FDEBUG and NSDEBUG)

Each lane has six sticky flags. Four sit in FDEBUG at PIO's positions, two in NSDEBUG.

| Flag | Set when |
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
- **D3** (2026-12-11, revised in v1.1): four lanes sharing one 32-word memory, like one PIO block.
  The second bank of 32 words is not built: area goes to lanes first, and a second bank can be added
  in v1.2 if the four-lane layout leaves room. Layout of 2026-12-13, with the reset of D10: four
  lanes use 49 % of the 8×4 tiles and meet timing at 40 MHz at all three corners; Metal3, the only
  horizontal routing layer, is already 80 % used in global routing, so the second bank stays out.
  Measurements are in the README's results table.
- **D4** (open from v0 to v2): integer or 16.8 fractional divider. Integer only (14.10); the FRAC field
  exists and reads 0. PIO programs do not encode the divider, so either choice keeps compatibility.
- **D5** (new): full lane reset on RESTART (10.2), and forced instructions only on a stopped lane
  (10.3). Both remove cases where the result would depend on what the lane was doing.
- **D6** (new): one exact autopull refill rule (5.6), so the model and the RTL can be compared cycle
  by cycle. Documented as the only known timing difference from PIO silicon.
- **D7** (v1.1): PIO's register map and field layout, at PIO's offsets divided by 4. A host port of the
  Pico SDK writes the values it already computes; `test/test.py` runs Raspberry Pi's `pio_i2c.c`
  ported this way. Our own registers (ID, NSDEBUG, PAD_OEINV, lane debug) sit at 0x80 and above.
- **D8** (v1.1): two registers for timing only. Each lane prefetches the instruction at its next PC
  (with a host write on the same edge forwarded), and computes its divider tick one edge early. Both
  move work off the path that the v1 GDS run failed on, and neither changes behavior: the
  differential test checks it every cycle, and `formal/` proves it (P1, P2).
- **D9** (v1.1): `PAD_OEINV`, the pad-level output-enable inversion that RP2040 has in its GPIO block.
  Raspberry Pi's `i2c.pio` relies on it to drive an open-drain bus without extra instructions.
- **D10** (v1.1, 2026-12-13): reset asserted asynchronously and released synchronously, by two flops
  in `project.v` (10.2). Every flop now takes its reset value through its own reset pin. Before, the
  reset was synchronous, and synthesis merged it into each flop's D logic. For one flop (lane 3's TX
  FIFO level, bit 1) the merged logic gives 0 during reset whatever the flop holds, so the silicon
  would have reset correctly. In gate-level simulation, though, it gives X while the flop is X, so
  the flop stayed X from power-up to the end. The gate-level test caught this. `rst_n` also comes from
  the demo board's microcontroller, not in step with `clk`, and the two flops make every flop leave
  reset on the same edge.
- **D11** (v1.2, 2026-12-15): the storage extensions use encodings PIO leaves reserved only where a
  lane must name the feature (source 100, `TS`); everything else is a shared unit the host sets up, and
  lanes reach it through PIO's own IRQ flags. A lane fires the power cut with `irq set`, waits for it
  with `irq wait`, and the bus match needs no lane at all. Nothing new is decoded in the lanes' hot
  path, and a PIO program cannot reach any of it by accident.
- **D12** (v1.2): the `WAIT` timeout spends X instead of adding a counter and a flag (9.2). X already
  has a 32-bit decrementer for `JMP X--`; `JMP !X` is the timeout branch, and X tells how long the
  wait took. The cost: a timed wait uses X, and "the condition came true on the last tick" looks like
  a timeout unless the program tests the pin again.
- **D13** (v1.2): one trigger, counted in clock cycles, firing once per arming (9.3). Clock cycles,
  not lane ticks, so a 25 ns cut resolution does not depend on any lane's divider. Once per arming,
  because a looping program that cut power twice would ruin an experiment; `formal/` proves it (P6).
  Revised 2026-12-25: the pin is a flip-flop of its own (section 4). Before, it was decoded from the
  trigger's state. From armed (001) to delay (010) two bits change, and when bit 1 is the faster one
  the pin shows pulse (011) for a moment: a second cut that no clock cycle has. P6 and all tests of
  the RTL look at whole cycles, so they passed. A three-lane layout showed it in the gate-level test.
  The pin wins over the lanes, and the reset value (PIN = 7) drives nothing, so a chip that was never
  told about the trigger behaves as v1.1 (P4).
- **D14** (v1.2): the match unit samples the synchronized pins at the clock rate (9.4). It costs one
  comparator and one flop, and it can watch the chip's own bus or another controller's. The price is
  that it only sees a strobe edge with the data of the next clock edge after it, so it needs data held
  25 ns at 40 MHz; ONFI timing mode 0 asks for 20. The other controller's tDH decides.
- **D15** (v1.2): CRC-32C in one shared engine on one selected lane's `IN PINS` or `OUT PINS` bytes,
  with a one-byte input stage (9.5). The stage keeps the 8-bit CRC network off the lane's path, which
  is the path that limits the clock. CRC-32C, because NVMe/TCP, iSCSI and ext4 use it, so a host can
  compare against a value it already computes. The host reads it; `MOV` op 11 stays reserved (9.6).
  An LFSR scrambler was considered for the same engine and left out until the layout shows room.
- **D16** (v1.2, 2026-12-15): a forced instruction runs one edge after its write (10.3). Until v1.2
  it ran on the edge of the write, so the host bus's data register fed the execute logic directly:
  in the v1.2 layout that was the slowest path, +0.39 ns at the slow corner at 40 MHz, from
  `bus_wdata` through about 37 gates to a pin register. That register also has short paths, to every
  configuration register, so the flow puts hold delay on it, which the long path pays too. Now each
  lane keeps the word in its own 16-bit register and runs it from there on the next edge, like the
  EXEC latch. The host cannot see the difference: an SPI frame takes far longer than one edge. The
  differential test, which writes on consecutive edges, checks the new rule.
- **D17** (v2, 2026-12-25): the host reaches BUF with two SPI commands, not with an address and a
  data register. A register frame moves on to the next index after each word, so every word would cost a
  frame of its own: 6 bytes on the wire for 4 of data, where BUF_WRITE has 3 bytes of overhead for a whole page.
- **D18** (v2): a reset leaves BUF undefined (B8) instead of clearing it. The SRAM has no reset, and
  a circuit that walks through 1,024 words would only hide a host that reads what it never wrote.
- **D19** (v2): a chip without BUF does not know BUF's commands (B10). It is then v1.2 for every input, but for the
  number in `ID`, which can be proven (P7) and needs no argument about corner cases. `DP_INFO` lets a host ask first.
- **D20** (v2): the SPI port promises a time, 3 clock cycles (B7), and not only a top speed for SCK.
  A test at clk/8 cannot tell 3 cycles from 4 in a simulation without delays, but on a board the fourth
  would use up all that is left for the pins and the host.

- **D21** (v2, 2026-12-25): experiments run from a list of eight commands (SCRIPT), not on a small
  processor. A command is a register write, a wait, or a jump, so whoever can drive the chip from a host can
  write a script, and a host library can record one. It has no pipeline, no interrupts and no cache, so its
  cycles can be counted by hand (S8).
- **D22** (v2): the units write registers and pop FIFOs through the host port's own output flip-flops.
  The core sees one bus, as in v1.2, and no path in it got longer. The other way, new inputs on the core,
  would have cost the proof that the core is v1.2's, but for the number in `ID`.
- **D23** (v2): while a script runs the host is locked out (H2). Priorities alone would also keep the
  units going, but every write of the host could still move something by a cycle, and "the same image takes
  the same cycles" would be a hope. Now it is a proof (P8).
- **D24** (v2): a word is never copied more than needed. FEED's one word register is also its
  generator's state, DRAIN's is also the expected word, and DRAIN works on a word while it still lies in the
  lane's FIFO. That saves about 100 flip-flops, and the price is F2's last sentence.
- **D25** (v2): the generator is xorshift32 (Marsaglia, 2003): 61 XOR gates for 32 new bits on every
  clock cycle, and all 2^32 - 1 words before one comes back. TRACE uses the same step. In a plain shift
  register two errors on neighboring pins, one cycle apart, cancel out; here an error spreads at once.
- **D26** (v2): STORE uses BUF on every third cycle only. Without the pause, FEED, DRAIN and STORE
  could fill every cycle, and the host would read an old word without knowing it. With it the wait has a
  bound (P9).

## 13. How this page is checked

1. `sw/tests/`: unit tests for the assembler (every encoding) and the model (every rule above has at
   least one test).
2. `test/lane/`: the differential test. Random programs, random configuration, random pins and FIFO
   traffic, random settings of the storage extensions; the RTL and the model are compared on every
   register, pin, output and FIFO entry and every extension's state, every cycle.
3. `test/`: whole-chip tests through the SPI port: UART TX and RX, SPI modes 0 and 1, I2C at 100 and
   400 kHz with clock stretching, two lanes running UART and SPI at once, four lanes started on one
   edge, two lanes that wait for each other, and a pin-by-pin lockstep against the model. The same
   tests run on the gate-level netlist (`make GATES=yes`), and `flow/gl_xcheck.py pins` checks that
   every output pin of that netlist comes straight from a flip-flop (section 4).
4. `formal/`: properties proven by k-induction for every input sequence (prefetch, divider, FIFOs,
   quiet pins until set up, the SPI port, one power cut per arming), and `lane_v12.py` and
   `core_v12.sh`: the lanes and the core are still, cycle by cycle, those of tag `v1.2-rc1`, but for the
   number in `ID`.
5. `test/mutation/`: known bugs put into the model one at a time; the differential test must catch
   every one. The data plane has its own list (14.11).
6. ONFI NAND flash: `programs/onfi.pio` against a NAND model that checks 22 minimum times of ONFI timing
   mode 0 on every edge (`sw/nandseq/onfi.py`), on the model (`sw/tests/test_onfi_program.py`) and on
   the whole chip through the SPI port (`test/test_onfi.py`). `sw/tests/test_onfi.py` shows that the
   NAND model catches each timing violation alone.

If the model and the RTL disagree, the usual cause is a rule this page did not state clearly. The fix
starts here.

## 14. The data plane (v2)

*Sections 1-13 are v1.2. v2 changes one thing there, the number in `ID` (10.1), and adds this section. 14.10
lists what was left out.*

An experiment on a storage device is a loop: write a page, cut the power on some clock cycle, power up, read
the page back, count the wrong bits, move the cut, again. On v1.2 the host runs that loop through the SPI
port. That is slow, as a page of 2,112 bytes takes 1.7 ms at SCK = 10 MHz and 0.21 ms on an ONFI bus in
timing mode 0. And no two rounds are alike, because the host is never late by the same amount twice.

With the data plane the loop is an **image**: up to 4 KB, a script and its data, that the host writes into a
memory on the chip. The host says GO. The chip runs the experiment by itself and leaves the results in the
same memory.

```
           ┌─► SCRIPT ──► any register, as if the host wrote it
           │
 host ◄─► BUF ─► FEED ──► TX FIFO ──► lane ──► pins ──► the device
           ▲                                    │           │
           │                                    ▼           │
           │                                  TRACE         │
           └── DRAIN ◄── RX FIFO ◄── lane ◄── pins ◄────────┘
               CHECK, SNIFF
```

What the data plane promises:

1. **Same image, same cycles.** From GO to the end, what the chip does on every clock cycle follows from the
   image, from the state at GO and from what the device answers. Nothing the host sends in the meantime,
   except STOP, moves a single cycle (proven: `formal/`, P8). One condition: the lane programs do not read
   pins 16-18, because those are the host's own SPI pins.
2. **Off is v1.2.** After reset every unit is off, and until the host uses one the chip is v1.2, on every
   clock cycle (proven: P7). One number is different on purpose: `ID` reads 2.0.
3. **Nothing new is wired to the lanes.** The units do what a host can do: they write registers and pop RX
   words. They tell each other that something is done with the IRQ flags, as lanes do (D11).
4. **A dead SRAM costs only the data plane.** There is no CMOS5L SRAM silicon yet, so the instruction
   memory stays in flip-flops and no lane depends on BUF.
5. **Data loss is never silent** (10.4).
6. **Nothing here knows about NAND.** NAND is in the programs and in the image, not in the registers.

### 14.1 BUF: a memory the host can write and read

BUF is an SRAM of N words of 32 bits. N is 1024 (4 KB; a page of 2,048 + 64 bytes fills 528 words) or 512,
and is fixed when the chip is built. A chip can also be built without BUF; N is then 0, and the units of
14.4 to 14.8 are not there either.

Two SPI commands reach it. A is the address of a word; W0, W1, ... are the words at A, A + 1, ...

| Byte of the frame | `0x09` BUF_WRITE: MOSI | MISO | `0x0A` BUF_READ: MOSI | MISO |
|---|---|---|---|---|
| 0 | `0x09` | status | `0x0A` | status |
| 1 | A, bits 15:8 | status | A, bits 15:8 | status |
| 2 | A, bits 7:0 | status | A, bits 7:0 | status |
| 3 | W0, bits 31:24 | status | anything (the dummy byte) | status |
| 4 | W0, bits 23:16 | status | anything | W0, bits 31:24 |
| 5 | W0, bits 15:8 | status | anything | W0, bits 23:16 |
| 6 | W0, bits 7:0 | status | anything | W0, bits 15:8 |
| 7 | W1, bits 31:24 | status | anything | W0, bits 7:0 |
| 8 and on | W1, W2, ... | status | anything | W1, W2, ... |

So byte 3 + 4*k* + *b* of a BUF_WRITE, and byte 4 + 4*k* + *b* of the answer to a BUF_READ, is byte *b* of word
*k*, where byte 0 is bits 31:24. *Status* is the status byte that the other commands send
([info.md](info.md)). For example, with N = 1024 the frame `09 03 ff 11 22 33 44 55 66 77 88` writes
0x11223344 to the last word and 0x55667788 to word 0, and `0a 03 ff 00 00 00 00 00 00 00 00 00` answers
`11 22 33 44 55 66 77 88` in its last eight bytes.

**Rules**

- **B1. Size.** `DP_INFO` (0xB0) reads N in bits 15:0. It is read only.
- **B2. Addresses.** Word *k* of a frame is the one at (A + *k*) mod N. So the bits of A above BUF's size are
  ignored (they are reserved: send 0), and a frame that runs past the last word goes on at word 0.
- **B3. Whole words.** A word is written when the SCK edge of its last bit arrives. If CS_N rises before
  that, BUF keeps the old word; the words before it in the frame are written.
- **B4. Reading changes nothing.** A BUF_READ may ask for any number of words and may end at any bit.
- **B5. Order.** A frame sees everything that the frames before it wrote. (While a script runs, BUF_WRITE
  writes nothing: H2.)
- **B6. MISO** carries the status byte in every byte that returns no word of BUF, as the table says.
- **B7. Speed.** SCK runs at clk/4 at most, and at clk/8 at most when the host reads MISO, so for every
  BUF_READ. CS_N falls at least 4 clock cycles before the first rising edge of SCK, stays low for at
  least 2 cycles after the last one, and stays high for at least 2 cycles between frames. A bit of MISO is
  valid 3 clock cycles after the falling edge of SCK (the first bit: of CS_N), plus the delay of the
  pins. At clk/8 that leaves one clock cycle, 25 ns at 40 MHz, for the pins, the board and the host.
- **B8. Reset** promises nothing about BUF. After power-up and after every reset its content is
  undefined: write a word before you read it.
- **B9. Nobody else notices.** BUF frames change no register, FIFO, IRQ flag or lane pin, and cost no lane
  a clock cycle.
- **B10. Without BUF** (N = 0), `DP_INFO` reads 0 and `0x09` and `0x0A` are unknown commands: the chip
  ignores the frame, with the status byte on MISO to its end. v1.2 does the same and also reads 0 at 0xB0,
  so a host can ask any version of the chip for the size of its BUF.

**Bytes and words.** BUF holds the words that the FIFOs hold, and like TXF_PUSH32 and RXF_POP32 the port
sends each word as a number, most significant byte first. Which byte of a word reaches the pins first
is the lane's business: `SHIFTCTRL` decides. `programs/onfi.pio` shifts right, so the first byte of a page is
bits 7:0 of its first word, which is the *last* of the four bytes that BUF_READ returns for that word.

**Why a dummy byte.** The SRAM takes 3 clock cycles from a request to a word that is ready to send. At
clk/8, W0 would be due 4 cycles after the last bit of the address, and the units use the SRAM's only port
before the host does (H1). The dummy byte adds 64 cycles; the host waits 12 at most (H4). Each later word is
read while the one before it goes out.

### 14.2 A chip with fewer lanes

The layout decides whether v2 has four lanes or three. The register map has room for four either way,
and the chip says how many there are.

- **L1. How many.** `DBG_CFGINFO` bits 11:8 (PIO's SM_COUNT) read L, the number of lanes. Lanes 0 to
  L - 1 are there. A host needs to read nothing else; v1.2 reads 4.
- **L2. A lane that is not there** reads as stopped, empty, and with a full TX FIFO:

  | Where | Bits | Read |
  |---|---|---|
  | `FSTAT` | TXFULL, TXEMPTY, RXEMPTY | 1 |
  | status byte | TX full | 1 |
  | `FSTAT` RXFULL, the status byte's RX not empty, `CTRL` EN, `FLEVEL`, `FDEBUG`, `NSDEBUG` | | 0 |
  | `RXFn`, `SMn_*`, lane debug | all | 0, not the reset values of 10.1 |

  Full, on purpose: a host that waits for room before it pushes, as it must, never pushes to such a lane.
  It waits forever instead of losing its data, so on a chip with too few lanes a program stops at its
  first word, which is where the mistake is. No lane that is there reads full and empty at once.
- **L3. What is written to it does nothing**, to it or to any other lane: `TXFn`, `SMn_*`, a forced
  instruction, its bits in `CTRL`. No flag is set either. So a host that pushes without looking at TX full
  can lose data without a sign (14.10).
- **L4. The units that name a lane** keep what was written and read it back (`NSCTRL`, the lane in
  `CRC_CTRL`), and nothing comes of it: a lane that is not there never waits and never moves a byte. FEED and
  DRAIN wait for such a lane for ever, as its TX FIFO is always full and its RX FIFO always empty, so a WAIT
  with a limit finds the mistake.

### 14.3 The registers

They are at 0xB0-0xBF, where v1.2 reads 0. The host writes and reads them like any other register, and so
does a script. All are 0 after a reset, `DP_INFO` apart. Registers that are write only read 0, and so do bits
that are not listed, which ignore writes. 0xC0-0xFF stay free.

| Index | Name | Fields |
|---|---|---|
| 0xB0 | `DP_INFO` | read only: 15:0 N, the words of BUF |
| 0xB1 | `SCRIPT_CTRL` | write: 9:0 ADDR; 16 GO; 17 STOP. Read: 9:0 PC, the word of the script that comes next; 16 RUN |
| 0xB2 | `SCRIPT_RP` | 9:0 where the next STORE goes |
| 0xB3 | `FEED_DATA` | write only: the generator's next word, so before a transfer its seed |
| 0xB4 | `FEED_AREA` | 9:0 PTR; 31:16 COUNT, in words |
| 0xB5 | `FEED_CTRL` | write only, starts FEED: 1:0 LANE; 4 GEN; 5 SNIFF; 10:8 FLAG; 11 FLAG_EN |
| 0xB6 | `DRAIN_DATA` | write only: the seed of the words CHECK expects |
| 0xB7 | `DRAIN_AREA` | 9:0 PTR; 31:16 COUNT, in words |
| 0xB8 | `DRAIN_CTRL` | write only, starts DRAIN: 1:0 LANE; 4 GEN; 5 SNIFF; 6 STORE; 7 CHECK; 10:8 FLAG; 11 FLAG_EN; 12 INV; 13 CLEAR |
| 0xB9 | `SNIFF_CTRL` | write only: 0 LSB_FIRST; 1 HIGH_FIRST |
| 0xBA | `SNIFF_POLY` | write only: the polynomial |
| 0xBB | `SNIFF_DATA` | the CRC so far; a write sets its start value |
| 0xBC | `CHECK_COUNT` | 15:0 bits that should be 0 and read 1; 31:16 bits that should be 1 and read 0. Any write clears CHECK |
| 0xBD | `CHECK_FIRST` | read only: 7:0 DQ, the bits of a byte that were ever wrong; the first wrong byte: 9:8 BYTE, its place in the word, and 31:16 LEFT, the COUNT at that word |
| 0xBE | `TRACE` | the signature of the pins; any write sets it to 1 |
| 0xBF | `DP_STATUS` | read only: 0 SCRIPT, 1 FEED, 2 DRAIN is at work; 3 ERRORS, CHECK has counted a wrong bit. Sticky, write 1 to clear: 8 TIMEOUT; 9 BAD; 10 LOST |

`sw/nandseq/isa.py` has all of these, and `sw/nandseq/script.py` builds images.

### 14.4 SCRIPT: the experiment as a list of commands

A script is a list of words in BUF. Bits 31:28 of a word say which command it is.

| 31:28 | Command | Other fields | What it does |
|---|---|---|---|
| 0 | END | 17:10 MASK | sets the IRQ flags in MASK, and the script ends |
| 1 | WRITE | 17:10 REG; 25:18 N; 26 PACK; 27 SAME | the next N words of the script go to the registers REG, REG + 1, and so on; with SAME, all of them to REG. With PACK a word carries two 16-bit values, the low half first, and N counts values |
| 2 | STORE | 17:10 REG; 25:18 N | the registers REG, REG + 1, and so on go to BUF at `SCRIPT_RP`, which moves on by one for each |
| 3 | WAIT | 12:10 FLAG; 13 CLEAR; 14 NONE | waits until the IRQ flag FLAG is set, and with CLEAR then clears it. The next word of the script is the limit in clock cycles; 0 is no limit. With NONE it waits for no flag, only for that many cycles |
| 4 | LOAD | 9:0 VAR; 17:10 REG | the word at VAR goes to the register REG |
| 5 | ADD | 9:0 VAR; 27:10 IMM | adds IMM, a signed number, to the word at VAR |
| 6 | DJNZ | 9:0 VAR; 19:10 TARGET | subtracts 1 from the word at VAR, and goes on at TARGET unless that word is 0 now |
| 7 | JUMP | 2:0 COND; 19:10 TARGET | goes on at TARGET if COND is true. COND 0: always; 1: CHECK has counted a wrong bit; 2: it has not; 3: TIMEOUT is set; 4: it is not. 5-7 are reserved |

**Rules**

- **S1. GO starts clean.** A write of GO to `SCRIPT_CTRL` starts the script at the word ADDR. It also puts
  away what the last run left: FEED and DRAIN stop, CHECK is cleared, TIMEOUT and BAD are cleared, and TRACE
  is 1. While a script runs, GO does nothing. The lanes, the pins and the other registers stay as they are:
  an image that must not depend on the past sets up what it uses, beginning with RESTART for its lanes.
- **S2. One after the other.** The commands do what the table says, in order. A register that a script
  writes does what it does for the host: a write to `TXFn` pushes, one to `SMn_INSTR` forces an instruction.
  STORE reaches the data plane's registers only; another index stores 0. It stores LOST as 0, because that
  bit is about the host.
- **S3. Numbers wrap.** Sums are modulo 2^32, addresses modulo N, register indexes modulo 256. N = 0 in
  WRITE and STORE means 256.
- **S4. Time runs out visibly.** When a WAIT reaches its limit, the script goes on with the next command and
  TIMEOUT is set. A flag that is set by the last cycle still counts. NONE never sets TIMEOUT.
- **S5. No command.** A word with 8-15 in bits 31:28 ends the script and sets BAD.
- **S6. STOP** ends the script, FEED and DRAIN at once, wherever they are. It is the only write of the host
  that works while a script runs. If GO comes with it, STOP wins.
- **S7. A script is data.** It can change words of BUF that are executed later, its own operands included.
  That is how it keeps variables, and how one loop runs with a new address or a new delay every round.
- **S8. Cycles.** If no other unit wants BUF or the bus at that moment, a command takes this many clock
  cycles. What it wrote last into a register is there one cycle later.

  | Command | Clock cycles |
  |---|---|
  | END, JUMP | 4 |
  | LOAD, ADD, DJNZ | 8 |
  | WRITE | 4 + 4N; with PACK 4 + N + 3 for each word |
  | STORE | 3 + 3N |
  | WAIT | 7 + the cycles it waits, 1 at least; one more if it clears a flag |

One round of the power-cut experiment, as a script. `delay`, `rounds`, `program` and `read` are places in BUF:

```
round:  LOAD  delay, TRIG_DELAY       when this round's cut comes, in cycles after the 10h cycle
        WRITE TRIG_CTRL, arm          the trigger waits for the bus match to see 10h (9.3, 9.4)
        WRITE DRAIN_AREA, DRAIN_CTRL  take the four words that the lane sends when the device is busy, then ready
        WRITE FEED_AREA, FEED_CTRL    command, address, a page of data, 10h: 24 words for the lane
        WAIT  flag 0                  DRAIN has all four, because the power is off and lets R/B# go up
        WAIT  none, 520               the pulse ends, and the device powers up
        ...                           RESET, then READ: twice the same three commands with other words
        WRITE DRAIN_AREA, DRAIN_CTRL  now with CHECK: the page that comes back against the data in BUF
        WRITE FEED_AREA, FEED_CTRL    "read 64 bytes", one word
        WAIT  flag 0
        STORE CHECK_COUNT, 4          the wrong bits, where the first one was, TRACE, DP_STATUS
        ADD   delay, 960              the next cut comes 24 µs later,
        ADD   program + 3, 64         two pages on, as a cut in an odd page also hurts the page before it,
        ADD   read + 3, 64            and there it is read back
        DJNZ  rounds, round
        END   flag 6
```

`sw/nandseq/powercut.py` builds it, and `test_dp_power_cut_experiment` runs it: 144 words of BUF for three
rounds. The chip's counts equal what is in the model of the flash, bit by bit.

A page need not fit into BUF. FEED can make its data with the generator, and CHECK then makes the same data to
compare with (14.5, 14.6). The experiment with pages of 8,192 bytes is an image of fewer than 160 words.

### 14.5 FEED: words to a lane

- **F1. What goes.** A write to `FEED_CTRL` starts FEED: COUNT words go into the TX FIFO of LANE, in order,
  from BUF at PTR on. PTR and COUNT are always those of the word in work. When COUNT is 0, all words are in
  the FIFO, and with FLAG_EN the IRQ flag FLAG is set. A transfer of 0 words only sets the flag.
- **F2. The generator.** With GEN the words do not come from BUF. The first one is `FEED_DATA`, and each next
  one is made from the one before by *x ^= x << 13; x ^= x >> 17; x ^= x << 5* (xorshift32). The words
  repeat after 2^32 - 1 of them; from 0 comes only 0. After the transfer `FEED_DATA` is the next word, so
  another transfer goes on where this one stopped. A transfer from BUF overwrites it.
- **F3. Never too much.** FEED pushes a word only when the FIFO has room. A slow lane makes it wait.
- **F4. Stop first.** A write to `FEED_DATA` or `FEED_AREA` stops a transfer that is still in work, and its
  flag is not set.
- **F5. Cycles.** With room in the FIFO, and nobody else on BUF or the bus, a word takes 4 clock cycles from BUF
  and 2 from the generator, and 8 more with SNIFF.

### 14.6 DRAIN and CHECK: words from a lane

- **R1. What comes.** A write to `DRAIN_CTRL` starts DRAIN: it takes COUNT words out of the RX FIFO of LANE, and
  waits for them if it has to. PTR, COUNT, FLAG and FLAG_EN are like FEED's, and a write to `DRAIN_DATA` or
  `DRAIN_AREA` stops it.
- **R2. What happens to a word.** With STORE it goes to BUF at PTR. With CHECK it is compared, see C1. With
  both, CHECK gets the word that was at PTR before STORE overwrites it. With neither the word is dropped.
- **R3. The lane's words are DRAIN's.** A word leaves the FIFO when DRAIN is done with it, not before. While
  DRAIN is at work the host cannot pop from that lane: such a pop does nothing and sets LOST.
- **R4. Cycles.** With a word there, and nobody else on BUF or the bus, a word takes 3 clock cycles, 1 more with
  STORE, 3 more with CHECK, 2 more if CHECK reads BUF, and 8 more with SNIFF.
- **C1. What is right.** CHECK compares a word with the one in BUF at PTR, or with GEN with the generator's,
  which is FEED's (F2) with its own state, `DRAIN_DATA`. With INV the inverse is right: seed 0 and INV is a
  page of FFh.
- **C2. Two counts.** A flash cell fails in two ways, so `CHECK_COUNT` has two sums: bits that should be 0 and
  read 1, and bits that should be 1 and read 0. A sum that reaches 65535 stays there.
- **C3. Where.** `CHECK_FIRST` has the first wrong byte since the last clear, counted from the low end of its
  word, and which bits of a byte (DQ lines) were ever wrong. The word's place in its transfer is the COUNT
  that the transfer began with, minus LEFT.
- **C4. It adds up** over transfers until it is cleared: by CLEAR in `DRAIN_CTRL`, by a write to `CHECK_COUNT`,
  or by GO.

### 14.7 SNIFF: a CRC of the words on their way

FEED or DRAIN with SNIFF set passes its words through one CRC register of 32 bits. The name is that of the
RP2040's DMA, which has the same unit.

- **N1. The CRC.** For each bit of data the register shifts left by one, and if the bit that falls out
  differs from the bit of data, `SNIFF_POLY` is XORed in. A CRC of fewer than 32 bits lies in the high bits:
  its polynomial, its start value and its result are shifted up.
- **N2. The order of the bits.** The byte in bits 7:0 of a word goes first, or with HIGH_FIRST the one in
  31:24. In each byte the highest bit goes first, or with LSB_FIRST the lowest. A CRC that is defined on
  reflected data then has its bits in `SNIFF_DATA` in reverse order.
- **N3. Whole words.** A word takes 8 clock cycles, and FEED or DRAIN waits for it. If both use the one CRC
  register, each word is taken whole, DRAIN's first.

| CRC | LSB_FIRST | `SNIFF_POLY` | start | the result is |
|---|---|---|---|---|
| ONFI parameter page, CRC-16 | 0 | 0x80050000 | 0x4F4E0000 | bits 31:16 |
| CRC-32 (Ethernet, zip) | 1 | 0x04C11DB7 | 0xFFFFFFFF | all bits, reversed and inverted |
| CRC-32C (iSCSI, NVMe) | 1 | 0x1EDC6F41 | 0xFFFFFFFF | all bits, reversed and inverted |
| CRC-8 (SMBus) | 0 | 0x07000000 | 0 | bits 31:24 |

### 14.8 TRACE: one number for every pin on every cycle

- **T1. What it is.** GO sets `TRACE` to 1. On every clock cycle on which a script runs, it steps like the
  generator (F2) and is XORed with the output pins as they are on that cycle: 7:0 `uio_out`, 15:8 `uio_oe`,
  22:16 `uo_out[6:0]`. It keeps its value when the script ends. A write starts it again at 1, so a script
  can have a signature for each round.
- **T2. What it says.** Two runs with the same number did the same on every pin and every cycle; the chance that
  they did not, and the numbers are equal all the same, is about 2^-32. So an experiment that ran in the model, on the RTL, on the netlist and on the chip needs
  one comparison. MISO is not in it, since it belongs to the host.

The device is part of an experiment. A program that waits for a real NAND's R/B# waits a little longer or
shorter each time, and the signature shows that. For equal signatures the device must answer on the same
cycles, as a model does; a round that does not wait for the device is the same in any case.

### 14.9 The host in the meantime

- **H1. Who goes first.** BUF has one port, and the registers have one bus. If several want one of them on
  the same clock cycle, the order is DRAIN, FEED, SCRIPT, and for BUF then the host. The others ask again on
  the next cycle.
- **H2. While a script runs the host can look but not touch.** It can read registers, the status byte and
  BUF. Its register writes, pushes, forced instructions, RX pops and BUF_WRITEs do nothing, and set LOST.
  STOP is the exception (S6).
- **H3. Without a script the host goes first** on the bus. A unit that wanted the same cycle asks again on
  the next one, and nothing is lost.
- **H4. The host is not forgotten.** Whatever the units do, an access of the host to BUF waits 12 clock cycles at
  most (proven: `formal/`, P9), and the dummy byte gives it 64.
- **H5. Reading registers** is promised at SCK = clk/8 and slower, as everywhere (B7). A faster host that
  reads a register of the data plane may get the value of the register before it.

### 14.10 What was left out

| | |
|---|---|
| a flag for a push to a missing lane | 10.4 promises that data loss is never silent, and L3 breaks it: a push to a lane that is not there is dropped without a flag. It stays so: TX full says it before the push, `DBG_CFGINFO` before that, and the flag would be a flip-flop for a lane that the chip was built without |
| FRAC, the fractional clock divider | left out. It would change what a lane does, and v2's lanes are proven to do what v1.2's do, so that all that was shown for v1.2 still counts. A program that sets the field (bits 15:8 of `SMn_CLKDIV`, as on PIO) gets the whole-number divider |
| a table of delays (TSET) and injected errors (INJ) | left out. A script can change the delay field of an instruction, or a word of BUF, between two rounds |
| a logic analyzer (REC) | left out. `TRACE` answers the question that matters here, whether two runs were the same |
| Manchester coding (ENC) | left out: a lane program does it |
| one FEED and one DRAIN for each lane | left out: one bus at a time is the storage case, and the area is short |

### 14.11 How this section is checked

There is a model of the data plane, `sw/nandseq/dataplane.py`, exact to the clock cycle like the model of the
lanes. Three things tie it to this page and to the RTL:

1. **The model keeps the rules.** `sw/tests/test_dataplane.py` has a test for every rule of 14.4 to 14.9; the
   test's name begins with the rule's. The right answers come from elsewhere where that is possible: from
   zlib's CRC-32, from the pins, from what the flash model really holds.
2. **The RTL is the model, on every clock cycle.** `test/dp/` runs the whole chip and the model side by side:
   random images, a random host on the SPI pins that never stops talking, random levels on the other pins.
   After every clock edge it compares the state of the core, of every unit and of the host port, and what the
   SRAM is asked to do; at the end it compares all of BUF. A list makes sure that the rare moments were
   there, such as all three units asking for BUF on one edge.
3. **The tests would notice.** `test/mutation/run_rtl_mutants.py` puts 82 bugs into the RTL, one at a time:
   22 for BUF, 7 for missing lanes, 51 for the units and 2 for the match unit (9.4). Each one is caught.

On the chip itself, through its pins, on the RTL and on a gate-level netlist:

| Rules | Tests (`test/`) | Proofs (`formal/`) |
|---|---|---|
| S1-S8 | `test_dp_script`, `test_dp_stop` | |
| F1-F5, R1-R4, C1-C4 | `test_dp_feed_and_drain`, `test_dp_generator_and_check`, `test_dp_counts_stay_at_their_end`, `test_dp_the_host_cannot_pop_from_drain`, `test_dp_a_unit_started_again` | |
| N1-N3 | `test_dp_sniff` | |
| T1, T2 | `test_dp_trace` | |
| H1-H5 | `test_dp_the_host_cannot_change_a_cycle`, `test_dp_the_host_cannot_delay_a_busy_unit`: something from the host on every cycle of a loop, `test_dp_the_host_reads_while_a_script_runs` | H2: P8, H4: P9 |
| all of them in one experiment | `test_dp_power_cut_experiment`: its TRACE is 0x07b297e9 on the model, on the RTL and on a netlist. `test_dp_a_page_as_large_as_buf`: 4,096 bytes that are nowhere in BUF | |

BUF and the missing lanes are older than the model, and have tables of their own:

| Rule | Through the chip's pins, on RTL and netlist (`test/`) | At random against a model | Proof (`formal/`) |
|---|---|---|---|
| B1 | `test_buf_info` | SPI frames (`test/port/`) | |
| B2 | `test_buf_write_then_read`, `test_buf_ignores_the_address_bits_above_its_size`, `test_buf_many_frames_and_registers` | yes | |
| B3 | `test_buf_writes_whole_words_only` | yes; the SRAM itself is compared after every frame | |
| B4 | `test_buf_reading_changes_nothing` | yes | |
| B5 | `test_buf_many_frames_and_registers` | yes | |
| B6 | `test_buf_status_on_miso` | yes | |
| B7 | `test_buf_at_the_limits_of_spi` | yes, at the limits, with SCK at any phase of clk | |
| B8 | `test_buf_after_a_reset`: BUF works again | no word is compared that was not written since the last reset | |
| B9 | `test_buf_leaves_the_lanes_alone` | | |
| B10 | `test_no_buf` | with `BUF_AW=0` | P7: such a chip is v1.2, for every input, but for the number in `ID` |
| L1 | `test_lanes_that_are_there_and_not` | the lanes (`test/lane/`) with `LANES=1` to 4: on every cycle the host reads a random index | |
| L2 | `test_lanes_that_are_there_and_not` | the same | |
| L3 | `test_lanes_that_are_there_and_not` | the same | |
| L4 | `test_lanes_that_are_there_and_not` | the same | |
| promise 2 | | | P7: until a host uses the data plane, the chip does what v1.2 does, but for the number in `ID` |

All whole-chip tests run on a chip with three lanes too; the one that needs four is skipped there, and
says why. `test_buf_random_frames` runs B2 to B6 together, on the netlist too. BUF's model for these is
`sw/nandseq/buf.py`: 14.1 in twenty lines of Python.

The same AI wrote the models, the RTL and this page. So the comparison catches slips, not a rule that all
three misread. The rules are short so that a person can check them.
