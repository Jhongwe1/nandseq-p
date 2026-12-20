# NANDseq-P: a PIO-compatible protocol sequencer, verified cycle by cycle

*Write-up for the Jane Street protocol-emulator ASIC competition. Draft for the frozen RTL; every
number here comes from a test or a flow run named next to it.*

## 1. Overview

NANDseq-P is a small chip that speaks protocols it was not designed for. Four lanes, each a tiny
deterministic core, run programs that a host loads over SPI. The lanes use the instruction set of
Raspberry Pi's PIO (the programmable I/O block of the RP2040 and RP2350), so PIO programs that people
have already written are its software library from day one: UART, SPI and I2C in the tests below are
Raspberry Pi's own programs, unchanged.

Three choices shape the design:

1. **Compatibility as a measure of flexibility.** A program written by someone else, for another chip,
   for a protocol this design never considered, either runs or it does not. PIO compatibility turns
   "flexible" from a claim into a test.
2. **Determinism.** Every instruction takes an exact number of cycles, and a Python model predicts
   every pin, register and FIFO entry on every cycle. The RTL is checked against that model cycle by
   cycle, and the model is checked against Raspberry Pi's documentation and programs.
3. **Storage features where PIO programs cannot reach them** (v1.2): a timestamp, a `WAIT` timeout,
   a power-cut trigger, a bus match and a CRC-32C engine, for driving NAND flash (ONFI) and for
   power-loss experiments. A lane reads the timestamp through a source encoding that both RP2040 and
   RP2350 leave reserved; everything else the host turns on through NANDseq-P's own registers, which
   reset to off, and the trigger and the bus match reach the lanes through PIO's own IRQ flags. No PIO
   program can hit any of it by accident.

## 2. Why this design

