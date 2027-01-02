# MICROWIRE (sigrok's decoder `microwire`)

**PASS in attempt 1 of 10** (31 December 2026), without host coding.

## The message

MICROWIRE is a serial bus, often used by small EEPROMs: memories that keep their data without power. The chip controls
the bus; the test bench plays a 93C46 EEPROM with 64 words of 16 bits. CS selects it, SK is the clock, SI carries bits
to it, and SO carries bits back.

A message is one instruction to the EEPROM. While CS is high, each clock moves one bit on SI: a start bit 1, a 2-bit
opcode, a 6-bit address (x: any value) and, for WRITE and WRALL, 16 data bits.

| Instruction | Opcode, address | Clocks | Meaning |
|---|---|---|---|
| READ | 10, address | 25 | the EEPROM answers on SO: a 0, then the word |
| WRITE, ERASE | 01 or 11, address | 25, 9 | store the data bits, or all ones |
| WRALL, ERAL | 00, 01xxxx or 10xxxx | 25, 9 | the same for all 64 words |
| WEN, WDS | 00, 11xxxx or 00xxxx | 9 | allow or forbid the four that change the memory |

After those four, CS goes low, which starts the writing, and high again. SO then shows 0 for busy and 1 for ready.

The fields come from the random payload. Writing is forbidden at first, so I passed over values that would have changed
the memory before a WEN. A READ's word comes from the payload too, unless an earlier message had set it. The messages
were 17 READ, 19 WRITE, 18 ERASE, 6 WEN and 4 WDS. The decoder reports bits, not instructions: 2314 entries, all as
expected.

## Who does what

- **The host** sends 8 bits a message (opcode and address), and 16 more for WRITE and WRALL: 816 bits in all. It
  computes nothing.
- **The chip** makes CS, the clock, the start bit and the gaps, finds out from the opcode how many clocks follow, waits
  until the EEPROM is ready, and hands the host each word it reads.
- **Used:** one of four lanes (small processors that share room for 32 instructions) and 30 instructions. At 40 MHz with
  CLKDIV 20 an instruction takes 0.5 µs, and SK runs at 250 kHz, the most that the EEPROM takes at 2.7 V.

The bench's EEPROM decodes the wires itself and checks nine minimum times of its datasheet. The program also passed with
its delays at zero and at the datasheet's longest, and at 1 MHz with the limits for 5 V.

**The other direction works too.** `listen.pio` (one lane, 31 instructions, CLKDIV 1) heard all 64 messages. Where I
inverted one data bit in a copy of the recording, exactly that bit changed. This took 14 minutes, the first part 17.

## What went wrong

- Both programs passed their first simulation. The page reader could not decode the PDFs, so I converted them to text.
- The drawn data has no WRALL and no ERAL; only 6 of 2000 made-up draws were like that. I wrote the draw a second time,
  separately, with the same result. The judge's second data set has six of them, and the listener hears those too.
- Of nine copies that I broke on purpose, the test caught seven. One made the chip wait forever, and nothing stopped the
  simulation. One passed: without a pull-up resistor on SO, the chip gets stuck only if a message tries to write while
  that is forbidden, and none does.
- The listener read SO just as SK falls, which is when the slowest EEPROM answers. It now reads it 10 cycles later.

## What the documents should have said

- **heldout/prompt.md:** does "the specification does not allow that value" include "not at this moment"? And where does
  the other device's data come from? My answers are above.
- **heldout/README.md:** give every test a time limit, `@cocotb.test(timeout_time=…, timeout_unit="ms")`. Neither
  harness.py nor judge.py has one, and an attempt that hangs counts.
- **docs/info.md:** because TXF_PUSH8 copies a byte to all four byte lanes, a program can send it and then read it again.
  Mine finds the opcode that way.
- **docs/isa.md:** how a host sees, without writing a register, that a lane waits for its next message: STALLED in
  SM*n*_EXECCTRL, and the address in SM*n*_ADDR.

## What I opened outside this repository

- **The specification I followed:** [NM93C46][1], Fairchild, 2000. **To compare:** National's [AN-452][2], and the
  datasheets [CAT93C46][3], [AT93C46][4], [93C46A/B/C][5] and [93C06/46][6].
- **Not used:** a [second copy][7] of 5, an [empty copy][8] of 2, and [Microchip's own link][9] to 5, which was refused.
- Five web searches, cocotb's installed sources, `../env.sh` (the tools' paths), `sigrok-cli --version` and `--show`.
- **Not opened:** the decoder's source, sigrok's tests, other results, PIO programs for MICROWIRE. But I remembered from
  training roughly what the decoder reports (SI and SO for each clock after the start bit, and a status check when CS
  is high without one), and used that for the expected list.

[1]: https://www.rcscomponents.kiev.ua/datasheets/nm93c46.pdf
[2]: https://bitsavers.mirrorservice.org/components/national/_appNotes/AN-0452.pdf
[3]: https://docs.rs-online.com/e67f/0900766b8121eb28.pdf
[4]: https://ece-classes.usc.edu/ee459/library/datasheets/AT93C46.pdf
[5]: https://ww1.microchip.com/downloads/en/DeviceDoc/20001749K.pdf
[6]: https://xdevs.com/doc/_Datasheets/ROM.EEPROM/93C46.pdf
[7]: https://store.comet.bg/download-file.php?id=7048
[8]: https://web.pa.msu.edu/people/edmunds/Disco_Kraken/SPI_Documents/national_semi_an_452_microwire_1992_ti_snoa743.pdf
[9]: https://ww1.microchip.com/downloads/aemDocuments/documents/MPD/ProductDocuments/DataSheets/93AA46A-B-C-93LC46A-B-C-93C46A-B-C-1-Kbit-Microwire-Compatible-Serial-EEPROM-20001749.pdf
