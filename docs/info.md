<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

NANDseq-P is a programmable protocol sequencer under development. This revision is the first spike: one
**lane**, a tiny deterministic core that runs a program from a 32-word instruction memory, plus a 4-entry
TX FIFO. A host (the demo board's microcontroller) loads the program and data over SPI, because the chip
loses all state when it is deselected.

Every instruction takes exactly 1 + delay lane ticks, so a protocol's timing is set by the program and the
clock divider (one lane tick every `CLKDIV` clock cycles). The spike implements four instructions of ISA
v0: `JMP` (with X/Y counters and pin tests), `OUT` (shift bits from the OSR to pins or registers), `PULL`
(take a word from the TX FIFO, blocking when empty) and `SET` (immediate to pins or registers).

Host SPI protocol (mode 0, MSB first; SCK at most clk/8 when reading MISO). A frame starts when CS_N falls,
and its first byte is the command:

| Command | Bytes that follow |
|---|---|
| `0x01` WRITE_IMEM | start address, then (high, low) byte pairs; the address auto-increments |
| `0x02` TXF_PUSH | data bytes, one FIFO entry each |
| `0x03` WRITE_CFG | register index, then values; the index auto-increments |
| `0x04` READ_STATUS | any bytes |

Config registers: 0 CTRL (bit 0 enable, bit 1 restart), 1-2 CLKDIV (high, low), 3 OUTCFG (bits 2:0 base pin,
7:4 pin count), 4 SETCFG (bits 2:0 base pin, 6:4 pin count), 5 JMPCFG (bits 2:0 input pin for `JMP PIN`).
MISO returns the status byte during every byte: bit 7 FIFO overflow, 6 lane stalled on PULL, 5 lane enabled,
4 illegal instruction seen, 2:0 FIFO level.

## How to test

UART transmit at 115200 baud from a 60 MHz clock:

1. WRITE_IMEM at address 0 the 8 words `E001 80A0 E027 E700 6601 0044 E701 0001` (the program in
   `sw/nandseq/isa.py`, `UART_TX`).
2. WRITE_CFG from index 1: `00 41 10 10` (CLKDIV = 65, OUT and SET on pin 0, one pin each).
3. TXF_PUSH up to four bytes, then WRITE_CFG index 0 = `01` to start the lane.
4. Read the bytes on `uo_out[0]` with a 3.3 V USB-UART adapter (115200 8N1).

## External hardware

None required. A USB-UART adapter shows the demo output.
