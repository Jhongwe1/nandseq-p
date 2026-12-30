# JTAG (`jtag`): PASS at attempt 2 of 10, without host coding

**JTAG** (IEEE 1149.1) is the test and debug port of most large chips. A controller, here NANDseq-P, drives a
clock (TCK), data for the device (TDI), and TMS, which moves a machine of 16 states in the device one step a
clock. The device answers on TDO. Data travels in *scans*: bits are shifted into a register of the device,
lowest first, while its old contents come back. That is the instruction register (IR) or a data register (DR).

**The message is one scan.** The test sends 32: 16 of each kind, 2 to 61 bits long, 1060 bits in all. The
fields, from the payload, in wire order:

| Bits | Field |
|---|---|
| 1 | IR or DR |
| 6 | n − 1: the scan has n bits, 1 to 64 (an IR has 2 or more) |
| n | TDI, from the chip |
| n | TDO, from the device, which the test plays (an IR always answers 1, 0, then n − 2 open bits) |
| 1 | after the last bit: the scan ends, or first rests in the state Pause (16 did) |

sigrok read every bit both ways, and the state after every clock but the last: 1337 texts, and 1439 with the
judge's second data. All 16 states occur.

**The host sent** 8 bits for each scan (kind, n − 1, end or rest), its TDI bits in whole bytes, and 8 more to end
a scan that rests: 16 to 80 bits, 1560 in all, for 1274 clocks. It computed n − 1 and the packing; JTAG has no
checksum. **The chip made** TCK, all of TMS, the reset at the start and the gaps, and returned the TDO bits.

**Used:** 1 lane, 26 of 32 instructions, a 40 MHz clock with divider 2: TCK is 5 MHz. Divider 1 fails, because
the chip sees TDO 2 cycles late. TCK waits at 0 for data from the host; it can stop at 1 only if the host leaves
four answer words unread. Not connected: TRST (optional), SRST and RTCK (not in the standard).

**What the PASS does not show.** A resting scan may also go on with more bits, which the program needs for
registers over 64 bits. sigrok's decoder misreads that: it counts the clock from Exit2 back to Shift as a bit,
where TI's data sheet says "no shifting occurs". In attempt 1 all 18 such scans came out one bit too long per
return. I did not add those bits to expected.txt, since nobody sent them. Instead, a scan that rests always ends
in the recording: this one choice is fixed, not from the payload. The test `resume` does take it from the payload
(8 scans go on, up to 112 bits), but only my model of the device checks that.

**Attempts.** 1, FAIL: those scans, and three wrong guesses about how the decoder reports. It takes the device to
be in Run-Test/Idle before the first clock; it gives one text per scan, not per part; and that text starts one
clock later than I thought. 2, PASS: these corrected, and the program (23 instructions before) can end a resting
scan.

**Listener** (not counted): `listen.pio`, 2 lanes, 31 instructions, follows the states itself. From the recording,
at an eighth of the speed, it gives the host the same 32 scans; from a copy with one bit inverted, only that bit
differs. It also hears scans that go on, from a wave made up in the test.

**Opened outside this repository:** [TI's JTAG primer](https://www.ti.com/lit/an/ssya002c/ssya002c.pdf), chapters 3
and 5; [TI's SN74ABT18502 data sheet](https://www.ti.com/lit/ds/symlink/sn74abt18502.pdf), which describes every
state and edge; a summary of [Wikipedia's article](https://en.wikipedia.org/wiki/JTAG); the results of one web
search; `sigrok-cli --show -P jtag`; the session's `env.sh`. IEEE sells the standard, so I read it only as TI
restates it. I met no decoder source, sigrok test or PIO program for JTAG.

**What else went wrong.** My device model first accepted a TMS that changed just as TCK rose; a program broken on
purpose showed it. Now nine broken variants all fail the test. The sandbox refused `curl`; the web tool worked.

**What the documents should have said:**
- `formats.txt`: which clocks a text covers, and the state a decoder starts from. One decoded example with sample
  numbers would have saved attempt 1.
- `heldout/README.md`: what to do when a decoder misreads a legal signal.
- `prompt.md`: the "smallest complete unit" could also be one clock. I took the scan: TMS is framing (rule 5).
- `docs/isa.md`: an `OUT` does not wait for the next FIFO entry if the current one has too few bits left, so a
  field must not cross entries.
