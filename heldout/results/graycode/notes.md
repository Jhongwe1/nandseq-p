# graycode: the chip plays a rotary encoder

**PASS at the first attempt**, with both sets of data. The host sends the message and nothing else.

## The protocol

A rotary encoder tells a machine where a shaft stands. This one has 8 wires and 256 positions a turn. There is
no clock and no frame: the wires always show the position, in Gray code. Line *n* is 1 where bit *n* of the
position differs from bit *n* + 1, and line 7 is bit 7.

| Position | 0 | 1 | 2 | 3 | 4 | 127 | 128 | 255 |
|---|---|---|---|---|---|---|---|---|
| Lines 7 to 0 | 00000000 | 00000001 | 00000011 | 00000010 | 00000110 | 01000000 | 11000000 | 10000000 |

From one position to the next, and from 255 to 0, only one wire changes. So a machine that looks in the middle
of a change is wrong by one position at most.

**The message is one step of the shaft.** Its only field is the direction, one bit. The test sends 512 random
steps. For each position the decoder says `phase`, the position, and `count`, steps forward minus steps back.

## Who does what

- **The host** sends 1 bit for each step (1 = forward), 32 steps in a word, and computes nothing.
- **The chip** needs two of its four lanes (small processors that share a memory of 32 instructions) and 19
  instructions: [graycode.pio](graycode.pio). Lane 0 takes the bits and makes a step every 64 clock cycles;
  without a bit, the shaft stands still. Lane 1 keeps the position, adds or subtracts 1, works out the Gray code
  and changes the lines, pins 0 to 7, on one clock edge. Pin 8 carries the direction from lane 0 to lane 1; it is
  not part of the protocol.
- **The clock** is 250 kHz: 3906 steps a second, 916 turns a minute. The encoder in the specification may make
  1000. At 40 MHz, a clock divider of 160 in both lanes gives the same speed.

**Not seen by the judge:** line 6, which first changes 64 steps from the start, while the random steps stay within
40. So [the test](test_graycode.py) also turns the shaft once around and back and compares all 256 positions with
the rule above. And the decoder reports a position when the shaft leaves it, so never the last one.

**The other direction:** [listen.pio](listen.pio), one lane and 12 instructions, hears the recorded wires and gives
its host the same 512 bits, the last step included. When two steps in the recording are exchanged, it hears that.

## What I opened outside this repository

- The specification: [Electro Cam PS-4256/4456, Absolute Gray Code Encoder](https://static1.squarespace.com/static/58e274951b631bf0ffe7f6d8/t/5907d230197aea19727eea14/1493684789615/Encoder201.pdf).
  The rule is on page 3, all 256 positions on page 4, the speed limit on page 7.
- [US patent 2,632,058](https://patents.google.com/patent/US2632058A/en), Frank Gray's own: only what a page reader quoted.
- Two copies of the Omron E6C2-A data sheet that did not load: [1](https://edata.omron.com.au/eData/Encoders/Q107-E1-02.pdf),
  [2](https://www.mouser.com/datasheet/2/307/omron_omrns03998_1-1928200.pdf).
- The summaries of three web searches, `sigrok-cli --show -P graycode`, and this session's `env.sh` (a folder name).

I did not meet the decoder's source, sigrok's tests or a PIO program for this protocol.

## What went wrong, and what the documents should have said

- `load_frames` (`sw/nandseq/host.py`) ORs the caller's `execctrl` into the program's, and `isa.execctrl()` sets
  `wrap_top` to 31 by default. `isa.execctrl(jmp_pin=8)` alone would have moved this program's wrap; I saw it in
  time. The docstring should say: pass `wrap_top=0`. The `uart_rx` tests run with the wrap at 31 instead of 8, and
  work only because empty program memory means `jmp 0`.
- `next` can't be a label: it is a word of the assembler (`irq next`). `docs/isa.md` should list these words.
- `formats.txt` shows one `phase`, "0": not that it is decimal, nor that the last position is never reported. I
  guessed both, rightly. A few lines in a row would have told.
- Before `replay` plays its first sample, pull-ups hold the wires at 1, and a lane that already runs hears a jump.
  Its docstring should say so. My test plays one sample before it starts the lane.
- My own mistake: a check of the 64 cycles failed on times in fractions of nanoseconds. Whole picoseconds fixed it.
