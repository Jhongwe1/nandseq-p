# Serial Wire Debug (`swd`): PASS, 1 attempt of 10

A debugger talks to an Arm chip over two wires: SWCLK, the debugger's clock, and SWDIO, which carries bits in both
directions. Here NANDseq-P is the debugger: a chip with four small processors ("lanes") that move pins and share 32
instructions. The test bench plays the chip under debug, the target.

**The message** reads or writes one 32-bit register of the target:

| Bits | What | SWDIO driven by | Value from |
|---|---|---|---|
| 1 | Start | chip | program |
| 4 + 1 | which register, read or write; their parity | chip | host |
| 2 | Stop, Park | chip | program |
| 1 | turnaround: the wire changes hands | nobody | |
| 3 | answer: OK, WAIT or FAULT | target | payload |
| 32 + 1 | only after OK: data; parity | chip (write), target (read) | host (write), payload (read) |
| 1 | turnaround: before the data of a write, else at the end | nobody | |

Before that the chip wakes the target up (50 or more high bits, 16 bits that switch it from JTAG to SWD, 50 or more
high bits) and reads its ID, as the specification demands. Then come 64 messages with random fields.

**The host** sent 5 bits for a read and 38 for a write, and computed only the parities. In the chip's input queue that
is 8 and 40 bits, together 1640 for 1901 bit times on two wires.

**The program** made everything else: clock, Start, Stop, Park, turnarounds, idle line, wake-up, and the decision
whether data follows the answer. It took 2 lanes, all 32 instructions (1 makes SWCLK) and a 40 MHz clock; SWCLK ran at
500 kHz. The wake-up has 17 instructions of its own and runs first; then the host loads the main program over it.
These are the 736 `other_bits` in host.json.

**`listen.pio`** (1 lane, 31 instructions) heard both recordings of the judge and handed over exactly their messages.
It noticed an inverted bit.

**Choices.** A register with named fields is filled field by field. Reserved bits stay 0, and so do three fields that
would change the messages after them: ORUNDETECT, TRNMODE, DPBANKSEL. In the ID, VERSION is 1 and MIN is 0. The target
has no memory: one register can read differently twice. The host sends a write's data before it knows the answer; after
WAIT or FAULT the chip drops them.

**Limits.** SWCLK never stops, so a write's data must be in the chip 9 bits after Start. This host manages that at
625 kHz, not at 714 kHz. Without a target the wire stays high, which the chip takes for OK: a write still sends its
data, and the host gets the answer 111. Not supported: data after WAIT or FAULT (ORUNDETECT), longer turnarounds, SWD
version 2.

**What went wrong.** The first program took the wire back an eighth of a bit early, with SWCLK still high. That was
harmless, but I saw it in the recording and added one step of delay before the first attempt. The first listener took
the turnaround after WAIT, high because of the pull-up, for a Start.

**What the documents should have said**

- `formats.txt`: the texts for reading debug port address 8 and for access port address 0xC. I guessed `RESEND`,
  `R APc` and `W APc`.
- `prompt.md`: what to do with reserved bits, and with fields that change later messages.
- `heldout/README.md`: whether the host may load a second program while recording.
- `sw/nandseq/host.py`: a load ORs `execctrl` into the program's wrap, and `isa.execctrl()` has `wrap_top=31`. So
  `execctrl=isa.execctrl(jmp_pin=...)`, as in the UART receiver's test, disables `.wrap`. Add `wrap_top=0`.

**Opened outside this repository**

- Arm Debug Interface Specification ADIv5.0 to ADIv5.2 (IHI 0031E), mostly chapters B2 and B4, found with one web
  search limited to Arm's sites: https://documentation-service.arm.com/static/5f900b1af86e16515cdc0642
  Claude Code's fetch agent downloaded it; I read it myself.
- `env.sh` beside the clone, which sets the temporary folder. Four text files lay there, probably from an earlier
  session (`adi.txt`, `b2.txt`, `b4a.txt`, `b4b.txt`). I saw their names and did not open them.

I met no decoder source, sigrok test, other result or PIO program for SWD.
