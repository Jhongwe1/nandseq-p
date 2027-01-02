# TLC5620: PASS on attempt 1 of 10

The TLC5620 is a Texas Instruments chip with four digital-to-analog converters (DACs), A to D. A controller sets
one output voltage at a time by sending it an 11-bit word. Here NANDseq-P is the controller. It sent 64 words,
and sigrok's decoder read back exactly those, with the drawn data and again with the judge's other data. The host
sent only the fields of the message, so this is a plain pass, not a "pass with host coding".

## The message

One word and the two pulses that end it, as in Figure 2 of the
[datasheet](https://www.ti.com/lit/ds/symlink/tlc5620.pdf). This is the first one in the recording; each
character is 625 ns, and `#` is high:

```
bits    0 1 0 1 1 0 0 0 1 1 0        A1 A0 = 01: DAC B.  RNG = 0: range x1.  D7-D0 = 11000110: value 198
CLK   __#_#_#_#_#_#_#_#_#_#_#_____   the DAC takes one bit each time CLK falls
DATA  ____##__####______####______
LOAD  ########################_###   falls: DAC B stores the word
LDAC  ##########################_#   falls: DAC B's output changes to it
```

The output is value / 256 of a reference voltage, and twice that if RNG is 1. The datasheet allows every value of
the three fields, so a message takes 3 bytes of the payload and carries 11 random bits: 704 in all.

## Who did what

| | |
|---|---|
| Host, for each message | one 32-bit FIFO entry: the 11 bits on top, then 21 zeros that never leave the chip (host.json counts whole entries: 64 x 32 = 2048 bits) |
| Host computed | nothing; it put the three fields side by side. The protocol has no checksum |
| Chip | the rest: the clock, the bits one by one, both pulses, and the wires at rest between words |
| Program | 1 lane (one of the chip's four small processors), 6 of the 32 instructions |
| Clock | 40 MHz. The lane takes one step in 25 cycles, half a period of CLK: CLK runs at 800 kHz, and a word takes 26 steps, 16.25 µs |
| Pins | CLK `uo_out[0]`, LOAD `uo_out[1]`, LDAC `uo_out[2]`, DATA `uo_out[3]` |

**Timing.** sigrok does not check it, so the test does: it plays the DAC as a listener, written from the datasheet.
CLK has a period of 1250 ns, and the least allowed is 1000. Every other time is 625 ns or more, where the
datasheet asks for 250 (both pulses), 50 or 0. Ten versions that I broke on purpose all failed this test.

**Not shown.** A real DAC runs on 5 V and wants 4 V as a high level; our pins give 3.3 V, so it needs a level
shifter. It can also store several words and show them together with one pulse on LDAC. This program pulses LDAC
after every word; the other way needs another program.

**The other direction** (not counted). `listen.pio`, 1 lane and 8 instructions, hears the recording at full speed
and hands the host the same 64 words. With one bit of the recording inverted, it hears that bit inverted and the
rest right. Like the DAC, it takes a bit when CLK falls and ends the word when LOAD falls.

## What I opened outside this repository

- A web search on ti.com only: "TLC5620C TLC5620I quadruple 8-bit digital-to-analog converters datasheet SLAS081".
- https://www.ti.com/lit/ds/symlink/tlc5620.pdf and https://www.ti.com/lit/gpn/TLC5620: the same file, datasheet
  SLAS081E. I read all of it; the protocol is on pages 2 to 4 and its times are on page 6.
- The output of `sigrok-cli --show -P tlc5620` and `sigrok-cli --version`.

I met no decoder source, no sigrok test, no other session's folder and no PIO program for this protocol.

## What went wrong, and what the documents should have said

No attempt and no simulation of the finished programs failed. Worth knowing:

- **`isa.execctrl()` sets WRAP_TOP to 31 by default, and `load_frames` ORs that onto the program's own.** So
  `execctrl=isa.execctrl(jmp_pin=...)`, as the `listen` example and `test_uart_rx` write it, moves the end of the
  program's loop. `uart_rx` survives, because unused instruction memory is `jmp 0` and its loop starts at 0. A loop
  that starts elsewhere breaks without an error: with that line, `listen.pio` hears wrong words (I tried). It needs
  `wrap_top=0`, as the I2C test has it. The docstring of `load_frames` should say so.
- docs/isa.md should say that the assembler knows `.in`, `.out` and `.set`, and that `load_frames` takes the shift
  settings from them, but the pin counts only if no `pinctrl` is passed. I found that in asm.py and host.py.
- formats.txt gives one example for each form, but counts digits and the letters A to F as equal: `DACA` stands for
  DACB to DACD too, and `x1` for `x2`. Only formats.py says so. I guessed the other texts, rightly.
- The web-page reader got no text out of the datasheet's PDF. I read its pages as images.
