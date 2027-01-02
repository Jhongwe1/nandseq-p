# Maple bus

**PASS at attempt 1 of 10.** With both sets of data, sigrok read all 32 frames on the wires exactly as they were sent.

**The protocol.** The Maple bus connects SEGA's Dreamcast console to its controllers. Both sides send in turn on the
same two wires, SDCKA and SDCKB; while nobody sends, pull-up resistors hold them high. For each bit, one wire is the
clock and the other carries the bit, which is read when the clock falls. After every bit the wires swap roles. A start
pattern comes before the bits (SDCKB pulses low 4 times while SDCKA is low), and an end pattern after them (SDCKA
pulses low twice while SDCKB is low).

**The message is one frame**, the smallest unit on this bus:

| Field | Bits | Value |
|---|---|---|
| size: how many 32-bit words of data | 8 | random |
| sender | 8 | random: the console, at one of its 4 ports |
| receiver | 8 | random: the device at that port, or one of 5 units that plug into it |
| command | 8 | random, from the codes that a console may send with this size |
| data | 32 × size | random |
| checksum | 8 | the exclusive OR of all bytes before it |

The chip is the console and sends 16 frames, with 14 to 246 words of data. The test bench is the device: it decodes
each frame by itself, checks it, and answers with a frame, as the bus demands. The 16 commands drawn are all codes that
SEGA's list leaves free, so every answer is "Command Unknown". A separate run, checked by the bench and not by sigrok,
covered the commands on the list and frames without data.

**The host**, which feeds the chip, sent the frames and nothing else: 40 + 32 × size bits each, so 488 to 7,912, and
58,688 in all. It computed only the checksum. There is no host coding: the program adds the start, the clocks and the
end, knows from the size where the frame ends, and then lets go of the wires for the answer.

**The chip** used one of its four lanes (small processors), 31 of the 32 instructions that they share, and a 40 MHz
clock divided by 5. A bit takes 4 steps of 125 ns: 2 Mbit/s, the bus's top speed. Each word of data costs 3 more steps.

**The other direction** (not counted) works too. `listen.pio`, one lane and 25 instructions, hears the recording on two
input pins at its real speed, and the host gets the same 32 frames. From a copy with one bit inverted, it gets that bit
inverted. The chip can't hold both programs at once: together they have 56 instructions.

**Not shown:** that a real controller accepts this timing. Each bit is on its wire 125 ns before the clock falls. That
is the least that dreamcast.wiki lists; a real console gives about 160 ns. A divider of 7 would give 175 ns (not tried).

## What went wrong, and what the documents should have said

- The assembler refused my label `next`: a reserved word, like `prev`, `left` and `one`. docs/isa.md should list them.
- I calculated that the host could not keep up, and raised its SPI clock in the test from clk/12 to clk/8. Measured
  later, that was wrong: at clk/12 only the checksum sometimes comes about 3 µs late, and the frame waits for it
  unharmed. docs/info.md could say how fast a host can feed a lane.
- `load()` ignores a program's `.clock_div`, so the test gives the divider again. sw/nandseq/host.py should say so.
- heldout/formats.txt shows no hex letter for this decoder. Upper case was a guess, and it was right.

## What I opened outside this repository

- Two web searches, with github.com, gitlab.com and sigrok.org left out
- Marcus Comstedt: http://mc.pp.se/dc/maplewire.html and https://mc.pp.se/dc/maplebus.html, with the figures
  http://mc.pp.se/dc/phases.gif, http://mc.pp.se/dc/leadin.gif and http://mc.pp.se/dc/leadout.gif
- https://dreamcast.wiki/Maple_bus
- SEGA's patent US 6,324,603: https://patents.google.com/patent/US6324603B1/en, and its page images:
  https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/6324603
- A related patent: https://patents.google.com/patent/US6338105B1/en
- SEGA's manual: https://segaretro.org/images/7/78/DreamcastDevBoxSystemArchitecture.pdf
- The output of `sigrok-cli --show -P maple_bus`

I met no decoder source, no sigrok test and no PIO program for this bus. dreamcast.wiki links to measurements in a Pico
project on GitHub, which I did not open. Before attempt 1 I computed the frame sizes of both sets of data, to know how
long a run takes; the program and the test don't depend on them.
