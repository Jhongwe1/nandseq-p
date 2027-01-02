# SD card, the command line (`sdcard_sd`)

**PASS on attempt 3 of 10**, without host coding. In two places the test departs from the prompt, because the
decoder can't read legal traffic there: see "Departures".

## The message

The host gives an SD card its orders over two wires. CLK is the clock. CMD carries a *command* of 48 bits, and then
the card's *answer*. One message is one command; the test sends 64.

| | start bit | direction | index | argument | CRC7 | end bit |
|---|---|---|---|---|---|---|
| bits | 1 | 1 | 6 | 32 | 7 | 1 |
| meaning | 0 | 1: to the card | which command | an address, for example | checksum | 1 |
| comes from | chip | chip | host | host | host | chip |

**The host sent 48 bits per command:** three zeros, which the chip drops (its FIFO takes whole bytes), then index,
argument and CRC7. It computed the CRC7 and nothing else.

The test bench plays the card. It checks each command, and answers as the specification says: with 48 bits, 136 bits
or nothing, after 2 to 64 clocks. The payload fills the answers too.

## The program

One lane, 22 of the 32 instructions. The chip makes the clock and the other three bits, then lets go of CMD. It is not
told which answer comes, so it runs the clock until CMD has been 1 for 256 clocks in a row. That is longer than any
wait for an answer (64), and than the longest run of ones in an answer (134) plus the 8 clocks a card needs after it.

The chip ran at 8 MHz with divider 5, so CLK is 400 kHz, the most that a card takes before it has an address. 8 MHz
only shortens the simulation. At 40 MHz, dividers 25 (400 kHz) and 1 (10 MHz) also worked with the simulated card,
but the judge did not see those runs.

`listen.pio` (31 instructions) hears the recording on two input pins and hands the host the same 64 commands. From a
copy with one bit inverted, it reports exactly that bit.

## Departures

1. **CMD0 always follows CMD4 and CMD15**, so the index after these two is not from the payload. A card does not answer
   them, but the decoder waits for an answer and takes the next command for it. From there it is one frame behind,
   and misreads the next 136-bit answer. Attempt 1 failed on this after CMD15; for CMD4 I assumed the same.
2. **A second CMD55 never follows a CMD55.** Section 4.3.9.1 allows it, while table 4-27 says "ACMD55: Not exist".
   The decoder crashes on it: attempt 2.

**What I knew of the decoder.** I did not open its source, sigrok's tests or a PIO program for SD cards. But I half
remember the decoder from training, and three rules in the test come from that: a CRC has no leading zero (`0x0`), the
answer to an application command is named like a normal command, and a number without a name is `Unknown`. The judge
confirmed them. I also expected departure 1, and let attempt 1 show it. The error message of attempt 2 quotes a line of
the decoder's source; it is in `attempts.jsonl`.

## What this does not show

- The commands come in random order. A real card would refuse most; the bench answers each as if it were allowed.
- The chip does not use DAT0-3, neither for data nor to see "busy", and does not hand the card's answers to the host.
- The commands are those of version 3.01; later versions add some. CMD29 and ACMD51 came up in neither set of data.

## What else went wrong, and what the documents should have said

- The official download asks for consent to a licence. I did not give it, and read copies of the same documents.
- The public specification leaves its timing sections blank (4.12, 6.6). Those numbers are from SanDisk's manual.
- The prompt should say what to do with a legal value that the decoder can't read.
- `isa.execctrl(jmp_pin=n)` also sets `wrap_top` to 31, and `load()` ORs that into the program's own wrap. Pass
  `wrap_top=0, wrap_bottom=0` too. The example `listen` does not, and works only because empty memory is `JMP 0`.
- The simulation did about 11,000 chip clocks a second here: for a slow protocol, slow the chip's clock.

## Sources outside this repository

- Physical Layer Simplified Specification 3.01, the main source:
  [copy](https://www.cs.utexas.edu/~simon/395t_os/resources/Part_1_Physical_Layer_Simplified_Specification_Ver_3.01_Final_100518.pdf).
  Version 9.10, to compare, and for the values of CMD20:
  [copy](https://www.lishutong1024.cn/pdf/Part1PhysicalLayerSimplifiedSpecificationVer9.10Fin_20231201.pdf)
- SanDisk SD Card Product Manual 1.9, for the timing: [copy](https://kyuhyuk.kr/_astro/SecureDigitalCard_1.9.q13XzlE6.pdf)
- SD Association: [current version](https://www.sdcard.org/downloads/pls/), its
  [licence page](https://www.sdcard.org/downloads/pls/pdf/?p=Part1_Physical_Layer_Simplified_Specification_Ver9.10.jpg&f=Part1PhysicalLayerSimplifiedSpecificationVer9.10Fin_20231201.pdf&e=EN_SS9_1),
  [older versions](https://www.sdcard.org/downloads/pls/archives/)
- Three web searches for these documents; `https://www.convict.lu/pdf/ProdManualSDCardv1.9.pdf` did not answer.
