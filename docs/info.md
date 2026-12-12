<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

NANDseq-P is a programmable protocol sequencer. Its lanes are small deterministic cores that run the
RP2040 PIO instruction set (plus three RP2350 additions), so programs written for Raspberry Pi's PIO
run unchanged. This revision has one lane with a 32-word instruction memory and 4-entry TX and RX
FIFOs of 32 bits. Every instruction takes an exact number of cycles, so protocol timing comes from the
program, and a Python model predicts every pin on every cycle. The full contract is
[docs/isa.md](isa.md).

A host (the demo board's microcontroller) loads programs and data over SPI. The chip loses all state
when it is deselected, so the host reloads after every selection.

### Pins seen by the lane

| Lane pin | Chip pin | Direction |
|---|---|---|
| 0-7 | `uio[0]`..`uio[7]` | set by the program (inputs after reset) |
| 8-14 | `uo_out[0]`..`uo_out[6]` | output |
| 16-23 | `ui_in[0]`..`ui_in[7]` | input (16-18 are also the host SPI pins) |

Inputs pass through a 2-flop synchronizer (2 clock cycles of latency).

### Host SPI protocol

SPI mode 0, MSB first. SCK at most clk/4 for writes and clk/8 for reads. A frame starts when CS_N falls;
its first byte is a command:

| Command | Bytes that follow | MISO |
|---|---|---|
| `0x01` WRITE_IMEM | address, then (high, low) pairs; the address auto-increments | status |
| `0x02` TXF_PUSH8 | data bytes; each is one TX entry, copied to all four byte lanes | status |
| `0x03` WRITE_REG | register index, then 4 bytes (MSB first) per register; the index auto-increments | status |
| `0x04` READ_STATUS | any | status |
| `0x05` TXF_PUSH32 | 4 bytes (MSB first) per TX entry | status |
| `0x06` RXF_POP32 | 4 dummy bytes per word | RX words, MSB first; a word leaves the FIFO after its 4th byte |
| `0x07` READ_REG | register index, then 4 dummy bytes per register | register values, MSB first |
| `0x08` FORCE | instruction high, low | status; runs the instruction on the stopped lane |

Status byte: bit 7 TX overflow, 6 lane stalled, 5 lane enabled, 4 reserved instruction seen, 3 RX not
empty, 2:0 TX FIFO level.

Registers (32 bits; 1-4 use the RP2040 PIO layout): 0 CTRL (bit 0 enable, bit 1 restart, bit 2 clock
divider restart), 1 CLKDIV, 2 EXECCTRL, 3 SHIFTCTRL, 4 PINCTRL, 5 IRQ (write 1 to clear), 6 IRQ_FORCE,
7 FSTAT (PC, FIFO levels), 8 FDEBUG (sticky errors, write 1 to clear), 9 ID (`0x4E530100`), 10-14
X, Y, ISR, OSR and shift counts for debugging.

## How to test

UART transmit at 115200 baud from a 60 MHz clock, with Raspberry Pi's own `uart_tx` PIO program:

1. Load the program: `01 00 9f a0 f7 27 60 01 06 42`
2. Configure, from register 1: `03 01 00 41 00 00 40 00 30 00 00 0c 00 00 44 10 21 08`
   (CLKDIV 65, wrap 0-3 with optional side-set, shift right, TX on lane pin 8 = `uo_out[0]`)
3. Push bytes, for example "Hi": `02 48 69`
4. Start the lane: `03 00 00 00 00 01`
5. Read the bytes on `uo_out[0]` with a 3.3 V USB-UART adapter (115200 8N1).

`sw/nandseq/host.py` builds these frames for any program; `python -m nandseq.asm` assembles PIO source.

## External hardware

None required. A USB-UART adapter shows the demo output.