**Storage controllers already drive the bus with short programs.** A NAND flash operation is a list
of bus cycles. Linux's raw NAND layer says so in its interface: every operation is a list of five
instruction types, command, address, data in, data out and wait for ready (`enum nand_op_instr_type`
in [include/linux/mtd/rawnand.h](https://github.com/torvalds/linux/blob/master/include/linux/mtd/rawnand.h)),
and each controller driver plays the list on its hardware. A vendor's own command, or a new
generation's, is a new list for the same controller driver, not new silicon. NANDseq-P takes that idea one level
down: the list becomes a program on a lane. [programs/onfi.pio](../programs/onfi.pio) has the same
five steps, in 29 instructions.

**Why start from PIO.** Two existing designs run I/O protocols in software:

- Raspberry Pi's PIO: state machines with nine instructions, shift registers, FIFOs and clock
  dividers. Four state machines share 32 instructions, and each instruction takes a known number of
  cycles.
- TI's PRU (in the Sitara AM335x and others): a full 32-bit core at 200 MHz with single-cycle access
  to its pins, and on the AM335x 8 KB of instruction memory and 8 KB of data memory per core
  ([TI SPRAC90](https://www.ti.com/lit/pdf/sprac90)).

A PRU is more general, but it is a different size class. This chip's whole program memory is 32
words of 16 bits, held in 512 flip-flops, and four lanes already fill half of the 8×4 tiles
(section 8). PIO's instruction set is also the one with programs to test against.

**What PIO lacks for storage, and what NANDseq-P adds.**

| Need | Why storage needs it | NANDseq-P |
|---|---|---|
| How long was the device busy? | A NAND's read, program and erase times (tR, tPROG, tBERS) are part of its health and change with wear | `in ts`: a 32-bit count of clock edges, as a source of `IN` and `MOV` |
| Don't hang on a dead device | PIO's `WAIT` waits forever: a NAND that never gets ready hangs the lane, and only the host can tell | a `WAIT` timeout: X is the budget, `JMP !X` branches on a timeout |
| Cut power at an exact time | Power-loss testing: stop a page program at a chosen point and look at what is left | a trigger that pulses a pin a set number of cycles after an IRQ flag |
| Test someone else's controller | Cut power right after an existing controller sends a command, without changing its firmware | a match unit: a byte on pins 0-7 at a strobe edge sets an IRQ flag |
| Check a page without moving it | The SPI link to the host is slower than the NAND bus (section 6) | a CRC-32C engine on the bytes one lane moves |

## 3. Architecture

```
              SPI (host: the demo board's RP2350)
                │
        ┌───────▼────────┐   register writes, one per cycle (PIO's register map)
        │  host SPI port ├──────────────────────────────┐
        └────────────────┘                              │
        ┌───────────────────────────────────────────────▼──────────────┐
        │ shared: 32-word instruction memory · 8 IRQ flags · pins       │
        │ storage units: timestamp · trigger · bus match · CRC-32C      │
        │                                                               │
        │  lane 0      lane 1      lane 2      lane 3                   │
        │  ┌───────┐   ┌───────┐   ┌───────┐   ┌───────┐                │
        │  │config │   │config │   │config │   │config │  CLKDIV, EXECCTRL, SHIFTCTRL, PINCTRL
        │  │divider│   │divider│   │divider│   │divider│                │
        │  │PC X Y │   │PC X Y │   │PC X Y │   │PC X Y │                │
        │  │ISR OSR│   │ISR OSR│   │ISR OSR│   │ISR OSR│                │
        │  │TX  RX │   │TX  RX │   │TX  RX │   │TX  RX │  4 × 32-bit FIFOs each way
        │  └───┬───┘   └───┬───┘   └───┬───┘   └───┬───┘                │
        │      └─ pin writes, highest lane wins ─┘                      │
        └──────────────┬────────────────────────────────────────────────┘
                       │ 2-flop synchronizers in, registered outputs out
            ui_in[7:0] · uo_out[6:0] · uio[7:0]
```

- **Lanes** are PIO state machines: the full PIO instruction set (JMP, WAIT, IN, OUT, PUSH, PULL, MOV,
  IRQ, SET), side-set, delays, autopush and autopull, wrap, EXEC, plus three RP2350 additions.
- **Shared memory, pins and IRQ flags**, as in one PIO block. Lanes synchronize through the IRQ flags
  with exact latencies (`test_two_lanes_wait_for_each_other`), and one register write starts several
  lanes on the same edge (`test_four_lanes_start_together`).
- **The host port** turns SPI frames into register writes. The register map is PIO's (offsets
  divided by 4), so a host can reuse the Pico SDK's register values. The chip loses all state when
  Tiny Tapeout deselects it, so the host reloads programs after every selection.
- **Storage extensions** (v1.2, [isa.md](isa.md) section 9). TS is a 32-bit count of clock edges that
  `IN` and `MOV` read as a source. With the `WAIT` timeout on, a lane's `WAIT` spends X as a budget of
  ticks. Three units are shared: a trigger that turns an IRQ flag into a pulse on a pin a set number
  of clock cycles later, a match unit that sets an IRQ flag when a strobe edge carries a given byte on
  pins 0-7, and a CRC-32C engine on the bytes one lane moves over the pins.

Two registers in each lane exist only for timing and change nothing a program can observe: a
prefetched instruction (the memory word at the next PC, fetched one edge early) and an early divider
tick. Section 8 shows why they were needed, and section 7 how they are proven invisible.

Full contract: [isa.md](isa.md). Pins and host protocol: [info.md](info.md).

## 4. The instruction set on one page

[isa.md](isa.md) is the full contract. This is the part needed to read the rest.

**Encoding.** Every instruction is 16 bits: the opcode in bits 15:13, delay and side-set in 12:8,
operands in 7:0.

| Instruction | 15:13 | Operands (7:0) | What it does |
|---|---|---|---|
| `JMP` | 000 | condition (3), address (5) | jump always, if X = 0, if X ≠ 0 (then decrement X), the same two for Y, if X ≠ Y, if a pin is 1, or if the OSR is not empty |
| `WAIT` | 001 | polarity, source (2), index (5) | stall until a pin, a mapped pin, an IRQ flag or a JMP pin has the polarity |
| `IN` | 010 | source (3), bit count (5) | shift 1-32 bits of the pins, X, Y, zeros, TS, STATUS, ISR or OSR into the ISR |
| `OUT` | 011 | destination (3), bit count (5) | shift 1-32 bits out of the OSR to the pins, pin directions, X, Y, nowhere, PC, ISR or EXEC |
| `PUSH`, `PULL` | 100 | push or pull, if-full or if-empty, block | ISR to the RX FIFO; TX FIFO to the OSR |
| `MOV` | 101 | destination (3), operation (2), source (3) | copy, inverted or bit-reversed |
| `IRQ` | 110 | clear, wait, index mode (2), index (3) | set or clear one of 8 flags shared by the lanes, then optionally wait until it is clear |
| `SET` | 111 | destination (3), data (5) | write 5 bits to the pins, pin directions, X or Y |

**Timing.**

- A lane acts on a tick of its own clock divider: every 1 to 65,536 clock cycles, an integer.
- An instruction that does not stall takes 1 + delay ticks. The delay is 0-31, fewer with side-set.
- Only these stall: `WAIT` until its condition holds, blocking `PUSH` and `PULL` on a full or empty
  FIFO, `OUT` and `IN` waiting for autopull or autopush, and `IRQ` with wait. The delay starts when
  the stall ends.
- Side-set happens on an instruction's first tick, stalled or not, and wins over `OUT`, `SET` and
  `MOV` writing the same pin.
- Every decision uses values from before the clock edge. Wrapping to the start of the program costs
  no tick.

**Lanes together.** Four lanes share the 32-word memory, the pins and the eight IRQ flags. When two
lanes write the same pin on the same edge, the higher-numbered lane wins. A lane sees another lane's
IRQ flag one tick after it is set. One register write starts several lanes on the same edge.

**Storage extensions.**

| | Reached through | Behavior |
|---|---|---|
| TS | `IN` and `MOV` source 100, reserved on RP2040 and RP2350 | clock edges since reset, 32 bits (107 s at 40 MHz) |
| `WAIT` timeout | `NSCTRL`, one bit per lane | each tick a `WAIT` stalls, X counts down; at 0 the `WAIT` gives up |
| Trigger | `TRIG_CTRL`, `TRIG_DELAY`, `TRIG_WIDTH` | DELAY + 2 cycles after the edge that sets IRQ flag FLAG, pin `uo_out[PIN]` pulses for WIDTH cycles; once per arming; 24-bit counts, up to 0.42 s |
| Match | `MATCH_CTRL` | at a rising (or falling) strobe edge, with a qualifier pin at its level and (pins 7:0 XOR PATTERN) AND MASK = 0, set IRQ flag FLAG |
| CRC-32C | `CRC_CTRL`, `CRC` | the CRC-32C (Castagnoli) of the low byte of each `IN PINS`, or each `OUT PINS`, of one lane |

**Where it differs from PIO** ([isa.md](isa.md) section 2): the clock divider is an integer; FIFOs
cannot be joined; forced instructions run only on a stopped lane; RESTART resets the whole lane;
every input passes a 2-flop synchronizer, with no bypass.

## 5. Programming model and toolchain

A host program does what the Pico SDK does, over SPI:

1. assemble a PIO program (our pioasm-compatible assembler, `sw/nandseq/asm.py`, or Raspberry Pi's
   pioasm);
2. write it into the instruction memory and write the lane's four configuration registers (the
   program's defaults merged with pin choices, as `pio_sm_config` does);
3. force a `JMP` to the entry point, enable the lane;
4. stream data through the lane's TX and RX FIFOs.

`sw/nandseq/host.py` builds the frames. The I2C test ports Raspberry Pi's `pio_i2c.c` driver to this
host interface line by line; the only differences are a 16-bit FIFO write sent as the halfword twice
(what an RP2040 halfword write puts on its bus) and error recovery through RESTART.

The toolchain is Python, in [sw/nandseq/](../sw/nandseq), with 203 unit tests:

- `asm.py`, a pioasm-compatible assembler, written from pioasm's grammar file. It writes a listing,
  a hex image for `$readmemh`, the SPI frames that load a program, or JSON. All 26 pico-examples
  `.pio` files in `test/corpus/` assemble.
- `iss.py`, the cycle-accurate model: every register, pin and FIFO entry of every lane on every cycle.
  The RTL is tested against it (section 7).
- `host.py`, the SPI frames for loading, configuring, starting and moving data.
- `onfi.py`, the ONFI NAND model (section 7) and the words that drive `onfi.pio`.
- [programs/](../programs): Raspberry Pi's programs, unchanged, and `onfi.pio`.

## 6. Protocols demonstrated

| Protocol | Program | Role | Test |
|---|---|---|---|
| UART TX, at 5 Mbaud, 2.5 Mbaud and 116,279 baud | Raspberry Pi `uart_tx.pio`, unchanged | host | `test_uart_tx_*`, `test_two_lanes_uart_and_spi_at_once` |
| UART RX with framing-error flag, at 2.5 Mbaud | Raspberry Pi `uart_rx.pio`, unchanged | target | `test_uart_rx` |
| SPI modes 0 and 1, SCK 2.5 MHz | Raspberry Pi `spi.pio`, unchanged | controller | `test_spi_*` |
| I2C at 96.2 and 312.5 kHz, clock stretching, NAK recovery | Raspberry Pi `i2c.pio`, unchanged | controller | `test_i2c_*` |
| UART and SPI at once, on two lanes | both of the above | | `test_two_lanes_uart_and_spi_at_once` |
| NAND flash, ONFI asynchronous (timing mode 0): READ ID, parameter page, PROGRAM with a power cut, ERASE, status polling, busy times, `WAIT` timeout | `programs/onfi.pio`, ours | controller | `test_onfi_*` |
| Power cut a set time after another controller's program confirm (10h) | none: the match unit fires the trigger | bus monitor | `test_onfi_passive_power_cut_on_another_controller` |

The I2C rates are what the integer clock divider gives at or below 100 and 400 kHz:
`i2c.pio` takes 32 lane ticks a bit, and 40 MHz / (32 × 13) = 96.2 kHz, 40 MHz / (32 × 4) = 312.5 kHz.
UART takes 8 ticks a bit, so divider 1 gives 5 Mbaud, and 115200 baud becomes 116,279 (0.94 % fast,
divider 43). SPI takes 4 ticks a bit: divider 1 would give a 10 MHz SCK, not tested. `onfi.pio` makes a
write cycle every 6 clock cycles (150 ns) and a read cycle every 7 (175 ns); timing mode 0 allows 100
ns. The host's SPI link is slower than any of these: at most 10 Mbit/s into the chip (SCK at clk/4)
and 5 Mbit/s out (clk/8), so a lane's FIFOs absorb bursts and the host sets the long-run pace.

![ONFI PROGRAM with a power cut](figures/onfi_program_power_cut.svg)

*Figure 1. `test_onfi_3_program_with_power_cut`, the first of its three cuts. Top: the whole PROGRAM.
WE# pulses come in fours, 150 ns apart: the lane writes each 32-bit FIFO word as four bytes at ONFI
timing as soon as the word arrives. This test's host SPI delivers a word every 9.6 µs within a frame,
and reads the FIFO level between frames (the 29.5 µs gaps), so the SPI link sets the pace.
Bottom: from the confirm cycle. The match unit sees 10h with CLE high at the rising edge of WE# on
the chip's own pins and sets the trigger's IRQ flag; the trigger, armed with DELAY 40, raises PCUT
(`uo_out[6]`) (DELAY + 5) clock cycles after that edge, the latency the test checks at three delays.
The NAND model goes busy 110 ns after 10h and loses power at the cut; the test then reads back the
torn page, here with 501 of its 512 bits still 1.*

![Two lanes at once](figures/two_lanes_uart_spi.svg)

*Figure 2. `test_two_lanes_uart_and_spi_at_once`. Lane 0 runs Raspberry Pi's `uart_tx` and lane 1 its
`spi_cpha0`, from the same 32-word memory, started by one register write (the host frame that ends
just before 0 µs). Lane 0 sends the four bytes it has, waits, and goes on when the host pushes four
more (the second host frame) while both lanes run. The rows UART, MOSI byte and MISO byte are decoded
from the pins.*

Both figures are drawn from the tests' waveforms by [flow/figures.py](../flow/figures.py).

## 7. Verification

Five layers, each catching what the others cannot:

| Layer | What it checks | Result |
|---|---|---|
| Model rule tests (`sw/tests/`) | every rule in the ISA against hand-computed outcomes, the datasheet's demo frames against the frame builder, and the NAND model against each ONFI timing violation alone | 203 tests |
| Differential test (`test/lane/`) | random programs, configurations, pins and host traffic on all four lanes, and random settings of the storage extensions; RTL and model compared on every register, pin and FIFO entry and every extension's state, every cycle; the prefetch invariant checked every cycle | 200 seeds × 1,500 cycles, 0 differences (CI also runs 2,000 new seeds every night) |
| Mutation test (`test/mutation/`) | the checker itself: 25 known bugs put into the model one at a time | 25/25 caught |
| Formal proofs (`formal/`) | six properties proven by k-induction for every input sequence: the prefetch is invisible, the early tick is the tick, FIFOs never overflow and data loss is never silent, the pins stay quiet until the host sets the chip up, no write unless the host selects the chip, one power cut per arming | 4/4 proofs and their cover tasks |
| Whole-chip tests (`test/`) | through the pins only, as the demo board will: UART TX and RX, SPI modes 0 and 1, I2C at 96.2 and 312.5 kHz with clock stretching, two lanes running UART and SPI at once, lane synchronization, and eight ONFI NAND flash tests against a NAND model that checks the timing on every edge | 23/23 on the RTL and 23/23 on the routed gate-level netlist |

**The NAND model** ([sw/nandseq/onfi.py](../sw/nandseq/onfi.py)) is ONFI 2.2's timing mode 0 (tADL
from ONFI 4.0), seen from the device's side. On every edge of the chip's pins it checks 22 minimum
times: tCS, tCH, tCLS, tCLH, tALS, tALH, tDS, tDH, tWP, tWH, tWC, tWW, tADL, tWHR, tRP, tREH, tRC,
tCLR, tAR, tRR, tIR and tRHW. It also checks the protocol: CLE and ALE never high together, WE# never
rising while RE# is low, no latch with DQ undriven, never both sides driving DQ, no command while busy
or before the first RESET. It drives DQ and R/B# with the device's own delays (tREA, tRHZ, tWB), so a
read sampled too early gets garbage. A unit test breaks each timing on its own, for example a setup
time 1 ns short, and expects exactly that violation. In the model, a power cut leaves a torn page:
each bit that should go from 1 to 0 has done so with a probability equal to the elapsed fraction of
tPROG.

An example of the layers working together: the first port of Raspberry Pi's I2C driver read back
bytes shifted by one bit. The expected wrong bytes could be computed by hand from PIO's rules (the
ISR's shift count saturates at 32 while autopush is off), and the chip returned exactly those. The
port, not the chip, was wrong: it had missed the `mov isr, null` that Raspberry Pi's current driver
sends after START for exactly this reason.

A second example, which no RTL test could have found: in the first four-lane GDS run, the gate-level
test read X from a register where the RTL read the FIFO levels. The test's waveform holds every net
of the netlist, and in it one flop, bit 1 of lane 3's TX FIFO level, was X from power-up to the end.
The reset was synchronous, and synthesis had merged it into the flop's D logic as
D = ~((a & A2) | ~(a | e)), where a depends on the flop's own output. During reset A2 = 1 and e = 0,
so D is 0 whatever the flop holds: the silicon would have reset. A simulator, though, gets X for D
while a is X. Whether a synchronous reset survives simulation depends on how synthesis shapes the
logic, so the reset became asynchronous, released on a clock edge by two flops (D10). Each flop now
resets through its own reset pin, and [flow/gl_xcheck.py](../flow/gl_xcheck.py), the script that
traced the X, checks that no flop resets any other way and that no net is X after reset.

## 8. Results

| | v1 (one lane) | v1.1 (four lanes) | v1.2 (storage extensions) |
|---|---|---|---|
| Clock | 60 MHz | 40 MHz | 40 MHz |
| Standard cells, flip-flops | 17,865, 1,346 | 43,789, 3,029 | 45,072, 3,294 |
| Utilization of 8×4 tiles | 19.8% | 48.8% | 51.9% |
| Setup slack at the slow corner (1.08 V, 125 °C) | −4.90 ns | +1.41 ns | +1.19 ns |
| Setup slack at the typical and fast corners | +3.05 ns (typical) | +9.79 ns (typical), +14.63 ns (fast) | +9.54 ns (typical), +14.50 ns (fast) |
| Hold slack, worst of three corners | | +0.15 ns (fast) | +0.11 ns (fast) |
| Gate-level test | | 15/15 | 23/23 |
| GDS run | [48963830017](https://github.com/Jhongwe1/nandseq-p/actions/runs/48963830017) | [49143411588](https://github.com/Jhongwe1/nandseq-p/actions/runs/49143411588) | [49624013140](https://github.com/Jhongwe1/nandseq-p/actions/runs/49624013140) |

Why v1 failed timing, and what fixed it. v1 had +8.3 ns of setup slack at the slow corner before
routing and −4.9 ns after. The flow's settings were not the main cause. IHP's sg13cmos5l PDK leaves
LibreLane's per-layer wire RC empty, so the estimates made during placement and routing take wire
capacitance from the tech LEF: about half of what OpenRCX, the extractor signoff uses, finds. The
repair steps worked on wires that were too light. A least-squares fit of each routed net's extracted
capacitance against its length on each layer ([flow/rc_fit.py](../flow/rc_fit.py), 44,609 nets) put
the factor at 2.05, the same for short and long nets; resistance matched the LEF within 1.4 %.
IHP-Open-PDK issue 1282 reports the same gap. With the fitted values the repair saw the real
problem: four lanes at 60 MHz went from −8.10 to −1.66 ns.

Two more measurements finished the job. IHP's cells allow 2.5 ns of slew, and the repair before
routing, still seeing short wires, left minimum-size gates on long ones: after routing, one
`a221oi_1` had 4.9 ns of slew and 4 ns of delay. A 1 ns slew limit fixed that. What remained at 60
and 50 MHz sat on paths from the host bus registers: the register-read multiplexer, and forced
instructions through execution into the prefetch and the pins. That is logic depth, not wires, so
the clock became 40 MHz, which the demo board makes by dividing its 120 MHz by 3; section 10 says
what would bring 50 MHz back. Inside each lane, the prefetched instruction register and the early
divider tick (section 3) had already taken the instruction memory's read multiplexer and a 16-bit
compare off the lanes' own critical paths.

What v1.2 cost. It has 1,283 more cells than v1.1, 265 of them flip-flops. The first v1.2 layout met
the slow corner by only +0.39 ns, all of it on one path: a forced instruction went from the host
bus's data register through about 37 gates to a pin register, and that register also carried hold
delay that the flow adds for its short paths. A forced instruction now runs one edge after its
write, from a register in each lane (D16); the host cannot see the difference, since an SPI frame
takes far longer than one edge. Then the layout needed room. At Tiny Tapeout's default placement
density of 60 %, detailed routing failed (a route guide did not reach its pin); at 58 % it routed
but missed the slow corner by 0.049 ns; 62 % routes and meets it by +1.19 ns.

**Where the area goes.** These are synthesis estimates from [flow/area.py](../flow/area.py): Yosys's
generic mapping onto IHP's typical-corner library, not the routed design, so use them to compare
parts.

| Part | Area (µm² of cells) | Share |
|---|---|---|
| The whole chip, flattened | 469,009 | |
| Each lane, measured as the chip with 1 to 4 lanes | +99,020 to +100,143 | about 21 % each, 85 % for four |
| Everything shared: instruction memory, host port, registers, IRQ flags, pins, storage units | about 71,000 | about 15 % |

Inside a lane, the parts synthesized one at a time (their sum is 19 % more than the lane synthesized
whole, so only the shares matter): shifters for `IN`, `OUT` and the pin mapping 27 %, 16- and 32-bit
multiplexers 21 %, the two 4 × 32-bit FIFOs 18 %, adders and comparators 8 %, flip-flops and the rest
26 %. A lane is big because a PIO instruction can move 1 to 32 bits in either direction onto any
pins. The things one might expect to dominate are small: a lane's port into the instruction memory
(a 32-to-1 multiplexer of 16-bit words) is 6,951 µm², about 7 % of a lane, and a 32-bit counter
like TS is 2,478 µm², 0.5 % of the chip. After routing, the storage extensions added 2.9 % to the
cell count (the 1,283 cells above).

## 9. Use of AI

Claude Code wrote most of the RTL, model, tests and documents; the author chose the goals, reviewed
the work and owns the result. [ai-usage.md](ai-usage.md) is the dated log, written as the work
happened, with how each step was checked.

## 10. Limitations and next steps

- No fractional clock divider yet (D4): PIO programs that rely on a fractional divider run at the
  nearest integer rate (see the I2C and UART rates in section 6).
- No FIFO joining, and no RP2350 `MOV RXFIFO[]`.
- No data scrambler: an LFSR scrambler was considered for the CRC engine and left out until the
  layout shows room (D15).
- Forced instructions run only on a stopped lane (D5); PIO also allows them on a running state machine.
- RESTART resets more state than PIO's does (D5).
- Every input passes a 2-flop synchronizer. Raspberry Pi's SPI example bypasses it for MISO; here
  the two cycles of latency limit how fast a lane can read.
- The 32-word instruction memory is shared: `onfi.pio` takes 29 words, leaving 3 for the other lanes
  while it is loaded.
- The clock is 40 MHz. In v1.1 at 50 MHz, paths from the host bus registers missed the slow corner
  by 1.3 ns: the register-read multiplexer, and forced instructions into the prefetch and the pins.
  v1.2 runs a forced instruction one edge after its write (D16); reading registers one cycle later
  would remove the other path. v1.2 has not been run at 50 MHz.
- The setup margin at the slow corner is +1.19 ns, 5 % of the 25 ns period, and the extraction
  rules are SG13G2's, not yet made for CMOS5L (IHP-Open-PDK issues 1151 and 1237). The typical
  corner has +9.54 ns.
- After routing, 4 pins at the slow corner are above the library's 2.5 ns slew limit (the worst
  3.32 ns); none at the typical and fast corners.
- Timing numbers are from the IHP CMOS5L libraries; no silicon exists yet.

**Low-speed USB and 10 Mbit Ethernet**, the competition's stretch goals, are not demonstrated. The
obstacle is the SPI link to the host, and the numbers show by how much:

- A USB function must start its answer within 6.5 bit times (USB 1.1 and 2.0, section 7.1.18):
  4.3 µs at low speed. One 4-byte TX entry through the SPI port takes 4.8 µs at its 10 MHz limit,
  so an answer must be in a lane before the packet that asks for it ends. A device can live with
  that by answering NAK until the host has the real answer ready, but receiving, decoding and
  answering then has to fit in the lanes' 32 shared instructions. Not tried.
- 10BASE-T receives at 10 Mbit/s. A lane holds 160 bits (four 32-bit RX entries and the ISR) and the
  host reads at most 5 Mbit/s, so a lane fills in 32 µs, before even a minimum frame (72 bytes with
  the preamble, 57.6 µs) ends. Sending a short frame fits the host's 10 Mbit/s on paper; it is not
  written or tested.

**Bring-up plan (draft).** When the chip arrives, on the Tiny Tapeout demo board:

1. Identity: select the design, clock it at 40 MHz (`config.ini`, [info.md](info.md)), reset, and
   read register 0x80, which must be `0x4E530102`; then every register's reset value, as
   `test_registers_after_reset` does in simulation.
2. Pins: the four-lane toggle program of `test_four_lanes_start_together`, every output pin from
   every lane, checked by the RP2350.
3. The differential test on silicon: the CI's random programs on the chip and on `iss.py`, with the
   RP2350's own PIO sampling the chip's pins (pico-examples has a PIO logic analyser), compared pin by
   pin.
4. Protocols against real parts: UART to a USB-UART adapter, an I2C EEPROM, a SPI flash.
5. NAND: a small board with a 3.3 V SLC NAND and a load switch on PCUT. Measure tR, tPROG and tBERS
   with TS against the datasheet, then sweep the cut delay and count torn bits: the measured
   counterpart of Figure 1.
