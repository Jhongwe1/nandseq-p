# BUF: a page of memory on the chip

*The first unit of v2 on one page: what it does, why it is there, and how it is checked. The exact rules
are in [isa.md](isa.md), section 14.*

## What it does

BUF is a memory of 1,024 words of 32 bits. The host writes words into it over SPI and reads them back.
Its job is to hold a whole experiment, script and data, so that the other units of the data plane can run it
without the host: SCRIPT reads its commands here, and FEED and DRAIN move words between BUF and a lane.

## Why

In v1.2 every byte goes through the SPI port and a FIFO of four words. The port is the slow part:

| One page of 2,112 bytes | Time |
|---|---|
| host to chip, SPI at 10 MHz (the most at a 40 MHz clock) | 1.69 ms |
| chip to NAND, ONFI timing mode 0 | 0.21 ms |
| chip to host, SPI at 5 MHz (the most for reading) | 3.39 ms |

So a lane that sends a page mostly waits for the host, and for how long depends on the host. When the page
is on the chip before the transfer starts, the bus can run at its own speed.

## How it works

Reading one word takes three clock cycles inside the chip:

```
 clock edge        0                  1                    2                 3
              the SPI port ──► flip-flops hold ──► the SRAM reads ──► a flip-flop holds ──► MISO
              asks for a word   the address         the word           the word
```

- **Flip-flops on both sides.** The SRAM needs 7.1 to 7.6 ns of the 25 ns cycle to put a word on its output
  (IHP's timing library, slow corner). Nobody has measured this SRAM in silicon yet, so its delay is never added to that of other logic: its
  inputs come straight from flip-flops, and its output goes straight into one.
- **One dummy byte.** At top speed the first bit of the answer would be due four cycles after the last bit
  of the address. Three of them are gone before the word is there, and the host may have to wait up to 12 more
  for the units to finish with the SRAM. So the host sends one byte that means nothing, and the chip
  gets 64 more cycles. Every later word is read while the one before it is on its way out.
- **A word is written whole or not at all.** The port collects 32 bits, then writes once. If the host stops
  in the middle of a word, the old word stays.
- **Reset does not clear it.** The SRAM has no reset. A host writes a word before it reads it.

## If the SRAM turns out not to work

The chip is still a complete v1.2. The programs stay in flip-flops, no lane needs BUF, and a host that
never uses the data plane gets v1.2 on every clock cycle, but for the number in the register `ID`, which says
2.0. That last sentence is proven, not tested.

## What it costs

| | |
|---|---|
| the SRAM | 416.64 × 336.46 µm, 11.4 % of the 8×4 tiles |
| the logic to reach it | about 7,100 µm², 1.5 % on top of the cells of four lanes (Yosys, before layout), most of it 134 flip-flops. The other units come on top |
| the lanes | nothing: they do on every cycle what v1.2's do (`formal/lane_v12.py`) |

## How it is checked

| Question | Check |
|---|---|
| Does it follow the rules? | random SPI frames, cut off at random bits, with SCK at any phase of the clock: the chip's answer and the SRAM's content equal a small Python model of the rules |
| Is there a test for every rule? | yes, through the chip's pins, on the RTL and on a gate-level netlist; a script compares the list of rules with the list of tests |
| Would the tests notice a bug? | 22 bugs put into the RTL one at a time: all 22 are caught, and every test catches at least two |
| Does it disturb v1.2? | two proofs, for every possible input: a chip built without BUF *is* v1.2, but for the number in `ID`; and in a chip with BUF, a host that does not use it cannot tell |

**What this does not show.** The SRAM in these tests is IHP's simulation model. Whether the real one keeps
its data and meets its timing, only silicon can say.
