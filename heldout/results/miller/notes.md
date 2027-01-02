# miller: NFC frames from a reader to a card

**PASS at attempt 1 of 10, without host coding.** sigrok read all 32 frames exactly as sent, with the drawn
data and with the judge's other data.

**The protocol.** An NFC reader powers a card through a magnetic field that swings at 13.56 MHz, and talks to
it by switching the field off for about 2 µs at a time. The code, *modified Miller*, has one kind of mark, this
pause, and its place is the data. A bit lasts 128 periods of the field (9.44 µs, 106 kbit/s). A 1 has its pause
in the middle of the bit, a 0 after a 0 at the start of the bit, and a 0 after a 1 has none. A frame starts
like a 0 after a 0. Then come its bytes, bit 0 first, each with an odd parity bit after it. It ends with a 0
and one more bit without a pause. The recording begins like this (`_` is a pause, four characters are a bit):

    start   byte 06, bit 0 first                      parity
    _---    _--- --_- --_- ---- _--- _--- _--- _---   --_-

**The message** is one *standard frame* of four bytes: two data bytes, which the standard leaves open and the
random number fills, and their checksum, CRC_A. The command HLTA, which puts a card to sleep, is such a frame.

| | |
|---|---|
| The host sends | 32 bits for each message: the four bytes. It computes only the CRC_A |
| The chip adds | the start, four parity bits, the end, the Miller code, and a gap of about 16 bits |
| Random data | 16 bits in each message, 512 in all |
| Used | 1 of 4 lanes, 27 of 32 instructions, none of NANDseq-P's own extensions |
| Clock | 13.56 MHz, like the field: a bit is 128 cycles, a pause 32 or 2.36 µs (2.0 to 3.0 are allowed) |
| Wire | lane pin 8 (`uo_out[0]`): 1 = field on, 0 = pause |

The lane has no register left to remember whether the last bit was a 1. So the code that fetches the next bit
is there twice: one copy runs after a 0, the other after a 1.

**What the PASS does not say.** sigrok may accept times that the standard does not. So the test also checks
that every pause is on the right clock cycle, and that the next frame comes later than a card may start to
answer. Nine copies of the program, each broken on purpose, all failed it. No card answers here: its answer is
in another code, which this decoder does not read. The pin only says when the field is on; a real reader needs
a transmitter behind it, on the same clock. Other lengths (1, 7, 8, 16 and 21 bits; 1, 3 and 9 bytes with
autopull) were right in simulation, but not judged, and that test is not in this folder.

**Listening** (not counted). `listen.pio` (1 lane, 22 instructions) hears the recording and hands the host the
same 32 words. From a copy with one pause missing it drops the damaged frame, sets IRQ flag 0, and goes on.

## Sources

- [ECMA-340, 1st edition](https://www.ecma-international.org/wp-content/uploads/ECMA-340_1st_edition_december_2002.pdf):
  9.2.1 the pause and the code, 11.2.1 frames and times, annex A the checksum
- [ECMA-340, 3rd edition](https://www.ecma-international.org/wp-content/uploads/ECMA-340_3rd_edition_june_2013.pdf):
  for the code it only points to ISO/IEC 14443-2
- [ISO/IEC 14443-3, draft of June 2008](https://wg8.de/wg8n1454_17n3497_Ballot_3rdCD14443-3.3.pdf): 6.2 frames and
  times, 6.4 commands, annex B an example frame that the test checks itself against

Three web searches led there; I opened nothing else, and met no decoder source, sigrok test or PIO program for
this code.

## What went wrong, and what the documents should have said

The first simulation and the first attempt passed. The rest is small:

- `right` can't be a label. No document lists the assembler's reserved words (`one`, `zero`, `left`, `right`,
  `next`, `clear` and more), and its message, "expected a value, found 'right'", does not say it.
- `isa.execctrl()` sets `wrap_top` to 31 by default, and `load_frames` ORs that into the program's own wrap. So
  whoever sets `jmp_pin` must add `wrap_top=0`. The example `listen` does not: its lane wraps at 31 instead of
  8, and works only because empty memory reads as `jmp 0`.
- `formats.txt` does not show how a `bitstring` ends that is not a multiple of four bits long. I guessed that
  only a full group of four gets a space; a wrong guess would have cost an attempt.
- The session's web reader does not decode PDFs. `pdftotext` did, but `session.sh` does not list it as needed.
