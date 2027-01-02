# EM4100

**Verdict: PASS, on attempt 2 of 10.** The host sent the fields and their parity, nothing more. This is a simulation;
nothing was tried on hardware.

EM4100 is a chip for RFID cards that only hold a number. A reader makes a 125 kHz magnetic field. The card (the
"tag") takes its power and its clock from it, and answers by switching a load, its modulator, on and off. Here
NANDseq-P is the tag and the test bench is the reader: the field comes in on one pin as a square wave, and another
pin switches the modulator (high = on). sigrok's decoder reads that second pin.

## The message

One frame of 64 bits. A tag sends frames without gaps. The test sends 17, each with its own data.

| Bits | Field | Made by |
|---|---|---|
| 9 | header, all 1 | chip |
| 8 + 32 | version or customer number, and data | payload, sent by the host |
| 10 | row parity: an even parity bit after every 4 of those 40 bits | host |
| 4 | column parity: even parity over the 1st, 2nd, 3rd and 4th bits of the 10 rows | host |
| 1 | stop bit, 0 | chip |

A bit lasts 64 periods of the field. In its Manchester code a 1 is modulator on for half a bit, then off; a 0 is
off, then on. This is the standard version, A6; I did not try the others.

## Who did what

- **Host:** 54 bits per message, 40 from the payload and 14 parity bits. It computed only the parity. They travel as
  two 32-bit words with 27 bits in each, so `host.json` counts 64.
- **Chip:** two of its four lanes (small processors), 30 of its 32 instructions. Lane 1 (5 instructions) counts
  the field and signals every half bit, 32 periods. Lane 0 (25 instructions) makes the header, the Manchester code and
  the stop bit. It goes straight on if a message is waiting, else it leaves the modulator off.
- **Clock:** 1 MHz, 8 cycles per period of the field, for a short simulation. Extra runs, not in this folder, were
  right too: 40 MHz (the first 12 bits); fields of 100, 134 and 150 kHz, the last two out of step with the clock; pauses
  between messages.

## What went wrong

Attempt 1 failed for two reasons:

1. **Polarity.** I sent the datasheet's "modulator control" as drawn: low means on. The decoder's default,
   `active-high`, wants high for on, so it read every bit inverted. Now high means on.
2. **Start.** The decoder takes the first edge in a recording for the end of a bit. Mine was the middle of the first
   bit. Nine 1s are a plain square wave, so the decoder stayed half a bit off until the first 0. Now **the recording
   starts in the middle of the first bit**; the other 16 messages are in it from end to end. The chip does send the
   first bit whole: an extra run checked it.

## What the documents should have said

- `harness.py`, `record()`: some decoders read the "idle line" before the first edge as a bit. Say so, and say whether
  a recording may start inside the first message.
- `formats.txt`: every number in the em4100 examples is 0. They don't show that it is hexadecimal, in capitals.
- `load_frames()` in `host.py`: `isa.execctrl(jmp_pin=...)` overwrites the program's `.wrap` with 31 unless it also
  gets `wrap_top=0`. The `listen` example lacks it, and works only because empty memory reads as `jmp 0`.
- `README.md`: a simulation did 12,000 to 16,000 clock cycles per second here, so choose a slow clock.

## Opened outside this repository

- [EM4100 datasheet](https://static.chipdip.ru/lib/306/DOC011306601.pdf), MikroElektronika's edition
- [EM4102 datasheet](https://www.mikrocontroller.net/attachment/116995/EM4102_Data_Sheet.pdf), EM Microelectronic, 2002:
  the same frame and line code
- two web searches (no other result opened), `sigrok-cli --version` and `--show -P em4100`, and the signature of
  cocotb's `ClockCycles`

Not opened: the decoder's source, sigrok's tests, other sessions' folders, a PIO program for this protocol.

## The other direction, not counted

`listen.pio` (one lane, 19 instructions) hears the recorded pin and hands the host the same 54 bits for all 17
messages. From a copy with one data bit inverted it hands over exactly that difference. The bench first plays the
half bit that the recording lacks.
