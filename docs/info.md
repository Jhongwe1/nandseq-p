<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

NANDseq-P is a programmable protocol sequencer. Its four lanes are small deterministic cores that run
the RP2040 PIO instruction set (plus three RP2350 additions), so programs written for Raspberry Pi's
PIO run unchanged. Like one RP2040 PIO block, the lanes share a 32-word instruction memory, the pins
and eight IRQ flags; each lane has its own clock divider and 4-entry TX and RX FIFOs of 32 bits.
Every instruction takes an exact number of cycles, so protocol timing comes from the program, and a
Python model predicts every pin on every cycle. The full contract is [docs/isa.md](isa.md).

For storage devices, NANDseq-P adds what PIO lacks: a 32-bit timestamp a lane can read
(`in ts`), a timeout for `WAIT`, a power-cut trigger that drives a pin an exact number of cycles after
an IRQ flag, a match unit that sets a flag when a strobe edge carries a given byte (on the chip's own
bus or another controller's), and a CRC-32C engine on one lane's pin data. `programs/onfi.pio` drives
an ONFI NAND flash in timing mode 0 with them: it measures busy times to the cycle and cuts the
NAND's power a set time after a program command.

A power-cut experiment is a loop: write a page of a flash, cut its power on a chosen clock cycle, power
up, read the page back, count the wrong bits, move the cut, again. The chip runs that loop by itself, from
an image that the host writes into BUF, a memory of 1024 words of 32 bits on the chip. An image is a script
of simple commands (write these registers, wait for that flag, count down and jump) and its data. After GO
nothing the host sends, except STOP, moves the experiment by a clock cycle, and at the end the results are
in BUF.

A host (the demo board's microcontroller) loads programs, images and data over SPI. The register map is
PIO's (offsets divided by 4), so values the Pico SDK computes are written unchanged. The chip loses all
state when it is deselected, so the host reloads after every selection; until it has set the chip up,
no bidirectional pin is driven.

### Pins seen by the lanes

| Lane pin | Chip pin | Direction |
|---|---|---|
| 0-7 | `uio[0]`..`uio[7]` | set by the programs (inputs after reset); open drain with `PAD_OEINV` |
| 8-14 | `uo_out[0]`..`uo_out[6]` | output; the trigger can drive one of them (the power-cut pin) |
| 16-23 | `ui_in[0]`..`ui_in[7]` | input (16-18 are also the host SPI pins) |

Inputs pass through a 2-flop synchronizer (2 clock cycles of latency). When two lanes write the same
pin on the same cycle, the higher-numbered lane wins.

### Host SPI protocol

SPI mode 0, MSB first. SCK at most clk/4 for writes and clk/8 for reads. A frame starts when CS_N falls;
its first byte is a command:

| Command | Bytes that follow | MISO |
|---|---|---|
| `0x01` WRITE_IMEM | address, then (high, low) pairs; the address auto-increments | status |
| `0x02` TXF_PUSH8 | lane, then data bytes; each is one TX entry, copied to all four byte lanes | status |
| `0x03` WRITE_REG | register index, then 4 bytes (MSB first) per register; the index auto-increments | status |
| `0x04` READ_STATUS | any | status |
| `0x05` TXF_PUSH32 | lane, then 4 bytes (MSB first) per TX entry | status |
| `0x06` RXF_POP32 | lane, then 4 dummy bytes per word | RX words, MSB first; a word leaves the FIFO after its 4th byte |
| `0x07` READ_REG | register index, then 4 dummy bytes per register | register values, MSB first (reading RXFn pops it) |
| `0x08` FORCE | lane, instruction high, low | status; runs the instruction on the stopped lane |
| `0x09` BUF_WRITE | word address high, low, then 4 bytes (MSB first) per word of BUF; the address auto-increments | status |
| `0x0A` BUF_READ | word address high, low, one dummy byte, then 4 dummy bytes per word | status up to the dummy byte, then words of BUF, MSB first |

Status byte: bits 7:4 RX not empty for lanes 3-0, bits 3:0 TX full for lanes 3-0. On a chip with fewer than
four lanes the missing ones read TX full; DBG_CFGINFO (17) bits 11:8 say how many there are.

BUF holds nothing defined after a reset: write a word before you read it. While a script runs, the host can
read registers and BUF. What it writes, pushes, pops or forces is dropped, all but STOP, and the bit LOST in
DP_STATUS says so.

Main registers (32 bits, PIO layout): 0 CTRL (3:0 enable, 7:4 restart, 11:8 clock divider restart,
one bit per lane), 1 FSTAT, 2 FDEBUG, 3 FLEVEL, 4-7 TXF0-3, 8-11 RXF0-3, 12 IRQ, 13 IRQ_FORCE,
18-49 INSTR_MEM0-31, and for lane *n* at 50 + 6*n*: CLKDIV, EXECCTRL, SHIFTCTRL, ADDR, INSTR, PINCTRL.
NANDseq-P's own: 0x80 ID (`0x4E530200`), 0x81 NSDEBUG, 0x82 PAD_OEINV, 0x83 TS, 0x84 NSCTRL (WAIT
timeouts), 0x85-0x87 TRIG_CTRL, TRIG_DELAY, TRIG_WIDTH, 0x88 MATCH_CTRL, 0x89-0x8A CRC_CTRL, CRC,
0x90 + 8*n* lane *n* debug (X, Y, ISR, OSR, shift counts, state, divider).

For images ([isa.md](isa.md) section 14): 0xB0 DP_INFO (the words of BUF), 0xB1 SCRIPT_CTRL (9:0 the word to
start at, 16 GO, 17 STOP), 0xB2 SCRIPT_RP (where results go), 0xB3-0xB5 FEED_DATA, FEED_AREA, FEED_CTRL (words
from BUF to a lane), 0xB6-0xB8 DRAIN_DATA, DRAIN_AREA, DRAIN_CTRL (words from a lane to BUF, or compared),
0xB9-0xBB SNIFF_CTRL, SNIFF_POLY, SNIFF_DATA (a CRC with any polynomial), 0xBC-0xBD CHECK_COUNT, CHECK_FIRST
(wrong bits), 0xBE TRACE (one number for all that the output pins did), 0xBF DP_STATUS (0 a script runs, 3
CHECK found a wrong bit, 8 a wait ran out of time, 10 LOST).

## How to test

The chip is timed for 40 MHz. The Tiny Tapeout demo board clocks projects at 60 MHz by default. For
40 MHz, set `clock_frequency = 40e6` in the board's `config.ini`. Its firmware divides its own clock by
even numbers only, so it sets itself to 80 MHz and divides by 2: the clock is high for half of each period.
Not tried on hardware yet: there is no CMOS5L silicon so far.

### A program on a lane

UART transmit at 115200 baud from the 40 MHz clock on lane 0, with Raspberry Pi's own `uart_tx` PIO
program. The divider is an integer, so the rate is 40 MHz / (8 × 43) = 116279 baud, 0.94 % fast:

1. Load the program: `01 00 9f a0 f7 27 60 01 06 42`
2. Configure lane 0, from SM0_CLKDIV (CLKDIV 43, wrap 0-3 with optional side-set, shift right):
   `03 32 00 2b 00 00 40 00 30 00 00 0c 00 00`
3. Set lane 0's pins (TX on lane pin 8 = `uo_out[0]`): `03 37 44 10 21 08`
4. Point lane 0 at the program's start (a forced `jmp 0`): `08 00 00 00`
5. Push bytes, for example "Hi": `02 00 48 69`
6. Start lane 0: `03 00 00 00 01 01`
7. Read the bytes on `uo_out[0]` with a 3.3 V USB-UART adapter (115200 8N1).

`sw/nandseq/host.py` builds these frames for any program and lane; `python3 -m nandseq.asm` assembles PIO
source. The other lanes can run other programs at the same time: `test/test.py` runs UART and SPI
together, and Raspberry Pi's I2C program on a third lane.

### An image

This image adds 5 to a number, twice. It needs no pins and no lane, so it shows whether BUF and the script
unit work. SCK runs at clk/8 at most here, 5 MHz, because the host reads:

1. Ask how many words BUF has: `07 b0 00 00 00 00`. The last four bytes on MISO are `00 00 04 00`, 1024.
2. Write the image to BUF, from word 0: `09 00 00 50 00 14 04 60 00 00 03 00 00 00 00 00 00 00 02 00 00 00 00`.
   Word 0 adds 5 to word 4. Word 1 counts word 3 down, and goes back to word 0 until it is 0. Word 2 is the
   end. Words 3 and 4 are the numbers, 2 and 0.
3. GO, at word 0: `03 b1 00 01 00 00`. The script takes 36 clock cycles, less than 1 µs.
4. Read word 4: `0a 00 04 00 00 00 00 00`. The last four bytes on MISO are `00 00 00 0a`, 5 + 5.

`sw/nandseq/script.py` builds images. `sw/nandseq/powercut.py` builds the power-cut experiment for a NAND
flash, and `test/test_dp.py` runs it on the whole chip with a model of the flash.

## External hardware

None required. A USB-UART adapter shows the demo output. For I2C, pull-up resistors on `uio[2]` (SDA)
and `uio[3]` (SCL). For power-cut experiments, a flash and a switch for its supply. The trigger drives the
switch from one of `uo_out[0]` to `uo_out[6]`; `powercut.py` uses `uo_out[6]`.
