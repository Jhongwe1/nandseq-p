# S/PDIF, for sigrok's decoder `spdif`: PASS

**PASS on attempt 4 of 10, without host coding.** The listening part works too; it is not counted.

S/PDIF carries digital sound from one device to another, over one wire without a separate clock. The chip, NANDseq-P, has four small
processors ("lanes") that switch pins at exact times and share room for 32 instructions.

**The message** is a subframe, one sample of one channel: "the smallest structural element" (BS.647-3, 2.7). It lasts 32 bit times:
4 for a start mark (the preamble: B, M or W), 24 for the sample, and one each for V (is the sample valid), U (user data), C (a piece
of the channel status, which describes the sound) and P (parity). The test sends 400, which is 200 stereo frames at 48 kHz.

| | Sending, `spdif.pio` | Listening, `listen.pio` |
|---|---|---|
| The host, for each message | sends 32 bits: sample, V, U and C are 27, and 5 are unused | reads 32 bits: the kind of preamble and the 28 others |
| The host computes | nothing, it only packs the fields | nothing; it can check the parity |
| The chip does | preambles and their order, line code, parity, timing | finds the preambles, follows the sender's clock, undoes the line code |
| Resources | 1 lane, 32 instructions, 36.864 MHz, divider 2 | 1 lane, 26 instructions, 36.864 MHz, divider 1 |

- The lane first sends one subframe of zeros that it makes itself, because a receiver must measure the bit rate before it can read.
  It is not a message, and the decoder does not report it.
- The test also compares the line with the standard on every clock cycle. This held for all five sets of data that the judge and I used.
- All fields come from the payload, except what the signal itself decides (48 kHz, 24 bits, consumer sound, category "general"). U is
  a choice: EBU Tech 3250 leaves it free, but IEC 60958-3 wants 0 unless the kind of device defines a use.

## What went wrong

- **Attempts 1 and 2: the decoder said nothing.** The signal was right, but the recording began at the wrong moment. The decoder has no
  option for the bit rate, so it measures the first pulses, and it seems to count from the start of the recording to the second
  edge. Idle line (attempt 1) or a start on the first edge (attempt 2) makes that length wrong for good. Now a second pin, the
  word clock, rises just before the signal and starts the recorder 2 samples before the first edge.
- **Attempt 3: two texts were not as I had guessed.** `Aux` and `Sample` both print the whole sample, first bit on the wire highest.

**This was not fully blind.** I did not open the decoder's source, sigrok's tests, other results or a PIO program for S/PDIF. But I
seem to know parts of that source from my training. I remembered how it measures the first pulses before I had compared attempts 1
and 2, which point to the same cause. My first guess for an invalid sample, `E`, was right, and nothing that I had read says so.
So this PASS does not show that the public facts alone are enough.

## What the documents should have said

- harness.py: `record()` gives the decoder "some idle line first". For a wire that is never idle, start the recorder with the signal.
- judge.py could also print the classes that it does not compare: `bitrate` might have shown the cause after attempt 1.
- formats.txt: the S/PDIF example is a sample with a single 1, which hides what `Aux` prints, and in which order.
- `load()`: `execctrl=isa.execctrl(jmp_pin=...)` silently moves the program's `.wrap` to 31; add `wrap_top=0`. The `listen` example has
  this fault too, and works because empty memory jumps to 0. `load()` also ignores `.clock_div`.
- docs/isa.md: the assembler reads `one` and `zero` as numbers, so they can't be labels.

## Opened outside this repository

- https://www.itu.int/dms_pubrec/itu-r/rec/bs/R-REC-BS.647-3-201103-I!!PDF-E.pdf (the free description of this wire)
- https://www.itu.int/dms_pubrec/itu-r/rec/bs/R-REC-BS.647-2-199203-S!!PDF-E.pdf (fetched, not read)
- https://tech.ebu.ch/docs/tech/tech3250.pdf
- https://cdn.standards.iteh.ai/samples/11475/4aabd024437b4f73aef533e733067d28/IEC-60958-3-2003.pdf (public sample)
- https://cdn.standards.iteh.ai/samples/101992/516c4841392b4ce58e9d40c4f3c7c650/IEC-60958-3-2021.pdf (public sample)
- https://www.cirrus.com/docs/an/overview-of-digital-audio-interface-data-structures.pdf
- Three web searches; their summaries also quoted TI's McASP guides and ST's AN5073.
- `sigrok-cli --version` and `--show -P spdif`, local copies of the PDFs, this session's own log, my own scratch scripts.
