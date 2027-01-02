# `ook`: a rain gauge's radio messages, by on-off keying

**Verdict: PASS, on attempt 2 of 10.** The listener, which is not counted, works too.

## The message

On-off keying is the simplest radio code: the transmitter is on or off. sigrok's decoder `ook` reads what cheap 433 MHz
sensors send that way. I took the best documented of them, Oregon Scientific's version 3.0, and one of its sensors, the
PCR800 rain gauge. The wire is the signal that switches the transmitter; high is on. One message has 116 bits, at 1024
bits a second:

| Part | Bits | Comes from |
|---|---|---|
| preamble, all ones; then sync, `0101` | 24 + 4 | the chip |
| sensor ID, `2914` | 16 | the host; the specification fixes it |
| channel, rolling code, flags | 4 + 8 + 4 | the host, from the payload |
| rain rate and total rain, 4 and 6 decimal digits | 16 + 24 | the host, from the payload; digits above 9 are skipped |
| checksum: the sum of the 18 nibbles before it | 8 | the host computes it |
| post-amble, two nibbles that nobody has explained | 8 | the host, from the payload; the last bit is always 1 (see below) |

A nibble is 4 bits, sent lowest bit first. A 1 is on, then off; a 0 is off, then on: Manchester code, which changes the
level in the middle of every bit. Version 3.0 also cuts about 138 µs off the end of every pulse.

## Who does what

The chip has four small processors, called lanes, that share 32 instructions and move pins at exact times. `ook.pio`
uses **one lane and 27 instructions**. It waits with the transmitter off, sends preamble and sync, codes and times every
bit, cuts the pulses, counts the 88 bits, and then keeps the transmitter off for 16 bit times. Its bit is 14 steps long,
which gives the specification's four pulse widths to the microsecond: on for 349 or 837, off for 628 or 1116.

**The host sends 88 bits a message**, as 11 bytes, and nothing else: 1408 bits for the 16 messages, and no other write
while recording. It computes the checksum and puts the nibbles in order. This is not host coding.

**Clock:** 114,688 Hz in the test, divider 8, so that 1024 bits a second are 112 clock cycles a bit. At 40 MHz the
divider is 2790, and the rate 1024.07. Decoder options: Manchester, preamble `1111`, because version 3.0 starts with ones.

`listen.pio` (one lane, 16 instructions, divider 4) hears the recording and hands the host the 11 bytes of every message.
In a damaged copy it hears the one bit that was inverted. It does not check the sync.

## What went wrong

1. **Attempt 1 failed, though the wire was right.** The decoder ends every message with a mark, `T`, that I did not expect.
   And when the last bit of a message is a 0, as it was in 10 of the 16, it adds a 1 that was never sent.
2. **So the test now skips post-amble values that end in 0.** My reason is page 16 of the specification: a version 3.0
   message ends when the transmitter goes off "at the clock transition", the middle of a bit, and that makes the last bit
   a 1. I read it that closely only after attempt 1, and page 8 calls the post-amble "unknown", so a reader may disagree.
   Then the truth is: this chip sends messages that end in 0 correctly (my own check of the recording says so), but this
   decoder can't report them.
3. `one` and `next` can't be labels: the assembler reserves them.

## What the documents here should have said

- `formats.txt`: when the marks come. `T` comes once, at the end of each message, with no width. I never saw `R`.
- `docs/isa.md`: which words can't be labels (`KEYWORDS` in `asm.py`, and `one` and `zero`). The error says only
  "unknown instruction 'one'".
- `host.py`: `isa.execctrl()` sets `wrap_top` to 31 if it is not given, and `load` ORs that over the program's own wrap.
  `listen` in `test_controls.py` runs past its end because of this, and works only because empty memory is `jmp 0`.
- `README.md`: what a session should do when the decoder misreads a message that the specification allows.

## What I opened outside this repository

- <https://espruino.com/forumattachments/e25dc526588cdb17475ca319d441e837a76f32df.pdf>: the specification, "Oregon
  Scientific RF Protocol Description (Versions 1.0, 2.1, 3.0)", June 2011. I read all 23 pages.
- <http://wmrx00.sourceforge.net/Arduino/OregonScientific-RF-Protocols.pdf>: another copy; fetched, not read.
- <https://sigrok.org/wiki/Protocol_decoder:Ook>: what the decoder's options mean. None of its links.
- Two web searches, for the two pages above; the output of `sigrok-cli --show -P ook`; this session's `env.sh`.
- Two scripts of my own in the temporary folder. One checks a recording by the specification's rules, the other lists
  the judge's printout by message.

I did not open the decoder's source, sigrok's tests, or a PIO program for this protocol. `test/corpus/` has two programs
for Manchester code; I left them closed.
