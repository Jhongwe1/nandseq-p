# CAN: PASS, at attempt 2 of 10

CAN is the bus that the control units of a car use to talk to each other. NANDseq-P is a chip that runs small programs,
which move its pins with exact timing. This one sends CAN messages. sigrok's decoder `can` read back every field of
every message, with both sets of data and no warning. **The PASS is for data frames only**: see "What went wrong".

## The message

The devices on the bus, its *nodes*, share one wire. Any node may pull it low (0); if none does, it is high (1). One
message is one data frame:

| Field, in the order of the wire | Bits | Value |
|---|---|---|
| Identifier: what the message is about | 11 | random; seven 1s at the start are forbidden |
| RTR; in the extended format, SRR | 1 | RTR 0 = data frame; SRR is always 1 |
| IDE: is this the extended format? | 1 | random |
| Extended format only: more identifier, RTR, r1 | 18 + 1 + 1 | random, 0, 0 |
| r0, reserved | 1 | 0 |
| DLC: the number *n* of data bytes | 4 | random, 0 to 8 |
| Data | 8*n* | random |
| CRC, a checksum | 15 | computed |

The recording has 32 messages, 19 of them extended, with 1782 random bits.

## Who does what

**The host**, the computer that controls the chip, sends these fields: 33 + 8*n* bits, or 53 + 8*n* in the extended
format. The chip takes whole bytes, so the host adds 7 or 3 zeros, which the chip drops: 40 + 8*n* or 56 + 8*n* bits in
all. It computes only the CRC. It waits for the chip's answer to one message before it sends the next.

**The chip** makes the rest: the bit clock, the start bit, the stuff bits (after five equal bits an opposite one, which
keeps receivers in step), the end of the frame and the pause. It leaves one bit free for a receiver to acknowledge, and
tells the host whether one did. It got 2512 bits for 2825 bits on the wire, 109 of them stuff bits.

**A second node**, played by the test, has only the wire. It checks every frame and acknowledges it.

**Used:** one of four lanes, 22 of 32 instructions, a 40 MHz clock with divider 4, 20 ticks a bit: 500 kbit/s. 1 Mbit/s
(divider 2) is checked on the model only. **Not done:** two nodes starting at once, error reports, repeats, CAN FD.

## What went wrong

In attempt 1, RTR was random too. RTR = 1 makes a remote frame, a request for data. "There is no Data field in a Remote
frame, irrespective of the value of the Data length code" (specification, 10.3.2). The decoder reads data bytes there
all the same, and loses its place. So I narrowed the message to data frames, where RTR must be 0. `can.pio` did not
change. After the recording the test sends eight remote frames, which only the second node checks.

## What the documents should have said

- `heldout/README.md`: what to do when the decoder contradicts the specification.
- `heldout/formats.txt`: `Reserved bit 0: 0` and `CRC-15 sequence:` with four hex digits are missing. I guessed them.
- `docs/info.md`: words such as `next`, `side` and `pin` can't be labels. Mine was `next`.
- `docs/info.md`: `isa.execctrl()` sets `wrap_top` to 31, and `load` ORs that into the program's `.wrap`. Pass 0.
- `docs/isa.md`: how to start an open-drain pin without a pulse: level 1, direction 1, `PAD_OEINV`, level 0.

## Listening (not counted)

`listen.pio` (one lane, 26 instructions) heard the recording at full speed, and the host got all 32 messages right. With
one bit inverted, that message failed its CRC and the next three were right. It does not acknowledge.

## Opened outside this repository

- Bosch's CAN 2.0 specification, as NXP publishes it: <https://www.nxp.com/docs/en/reference-manual/BCANPSV2.pdf>,
  the first 20 pages and part B, chapters 8 to 13.
- Failed to open: <http://esd.cs.ucr.edu/webres/can20.pdf>, <http://www.vanmoergestel.nl/cses/can2spec.pdf>.
- One web search for it, without GitHub, sigrok and Raspberry Pi. I saw only the list of results.
- `sigrok-cli --show -P can` and `--version`; the session's `env.sh`; my own scratch files and Claude Code's log.
- Not the decoder's source, sigrok's tests, other results or a PIO program for CAN. I may know some from training.
