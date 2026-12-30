# aud: a branch trace

**PASS on attempt 2 of 10**, with both sets of data. The chip does the whole protocol; the host sends only addresses.

## The protocol

The Advanced User Debugger (AUD) is a unit in some Renesas (once Hitachi) SuperH microcontrollers. In *branch trace*
mode it tells a debugger where the running program jumps to. The microcontroller drives all six wires: a clock that
never stops (AUDCK), AUDSYNC, and four data wires (AUDATA3-0). **The message is one branch:**

| AUDCK periods | AUDSYNC | AUDATA3-0 | |
|---|---|---|---|
| 1 or more | 1 | `0011` | idle |
| 1 | 1 | `10xx` | a branch. xx = 0, 1, 2, 3: the low 4, 8, 16 or 32 bits of its address follow |
| 1, 2, 4 or 8 | 0 | address | 4 bits at a time, the lowest first |

The unit compares each address with the one before it (the first with 0) and takes the smallest xx that leaves no
changed bit out.

## What was sent

32 branches. The payload gives, in the order of the wire, xx (1 byte) and then the 4, 8, 16 or 32 address bits (1, 1,
2 or 4 bytes); the bits above them stay. Two kinds of values are not allowed, and were skipped: odd addresses, because
instructions are fetched from even ones only (manual, table 6.6), and addresses for which a smaller xx would do.

**The host sent 32 bits per branch**, the whole address, and computed nothing: the chip finds xx. That is 1,024 bits
in all, and nothing else during the recording.

## How the chip does it

**One lane, 31 instructions, a 40 MHz clock, divider 1.** To find xx, the program puts the low 4, then 8, then 16 bits
of the new address into the old one, and asks each time if that is the new address. An instruction lasts one cycle,
half an AUDCK period, and every path has an even number of them. So AUDCK runs on while the lane compares or waits.

| | Chip | Manual (tables 27.7 and 27.17) |
|---|---|---|
| AUDCK period, and how much of it is high | 50 ns, 50 % | 50 to 100 ns, 40 to 60 % |
| from AUDCK rising to a change of AUDATA or AUDSYNC | 25 ns | 0 to 40 ns |

sigrok prints only the address. So `Debugger` in test_aud.py, written from the manual, listens too and checks xx, the
idle level and the clock; it rejected six programs that I broke on purpose. On the model (`sw/nandseq/iss.py`), 18,000
more random branches came out right.

An SH7058 cuts an address short if the next branch comes too early (figure 20.3); here that branch waits in the FIFO.
It sends `10xx` 1.5 to 2 AUDCK periods after the jump; here it takes 5 to 9.5 from the host's word. Its inputs AUDRST
(reset) and AUDMD (mode) are not here: the host starts the lane.

## The other direction (not counted)

`listen.pio` (one lane, 14 instructions) works. It heard the recording at a third of its speed and gave the host all 32
addresses; from a copy with one bit inverted, it gave exactly that bit wrong. It needs 5 cycles per AUDCK period, 8 MHz
at most with a 40 MHz clock, so a real SH7058 (10 to 20 MHz) is too fast for it.

## What went wrong, and what the documents should have said

- **Attempt 1 failed on upper and lower case**: I expected `0x611850f6`, sigrok says `0x611850F6`. All 32 addresses were
  right, and aud.pio has not changed since. The only example in formats.txt, `0x00000104`, has no letter in it.
- **The rule for the data does not cover a field that follows from the others**, like xx. With random addresses alone,
  xx would be 3 in 65,535 of 65,536 branches. I drew xx first, so that all four forms occur: 9, 4, 9 and 10 times
  (other data: 9, 3, 12, 8).
- `isa.execctrl(jmp_pin=...)` also sets `wrap_top` to 31, and `load_frames` ORs that over the program's own `.wrap`.
  One has to pass `wrap_top=0`. I saw it in time; no document says it.
- I named a label `next`, which is a keyword. The assembler only says "expected a value".

## Opened outside this repository

- [SH7058 hardware manual](https://www.renesas.com/en/document/mah/sh-2e-sh7058-f-ztat-tm-hardware-manual), Renesas,
  REJ09B0046-0300H: section 20 (the AUD), tables 5.3, 6.6, 27.7, 27.17 and B.3, figures 20.2, 20.3 and 27.26.
- The result lists of two web searches for it, without sigrok.org, GitHub and GitLab; nothing else from them.
- `sigrok-cli --version` and `--show -P aud`, the session's `env.sh`, and my own scratch files.

I did not meet the decoder's source, sigrok's tests or a PIO program for AUD.
