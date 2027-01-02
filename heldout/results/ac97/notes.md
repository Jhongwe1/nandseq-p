# AC'97 on NANDseq-P

**Verdict: PASS, on attempt 2 of 10.** The host sent only the fields of each message, so this is not "pass with
host coding". Attempt 1 failed because my list of expected values had its hexadecimal letters in upper case. The
chip's signals were the same both times.

## The protocol and the message

AC'97 connects a PC's sound controller to the codec, the chip that turns numbers into sound and back. Here NANDseq-P
is the controller, and the test bench plays the codec. The wires are a clock (BIT_CLK), SYNC, RESET# and one data
wire each way. Data goes in frames of 256 bits: a 16-bit tag, then 12 slots of 20 bits. The tag says which slots are
in use, and everything else is 0. Slots 1 and 2 are a command: read or write a register of a codec. Slots 3 to 12
hold one sound sample each.

A message is one frame to the codec. The test sends 24, back to back, and draws every field that the specification
leaves open: 12 messages command the main codec, 8 another one, 4 none, and each has 1 to 8 samples. It never draws
an odd register number, which is reserved, or the bit that stops the link (PR4 in register 26h).

## What the host sent for each message

| Bits | Field | When |
|---|---|---|
| 15 | the tag without its reserved bit: "valid frame", 12 slot flags, codec ID | always |
| 8 | read or write, register number | the tag announces a command |
| 16 | register data | the command is a write |
| 20 | sample | for each of slots 3-12 in use |

That is 43 to 183 bits, 2964 for all 24. Each message starts in a new 32-bit FIFO word, so the FIFO took 3328 bits,
0.54 per bit time. The host packed these bits and computed nothing: AC'97 has no checksum, and the chip finds out
which fields follow, where they belong and what to fill with 0s. Before the start, the host set a constant (X = 255,
by three forced instructions). Before the first message, it waited for the codec's "ready".

## What the chip did

It used all four lanes (small processors that share 32 instructions), 31 instructions and a clock of 39.3216 MHz.

| Lane | Instructions | Job |
|---|---|---|
| `wire` | 7 | BIT_CLK and the data: the host's next bit while the pin GATE is 1, otherwise a 0 |
| `frame` | 12 | SYNC, and GATE for the tag and for slots 3-12 |
| `command` | 10 | RESET#, and GATE for slots 1 and 2 |
| `ready` | 2 | hands the host the codec's tag |

`frame` and `command` learn what is in a frame by reading the tag back from the chip's own data pin.

Limits: BIT_CLK runs at a tenth of its real 12.288 MHz, with 32 clock cycles per bit. 16 are enough (simulated, with
short messages), but the real speed leaves 3, and on paper I found no program for that. The controller supplies
BIT_CLK, as section 3.2 of the specification allows, but usually the codec does. GATE takes an extra output pin.
Nobody answers the commands for other codecs.

**The other direction** (not counted): `listen.pio`, 23 instructions, hears the recording at half speed, with a lane
on each data wire. The host got all 24 messages back the same, and the codec's 26 frames that aren't empty. From a
copy with one bit inverted, it got exactly that bit wrong.

## What went wrong, and what the documents should have said

- `formats.txt` shows `0000` and `9800`. An example with a letter would have saved attempt 1.
- `isa.execctrl(jmp_pin=...)` also sets wrap_top to 31, and `load()` ORs that into the program's own `.wrap`. Without
  `wrap_top=0` the program runs past its end. I saw that in the code; no document says it.
- No document says how to start lanes with different clock dividers in step: with divider n, the first tick comes n
  cycles after the start. My start makes the first BIT_CLK pulse, during reset, 14 cycles long instead of 16. A check
  in my test was too strict for that, and another one was wrong. Each cost a simulation.
- `push` and `next` can't be labels. The assembler only says "expected a value".

## Opened outside this repository

Read: [AC '97 Component Specification, revision 2.3](https://hands.com/~lkcl/ac97_r23.pdf), the
[datasheet of a codec, LM4550](https://web.mit.edu/6.111/www/f2017/handouts/labs/LM4550.pdf), the output of
`sigrok-cli --show`, and my own session's log for this list. No document came from these links:
<https://projects.osmocom.org/attachments/download/4736/ac97_r23.pdf>,
<https://sunsite.icm.edu.pl/Linux/alsa/manuals/intel/ac97r22.pdf>, `ac97r21.pdf` next to it,
<https://ftp.icm.edu.pl/Linux/alsa/manuals/intel/ac97r22.pdf>,
<http://download.intel.com/support/motherboards/desktop/sb/ac97_r23.pdf>, two copies of that on web.archive.org,
<https://course.ece.cmu.edu/~ece545/F16/resources/ac97_r23.pdf>,
<https://www-inst.cs.berkeley.edu/~cs150/Documents/ac97_r23.pdf>, the same on inst.eecs.berkeley.edu,
<https://fiona.dmcs.pl/~cmaj/FPGA/Atlys%20Spartan%206/AC97/ac97_r23.pdf>.

Eight web searches also listed sigrok's wiki page on this decoder and some AC'97 drivers (Linux, QEMU). I opened none
of them, and met no decoder source, sigrok test or PIO program for AC'97.
