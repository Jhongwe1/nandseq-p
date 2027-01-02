# DCF77: one lane plays the German time signal

**PASS, at the first of ten attempts.** From the chip's pin, sigrok's decoder `dcf77` read the 32 telegrams that were
sent, with the drawn data and with other data: 1984 lines each time, all as expected, and no warning.

**The protocol.** DCF77 is a long-wave transmitter near Frankfurt that sets radio-controlled clocks. Every minute it
sends a *telegram*, the date and time of the next minute, at one bit a second. A second begins with a dip of the
carrier: 0.1 s for a 0, 0.2 s for a 1. Second 59 has no dip, so a clock knows that the next one is second 0. A receiver
turns this into a digital line, DATA, high during a dip. The chip makes that line, not the radio wave.

| Seconds | Content | Made by |
|---|---|---|
| 0 | M, always 0 | chip |
| 1-14 | weather and warnings | host |
| 15-19 | R: the transmitter needs service; A1, A2: a clock change or a leap second is near; Z1, Z2: summer or winter time | host |
| 20 | S, always 1 | chip |
| 21-35 | minute and its parity bit P1, hour and P2 | host |
| 36-58 | day, day of the week, month, year, and P3 for all four | host |
| 59 | no pulse: the gap | chip |

**The chip** has four small processors, called lanes, which run programs for Raspberry Pi's PIO and take data from a
host through a FIFO. One lane runs [dcf77.pio](dcf77.pio): each FIFO bit becomes one second of the signal, and the lane
adds M, S and the gap. A gap shows only between two pulses, so the lane first sends M, S and a gap that the host did not
ask for. The decoder reports these two pulses in none of the compared classes.

**The data** is random: 32 unrelated minutes, each with a real date (2000-2099) and its day of the week. R, A1, A2, Z1
and Z2 need not fit that date. [test_dcf77.py](test_dcf77.py) also checks that each of the 3780 edges is in the clock
cycle where the specification puts it.

**The other direction** works too: [listen.pio](listen.pio), one lane and 20 instructions, heard the recording and gave
the host the same 57 bits of all 32 telegrams. From a copy with one pulse of the other length it gave the other bit, and
from a copy with a pulse missing, no telegram.

## For the record

- **Message:** one telegram: one minute, 59 bits and the gap.
- **From the host, for each:** 57 bits (1824 in all), and nothing else while recording. It computed the three parity
  bits and packed the fields, in their order, into words.
- **Used:** 1 lane, 21 of 32 instructions, 640 lane ticks a second: a chip clock of 640 Hz with divider 1. A board at
  40 MHz needs divider 62500. That is too slow to simulate, but a short run with divider 5 (not kept) had every edge
  right.
- **Can't do:** the extra pulse in second 59 of a minute with a leap second.
- **Read:** [Recommendation ITU-R TF.583-5](https://itu.int/dms_pubrec/itu-r/rec/tf/R-REC-TF.583-5-200105-S!!PDF-E.pdf),
  figure 7, which the test follows, and its [supplement](https://www.itu.int/dms_pub/itu-r/oth/0a/08/R0A080000040001MSWE.doc)
  of March 2026, which also has Z1 = Z2, for zones that Germany does not use (not sent here); [Wikipedia](https://en.wikipedia.org/wiki/DCF77);
  for the level of DATA, a receiver [chip](https://embedded.fel.cvut.cz/sites/default/files/kurzy/lpe/radioclock_dcf77/docs/MAS6180B1.pdf)
  and its [module](https://embedded.fel.cvut.cz/sites/default/files/kurzy/lpe/radioclock_dcf77/docs/Module_EB6180B1COB77K5A1.pdf),
  and two [Meinberg](https://www.meinbergglobal.com/english/archive/ru226.htm) [receivers](https://www.meinbergglobal.com/english/archive/emp226.htm);
  the results of three web searches; `sigrok-cli --show`; `env.sh` next to this clone, which names the temporary folder.
- **Not read, not met:** the decoder's source, sigrok's tests, other results, a PIO program for DCF77. I may know the
  decoder from training: I believed that it looks for pulses 2 s apart, as the specification suggests anyway, and so
  kept the silence before the first pulse at 1 s.
- **Went wrong:** nothing in the program; its first simulation passed. But the [description](https://www.ptb.de/cms/en/ptb/fachabteilungen/abt4/fb-44/ag-442/dissemination-of-legal-time/dcf77/dcf77-time-code.html)
  by PTB, which runs DCF77, did not load, in English or German, nor its copy at web.archive.org.

**What the documents here should have said:**

1. `heldout/README.md`, rule 5: whether padding counts. 57 bits in two words of their own are 64 FIFO bits in 60 bit
   times, over the limit. So the telegrams follow each other without padding: 32 of them fill 57 words.
2. `heldout/README.md`: whether the chip may send something before the first message, for a receiver that must first
   find its place.
3. `heldout/formats.txt`: which samples an annotation covers, because the order of expected.txt depends on it. I took
   the help text's "Minute parity bit" to mean that bit alone, which was right.
4. `sw/nandseq/host.py`: `load_frames` ORs `execctrl` into the program's own, and `isa.execctrl()` has `wrap_top=31`, so
   without `wrap_top=0` the program wraps at 31. The example `listen` works only because unused words are `jmp 0`.
