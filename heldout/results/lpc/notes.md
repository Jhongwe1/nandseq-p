# LPC: PASS at attempt 4 of 10

**The protocol.** LPC (Low Pin Count) is the bus between a PC's chipset and the slow devices on its mainboard, such as
the BIOS flash. LCLK is the clock. LAD[3:0] carry everything, four bits per clock. LFRAME# goes low to announce a new
cycle. LRESET#, the reset, stays high here. Our chip plays the chipset, the test bench plays the device. "Host" below is
the computer that controls our chip.

**The message** is one bus cycle, in which the chip reads one byte from an address:

| Field | START | type, direction | address | turnaround | SYNC | data | turnaround |
|---|---|---|---|---|---|---|---|
| LCLK periods | 1 | 1 | 4 (I/O) or 8 (memory) | 2 | 1 | 2 | 2 |
| Who drives LAD | chip | chip | chip | chip, then nobody | device | device | device, then nobody |

SYNC is the device's answer: ready (0000) or error (1010). sigrok read all 32 cycles as sent, without a warning, and
again with the judge's other data. DMA, bus master and firmware cycles are other messages, for which the decoder has no
output.

**What the host sent** for each message: type and direction (4 bits) and the address (16 or 32 bits), then zeros up to
one or two 32-bit words. It computed nothing. LCLK, START, LFRAME#, turnaround and gaps come from the program. After each
cycle the host fetched one word with the data and SYNC.

**On the chip:** two of the four lanes (small processors that move pins), 31 of the 32 instructions (2 for LCLK, 29 for
the cycles), clock 40 MHz. That makes LCLK 10 MHz; on a mainboard it is 33 MHz.

## What the PASS does not show

- **Writes and wait states.** The decoder expects a write's fields in the order of a read, and exactly one clock of SYNC.
  So the test drops these values from the payload, although the specification allows them. The program can do them: after
  the recording it runs 32 more cycles, of all four kinds, which only the bench's device checks.
- **A real device.** The decoder wants LFRAME# high again at the clock edge where a device must still find it low. So the
  program raises it exactly at that edge, which leaves a real device no margin (hold time). For one, move `side 1` in
  `lpc.pio` from `nop` to the next line. A simulated device that checks the margin accepts that, but sigrok would be one
  clock late.

## What went wrong

- **Attempts 1 and 2** changed LFRAME# and LAD together, as the specification draws it. Then the decoder is one clock
  late and takes the first address digit for the type. It crashed, apparently on digits that are no valid type.
- **Attempt 3** was a probe that could not pass: five ways to begin a cycle, with digits that do not crash the decoder.
  It showed the limits above, and that the decoder counts one clock too many if a wire changes while LCLK is high. So
  LCLK is now high for only one of its four clock cycles.

The documents should have said:

- `judge.py`: if the decoder crashes, you see 300 characters of the error, and nothing of what it had read.
- `README.md`: sigrok's test only shows that the decoder reads what is in that test. For `lpc`, that is memory reads.
- `harness.py`: the host needs about 800 clock cycles to fetch a word, and a lane whose RX FIFO is full waits without an
  error. My first listening test failed on that.

## Opened outside this repository

[Intel's LPC Interface Specification 1.1](https://www.intel.com/content/dam/www/program/design/us/en/documents/low-pin-count-interface-specification.pdf)
(all 54 pages), the result lists of two web searches for it, `sigrok-cli --version` and `--show -P lpc`, and the
session's `env.sh`. No decoder source, sigrok test or PIO program for LPC. But the crash messages quote one line of the
decoder, and I remember roughly from my training how it is built. I relied on the probe, not on that.

## Listening (not counted)

`listen.pio` (one lane, 32 instructions) hears the recording at half speed and hands the host the same 32 messages. With
one bit inverted, it hears another address. It also hears writes and wait states, on wires that `test_listen.py` makes.
