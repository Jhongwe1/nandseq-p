# seven_segment: PASS on attempt 2 of 10, without host coding

**The protocol.** A 7-segment display draws a character with seven bars, a to g, and has a decimal point, dp. Each has
its own wire, and a high level lights it (a "common-cathode" display). There is no clock and no checksum: the wires
that are high at a moment are the character.

```
 aaa
f   b      0 = a b c d e f     1 = b c     E = a d e f g
 ggg
e   c      The whole font is in seven_segment.pio.
 ddd  dp
```

A display with several digits shares these wires and shows one digit after the other. The MAX6950/MAX6951 datasheet
gives each digit 200 µs, of which at least the last 12.5 µs are dark, so that it does not shine into the next one. The
chip sends that. The dark gap also separates two equal characters, which would otherwise look like one.

**A message** is one character with the gap in front of it. It has two fields: the character, 0 to F (4 bits), and the
point (1 bit). I sent 64, so 320 random bits.

**How the chip does it.** NANDseq-P has four lanes: small processors that run one instruction per tick and move pins at
exact times. Two of them work here.

- Lane 0 holds the font, as a table of jumps. One instruction can jump and set five pins, but a character has seven
  segments, so each row passes the other two to a second row. The segments go to five scratch pins first. The lane reads
  them back, adds the point, waits for the next 200 µs slot and then changes all eight wires on one clock edge. If they
  changed one by one, a decoder would see wrong characters in between.
- Lane 1 is the clock of the display: it begins a slot every 200 µs and makes the display dark at the end of it.

| | |
|---|---|
| Sent by the host | 8 bits a message: the character (4), the point (1) and three zeros that fill the byte. It computed nothing |
| Lanes and instructions | 2 lanes, 28 + 2 = 30 of 32 instructions. Before the start, the host has lane 0 run 2 more, which make pins outputs |
| Pins | the 8 wires, and 5 scratch pins that must stay unconnected |
| Clock | 8 MHz, to keep the simulation short. The same test also passed its own checks at 40 MHz, where only lane 1's divider differs (250, not 50). The judge saw 8 MHz |
| On the wires | lit for 1,496 clock cycles (187 µs), dark for 104 (13 µs), the same for every character |
| Listening (not counted) | works: `listen.pio`, one lane, 32 instructions. From the recording it gives the host the 64 bytes that were sent. It does not notice lit segments that are no character |

## What went wrong, and what the documents should have said

1. **Attempt 1 failed.** The decoder read all 64 characters, but it also reports every dark gap, as a single space, and
   `expected.txt` did not have those. I added a line with a space in front of each character. The recording is the same
   in both attempts. `formats.txt` should list the space; it only has forms that occur in sigrok's tests.
2. **The sources disagree on two characters.** Table 15 of the MAX6950 datasheet lights f in D, which must be a misprint;
   the DM9368 datasheet and Wikipedia do not. The DM9368 draws 9 without its bottom bar, the other two with it. I
   followed the majority both times.
3. **The assembler.** `next` can't be a label, because it is a keyword, but the error message blames `public`.
   `mov pindirs` needs `.pio_version 1`. docs/isa.md should say both.
4. **Simulation speed.** It is 10,000 to 20,000 clock cycles a second, so the first run, at 40 MHz, took 45 s.
   heldout/README.md should give this number, because it decides which clock is practical for a slow protocol.

## Opened outside this repository

- MAX6950/MAX6951 datasheet, for the font, the point and the timing: read at
  http://images.100y.com.tw/pdf_file/35-MAXIM-MAX6950,51.pdf. The maker's copies did not load:
  https://www.analog.com/media/en/technical-documentation/data-sheets/MAX6950-MAX6951.pdf and
  https://datasheets.maximintegrated.com/en/ds/MAX6950-MAX6951.pdf
- DM9368 datasheet, for the font: https://media.digikey.com/pdf/Data%20Sheets/Fairchild%20PDFs/DM9368.pdf. Fetched but not
  used: https://www.eng.auburn.edu/~niuguof/2210lab/data%20sheets/DM9368_7seg_decoder.pdf and
  https://roblab.org/courses/embedded/datasheets/DM9368-7SegmentHexDecoder.pdf
- https://en.wikipedia.org/wiki/Seven-segment_display and
  https://en.wikipedia.org/wiki/Seven-segment_display_character_representations, for the font and the blanking
- https://tinytapeout.com/specs/pcb/, https://tinytapeout.com/guides/get-started-demoboard/ and
  https://tinytapeout.com/specs/pinouts/: none of them says how the demo board's own display is wired
- Three web searches, with sigrok.org and GitHub blocked; the output of `sigrok-cli --show`; cocotb's `triggers.py`,
  `_extended_awaitables.py` and `clock.py`, to see why simulating was slow; the session's `env.sh`

I did not open the decoder's source, sigrok's tests or a PIO program for this protocol. From training I half remembered
that the decoder writes a dark display as a space. I did not rely on that: attempt 1 expected no spaces.
