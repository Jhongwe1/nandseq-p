# NANDseq-P ISA v1.2

Status: v1.2, four lanes and the storage extensions. This page is the contract. The assembler (`sw/nandseq/asm.py`), the model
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
| 17 | DBG_CFGINFO | read only: 21:16 IMEM_SIZE = 32; 11:8 SM_COUNT = 4; 5:0 FIFO_DEPTH = 4; 31:28 VERSION = 0 | |
| 18-49 | INSTR_MEM0-31 | write only: instruction memory, 15:0 | 0 |
| 50 + 6*n* | SM*n*_CLKDIV | 31:16 INT (0 = 65536); 15:8 FRAC (ignored, reads 0) | `0x00010000` |
| 51 + 6*n* | SM*n*_EXECCTRL | 31 STALLED (read only); 30 SIDE_EN; 29 SIDE_PINDIR; 28:24 JMP_PIN; 16:12 WRAP_TOP; 11:7 WRAP_BOTTOM; 6:5 STATUS_SEL; 4:0 STATUS_N | `0x0001F000` |
| 52 + 6*n* | SM*n*_SHIFTCTRL | 29:25 PULL_THRESH; 24:20 PUSH_THRESH; 19 OUT_SHIFTDIR; 18 IN_SHIFTDIR; 17 AUTOPULL; 16 AUTOPUSH; 4:0 IN_COUNT | `0x000C0000` |
| 53 + 6*n* | SM*n*_ADDR | read only: the PC | 0 |
| 54 + 6*n* | SM*n*_INSTR | read: the instruction that runs next (a forced instruction waiting for its edge, else the EXEC latch if full, else the word at the PC); write: a forced instruction (10.3) | |
| 55 + 6*n* | SM*n*_PINCTRL | 31:29 SIDESET_COUNT; 28:26 SET_COUNT; 25:20 OUT_COUNT; 19:15 IN_BASE; 14:10 SIDESET_BASE; 9:5 SET_BASE; 4:0 OUT_BASE | `0x14000000` |
| 0x80 | ID | read only: `0x4E530102` ("NS", ISA 1.2) | |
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
host enables a lane, forces an instruction or writes `PAD_OEINV`, no bidirectional pin is driven and
every lane output stays 0 (proven: `formal/`, P4).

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
- **D4** (open since v0): integer or 16.8 fractional divider. v1.1 is integer only; the FRAC field
  exists and reads 0. Decide in v1.2 with the four-lane area. PIO programs do not encode the divider,
  so either choice keeps compatibility.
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

## 13. How this page is checked

1. `sw/tests/`: unit tests for the assembler (every encoding) and the model (every rule above has at
   least one test).
2. `test/lane/`: the differential test. Random programs, random configuration, random pins and FIFO
   traffic, random settings of the storage extensions; the RTL and the model are compared on every
   register, pin, output and FIFO entry and every extension's state, every cycle.
3. `test/`: whole-chip tests through the SPI port: UART TX and RX, SPI modes 0 and 1, I2C at 100 and
   400 kHz with clock stretching, two lanes running UART and SPI at once, four lanes started on one
   edge, two lanes that wait for each other, and a pin-by-pin lockstep against the model. The same
   tests run on the gate-level netlist (`make GATES=yes`).
4. `formal/`: properties proven by k-induction for every input sequence (prefetch, divider, FIFOs,
   quiet pins until set up, the SPI port, one power cut per arming).
5. `test/mutation/`: known bugs put into the model one at a time; the differential test must catch
   every one.
6. ONFI NAND flash: `programs/onfi.pio` against a NAND model that checks 22 minimum times of ONFI timing
   mode 0 on every edge (`sw/nandseq/onfi.py`), on the model (`sw/tests/test_onfi_program.py`) and on
   the whole chip through the SPI port (`test/test_onfi.py`). `sw/tests/test_onfi.py` shows that the
   NAND model catches each timing violation alone.

If the model and the RTL disagree, the usual cause is a rule this page did not state clearly. The fix
starts here.
