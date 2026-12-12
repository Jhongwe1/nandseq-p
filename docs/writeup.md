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
| Model rule tests (`sw/tests/`) | every rule in the ISA against hand-computed outcomes | 129 tests |
| Differential test (`test/lane/`) | random programs, configurations, pins and host traffic on all four lanes; RTL and model compared on every register, pin and FIFO entry, every cycle; the prefetch invariant checked every cycle | 200 seeds × 1,500 cycles, 0 differences (CI also runs 2,000 new seeds every night) |
| Mutation test (`test/mutation/`) | the checker itself: 15 known bugs put into the model one at a time | 15/15 caught |
| Formal proofs (`formal/`) | five properties proven by k-induction for every input sequence: the prefetch is invisible, the early tick is the tick, FIFOs never overflow and data loss is never silent, the pins stay quiet until the host sets the chip up, no write unless the host selects the chip | 4/4 proofs and their cover tasks |
| Whole-chip tests (`test/`) | through the pins only, as the demo board will: UART TX and RX, SPI modes 0 and 1, I2C at 100 and 400 kHz with clock stretching, two lanes running UART and SPI at once, lane synchronization | 15/15 on the RTL; gate level (to do) |

An example of the layers working together: the first port of Raspberry Pi's I2C driver read back
bytes shifted by one bit. The expected wrong bytes could be computed by hand from PIO's rules (the
ISR's shift count saturates at 32 while autopush is off), and the chip returned exactly those. The
port, not the chip, was wrong: it had missed the `mov isr, null` that Raspberry Pi's current driver
sends after START for exactly this reason.

## 5. Results (to do: final numbers)

| | v1 (one lane) | v1.1 (four lanes) |
|---|---|---|
| Standard cells, flip-flops | 17,865, 1,346 | (to do) |
| Utilization of 8×4 tiles | 19.8% | (to do) |
| Setup slack at the slow corner (1.08 V, 125 °C), 60 MHz | −4.90 ns | (to do) |

Why v1 failed timing, and what fixed it (to do: final numbers). The Tiny Tapeout flow repaired setup
timing only against wire-length estimates made before routing, and never buffered long wires. Before
routing, v1 had +8.3 ns of slack at the slow corner; after routing, −4.9 ns. The fix has two halves:
the design (the prefetch and early tick above take the instruction memory's read multiplexer and a
16-bit compare off the critical path) and the flow (repair after global routing, timing-driven
placement, long-wire buffering, margins).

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
- Timing numbers are from the slow corner of the IHP CMOS5L libraries; no silicon exists yet.
