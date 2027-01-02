# T55xx: an RFID reader talks to a card

**PASS at attempt 5 of 10**, without host coding. The chip also hears its own recording (not counted).

A T5557 is the chip in a 125 kHz RFID card. It has no battery: it lives on the reader's magnetic field, which
swings 125,000 times a second. The reader talks by switching that field off for short gaps. The time between two
gaps is one bit: 24 periods of the field (8 µs each) are a 0, 56 are a 1. After more than 64 periods without a gap
the command is over, and the card carries it out.

NANDseq-P has four small processors, called lanes, that run PIO programs, as the Raspberry Pi Pico does. Here it
is the reader. One lane turns bits into gaps. A second makes the 125 kHz between them; the decoder reads its pin,
which in a real reader would drive the coil's amplifier. In periods:

    start gap 40 | field 56 = 1 | gap 24 | field 24 = 0 | gap 24 | ... | field for 771 or more = the end

## The message

One message is one command. The test sends 24:

| Command | Sent | Fields and their bits, in the order on the wire | Bits | From the host |
|---|---|---|---|---|
| write a block | 10 | opcode 2, lock 1, data 32, address 3 | 38 | 40 |
| write, with password | 10 | opcode 2, password 32, lock 1, data 32, address 3 | 70 | 72 |
| wake up | 1 | opcode 2, password 32 | 34 | 40 |
| read a block | 1 | opcode 2, a fixed 0, address 3 | 6 | 8 |
| read a page; reset | 1 each | opcode 2 | 2 | 8 |

Eight writes carry user data, eight the card's configuration, four its password. Of the 1124 bits, 971 come from
the random payload; the datasheet, or the kind of command, fixes the rest.

**The host computed nothing;** there is no checksum. It pushes the bits as bytes, with zeros in front to fill the
first one: 1184 bits for 1124. It sends no length. The program drops zeros before the first 1, takes a byte of
zeros as the reset (00, the only opcode used that starts with a 0), and ends the command when nothing more comes.
So the host pushes a command only when the lane is waiting for one.

**Used:** 2 of 4 lanes, 19 of 32 instructions (17 + 2), chip clock 250 kHz to keep the simulation short. With
clock dividers of 320 and 160 instead of 2 and 1 it runs at 40 MHz: I simulated one command, with the same times.

**Not shown by this PASS:**
- The decoder names no fields in "wake up" and "read a block". In these two, only the bits are compared.
- Not sent: opcode 01, the maker's test mode, and "read a block" with a password, which looks like a write on the
  wire. Only the card's settings tell them apart.
- The option `em4100_decode` is off: it reads written data as a card number, and this data is random.
- The times are the T5557's. The newer ATA5577C allows write gaps of 20 periods at most, and the older T5551 needs
  16 ms after a write, not 6. They need other delays.

## What went wrong

- **Attempts 1 to 3:** I gave the decoder the first lane's line, which is 1 while the field is on. It said "Start
  gap" once and nothing more. I blamed the polarity, then the moment at which the recording starts. Both were
  wrong: this decoder wants the 125 kHz itself. The second lane is the cure.
- **Attempt 4:** all values were right, but not my wording. The decoder writes hex without leading zeros, and
  `Biphase` for the datasheet's "Biphase('50)"; I had "Safer Key" in decimal, and field names in the two commands
  above. I changed only these texts. The values still come from the payload.
- The assembler refused the label `zero`: it is a reserved word.

The documents should have said:
- `heldout/pool.csv`: what signal a wire carries. Here `data` is the field, 125 kHz with gaps; sigrok's help says
  only "Data line".
- `heldout/formats.txt`: the base and the leading zeros of numbers, and which messages get no fields.
- `docs/isa.md`: which words can't be labels (`zero`, `one` and the assembler's other keywords).
- `heldout/README.md`: that a simulation runs about 10,000 clock cycles a second, so a slow protocol wants a slow
  chip clock.

## The other direction

`listen.pio`, one lane with 24 instructions, times the field between two gaps, as the card does, and gives the
host the bits of each command in 32-bit words. It uses the chip's timeout for `WAIT`, which PIO does not have. It
heard all 24 commands, in both recordings of attempt 5. In a copy with one 0 as long as a 1 it heard a 1, as it
should, and from a reader 1 % fast the right command. This took 5 minutes, the first part 47.

## Sources: everything that I opened outside this repository

- The specification: [T5557 datasheet](https://media.digikey.com/pdf/Data%20Sheets/Atmel%20PDFs/T5557.pdf), Atmel,
  Rev. 4517G: Table 2 (times), Figure 11 (commands), Figure 3 (configuration).
- To compare: ATA5577C, Microchip DS70005357B, at
  [two](https://ww1.microchip.com/downloads/en/DeviceDoc/ATA5577C-Read-Write-LF-RFID-IDIC-100-to-150-kHz-Data-Sheet-DS70005357B.pdf)
  [addresses](https://ww1.microchip.com/downloads/aemDocuments/documents/WSG/ProductDocuments/DataSheets/ATA5577C-Read-Write-LF-RFID-IDIC-100-to-150-kHz-Data-Sheet-DS70005357B.pdf);
  [T5551](https://orangetags.com/wp-content/downloads/datasheet/Atmel/T5551.pdf);
  [ATA5551](https://media.digikey.com/pdf/Data%20Sheets/Atmel%20PDFs/ATA5551.pdf).
- The result lists of three web searches for these datasheets, without sigrok.org, github.com and gitlab.com.
- The output of `sigrok-cli --version` and `sigrok-cli --show -P t55xx`.

I met no decoder source, sigrok test or PIO program for this protocol, and no person helped. From my training I
had a vague memory that this decoder tells commands apart by their number of bits. I did not build on it.
