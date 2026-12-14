# NANDseq-P: a PIO-compatible protocol sequencer, verified cycle by cycle

*Write-up for the Jane Street protocol-emulator ASIC competition. Draft: sections marked (to do) are
filled as the work lands; every number here comes from a test or a flow run named next to it.*

## 1. Overview

NANDseq-P is a small chip that speaks protocols it was not designed for. Four lanes, each a tiny
deterministic core, run programs that a host loads over SPI. The lanes use the instruction set of
Raspberry Pi's PIO (the programmable I/O block of the RP2040 and RP2350), so the thousands of PIO
programs people have already written are its software library from day one: UART, SPI and I2C in the
tests below are Raspberry Pi's own programs, unchanged.

Three choices shape the design:

1. **Compatibility as a measure of flexibility.** A program written by someone else, for another chip,
   for a protocol this design never considered, either runs or it does not. PIO compatibility turns
   "flexible" from a claim into a test.
2. **Determinism.** Every instruction takes an exact number of cycles, and a Python model predicts
   every pin, register and FIFO entry on every cycle. The RTL is checked against that model cycle by
   cycle, and the model is checked against Raspberry Pi's documentation and programs.
3. **Storage features in PIO's spare encodings** (v1.2, to do): timeouts, timestamps, CRC and
   cross-lane triggers for driving NAND flash (ONFI) and for power-loss experiments, in encodings that
   both RP2040 and RP2350 leave reserved, so no PIO program can hit one by accident.

## 2. Architecture

```
              SPI (host: the demo board's RP2350)
                │
        ┌───────▼────────┐   register writes, one per cycle (PIO's register map)
        │  host SPI port ├──────────────────────────────┐
        └────────────────┘                              │
        ┌───────────────────────────────────────────────▼──────────────┐
        │ shared: 32-word instruction memory · 8 IRQ flags · pins       │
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

Two registers in each lane exist only for timing and change nothing a program can observe: a
prefetched instruction (the memory word at the next PC, fetched one edge early) and an early divider
tick. Section 5 shows why they were needed, and section 4 how they are proven invisible.

Full contract: [isa.md](isa.md). Pins and host protocol: [info.md](info.md).

## 3. Programming model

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

## 4. Verification

Five layers, each catching what the others cannot:

| Layer | What it checks | Result |
|---|---|---|
| Model rule tests (`sw/tests/`) | every rule in the ISA against hand-computed outcomes, and the datasheet's demo frames against the frame builder | 130 tests |
| Differential test (`test/lane/`) | random programs, configurations, pins and host traffic on all four lanes; RTL and model compared on every register, pin and FIFO entry, every cycle; the prefetch invariant checked every cycle | 200 seeds × 1,500 cycles, 0 differences (CI also runs 2,000 new seeds every night) |
| Mutation test (`test/mutation/`) | the checker itself: 15 known bugs put into the model one at a time | 15/15 caught |
| Formal proofs (`formal/`) | five properties proven by k-induction for every input sequence: the prefetch is invisible, the early tick is the tick, FIFOs never overflow and data loss is never silent, the pins stay quiet until the host sets the chip up, no write unless the host selects the chip | 4/4 proofs and their cover tasks |
| Whole-chip tests (`test/`) | through the pins only, as the demo board will: UART TX and RX, SPI modes 0 and 1, I2C at 100 and 400 kHz with clock stretching, two lanes running UART and SPI at once, lane synchronization | 15/15 on the RTL and 15/15 on the routed gate-level netlist |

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

## 5. Results

| | v1 (one lane) | v1.1 (four lanes) |
|---|---|---|
| Clock | 60 MHz | 40 MHz |
| Standard cells, flip-flops | 17,865, 1,346 | 43,789, 3,029 |
| Utilization of 8×4 tiles | 19.8% | 48.8% |
| Setup slack at the slow corner (1.08 V, 125 °C) | −4.90 ns | +1.41 ns |
| Setup slack at the typical and fast corners | +3.05 ns (typical) | +9.79 ns (typical), +14.63 ns (fast) |
| Hold slack, worst of three corners | | +0.15 ns (fast) |
| Gate-level test | | 15/15 |
| GDS run | [48963830017](https://github.com/Jhongwe1/nandseq-p/actions/runs/48963830017) | [49143411588](https://github.com/Jhongwe1/nandseq-p/actions/runs/49143411588) |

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
the clock became 40 MHz, which the demo board makes by dividing its 120 MHz by 3; section 8 lists
the two RTL changes that would bring 50 MHz back. Inside each lane, the prefetched instruction
register and the early divider tick (section 2) had already taken the instruction memory's read
multiplexer and a 16-bit compare off the lanes' own critical paths.

## 6. Protocols demonstrated (to do: grows each week)

| Protocol | Program | Role | Test |
|---|---|---|---|
| UART TX, 115200 baud | Raspberry Pi `uart_tx.pio`, unchanged | host | `test_uart_tx_*` |
| UART RX with framing-error flag | Raspberry Pi `uart_rx.pio`, unchanged | target | `test_uart_rx` |
| SPI modes 0 and 1 | Raspberry Pi `spi.pio`, unchanged | controller | `test_spi_*` |
| I2C, 100 and 400 kHz, clock stretching, NAK recovery | Raspberry Pi `i2c.pio`, unchanged | controller | `test_i2c_*` |
| UART and SPI at once, on two lanes | both of the above | | `test_two_lanes_uart_and_spi_at_once` |
| NAND flash (ONFI asynchronous) | (to do, v1.2) | controller | |

## 7. Use of AI

Claude Code wrote most of the RTL, model, tests and documents; the author chose the goals, reviewed
the work and owns the result. [ai-usage.md](ai-usage.md) is the dated log, written as the work
happened, with how each step was checked.

## 8. Limitations

- No fractional clock divider yet (D4): PIO programs that rely on a fractional divider run at the
  nearest integer rate.
- No FIFO joining, and no RP2350 `MOV RXFIFO[]`.
- Forced instructions run only on a stopped lane (D5); PIO also allows them on a running state machine.
- RESTART resets more state than PIO's does (D5).
- The clock is 40 MHz. At 50 MHz, paths from the host bus registers miss the slow corner by 1.3 ns:
  the register-read multiplexer, and forced instructions into the prefetch and the pins. Reading
  registers one cycle later, and running forced instructions one cycle later, would remove them;
  the second changes the ISA's timing rules.
- The setup margin at the slow corner is +1.41 ns, 6 % of the 25 ns period, and the extraction
  rules are SG13G2's, not yet made for CMOS5L (IHP-Open-PDK issues 1151 and 1237). The typical
  corner has +9.79 ns.
- After routing, 19 pins at the slow corner are above the library's 2.5 ns slew limit (the worst
  3.43 ns); none at the typical and fast corners.
- Timing numbers are from the IHP CMOS5L libraries; no silicon exists yet.
