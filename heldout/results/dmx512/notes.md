# DMX512: the chip as a lighting desk

**Verdict: PASS, at attempt 3 of 10.** sigrok's decoder read all 16 packets exactly as they were sent, and 16 more
with other data. The host sent only the message itself, so this is not a "pass with host coding".

**The protocol.** A lighting desk controls a whole stage over one cable that runs from device to device. It sends
a list of up to 512 numbers from 0 to 255, about 40 times a second, and each device knows its own places in the
list. One round of the list is a *packet*. The standard is ANSI E1.11, "DMX512-A". The line rests high.

| On the wire | Level | Time | Comes from |
|---|---|---|---|
| BREAK: a new packet begins | low | 176 µs | chip |
| mark after break | high | 16 µs | chip |
| *then 513 slots of one byte, each made of:* | | | |
| start bit | low | 4 µs | chip |
| 8 data bits, the lowest first | data | 32 µs | **host** |
| 2 stop bits and a short pause | high | 12.5 µs | chip |

The first slot, the START Code, says what the list means: 00h for lamp levels, other values for special uses.

## What the chip and the host did

The chip has four *lanes*, small processors that share 32 instructions. A *host* computer loads the program and
fills a lane's queue (FIFO). Here one lane runs [dmx512.pio](dmx512.pio).

- **Message:** a packet, START Code and 512 data slots, all from the trial's random data. The test uses the START
  Codes that anybody may send, 00h and F0h to F7h. The others are reserved, belong to a company, or prescribe the data.
- **The host sent** 513 × 8 = 4104 bits per packet, four bytes to a FIFO word, and computed nothing: DMX512 has no
  checksum. If it is late, the line waits high, which is allowed for up to a second. FIFO words run on from one
  packet to the next, so a host that stops must do so after a multiple of four packets.
- **Used:** lane 0, 18 of the 32 instructions, one pin (`uo_out[0]`), a 4 MHz clock with divider 2. The slow clock
  keeps the simulation short. At the full 40 MHz (divider 20) the test passes with 27 data slots per packet, but
  the judge has not seen that.
- **Timing:** sigrok accepts more than the standard does, so the test also compares every edge with the standard's
  timing diagram. All are right to the clock cycle. A real cable also needs an RS-485 driver.
- **The other direction** (not counted): [listen.pio](listen.pio), 5 instructions, heard the recording on
  `ui_in[3]`, and the host got the same 16 packets. From a damaged copy, it got exactly the damage.

## What went wrong

1. **Attempt 1** sent 24 data slots per packet after 175 µs of resting line, both legal. The decoder took the
   resting line for a BREAK and read the rest upside down. It also went on counting slots where a new packet began.
   Now the recording starts 45 µs before the first BREAK, and a packet has all 512 data slots.
2. **Attempt 2** sent slots without a pause, which every receiver must accept. The decoder missed start bits right
   after a stop bit. Now 4.5 µs of pause follow each slot. They also meet the draft's rule for START Codes other
   than 00h: such packets take 10 % longer than the shortest, or alternate with 00h packets.
3. The publisher's copy of the standard refuses automatic readers. I read two public drafts, and took the final
   limits (BREAK 92 µs, mark after break 12 µs, BREAK to BREAK 1204 µs) from pages that quote them.

I met nothing that the rules forbid. But I may remember the decoder from my training, so "it wants 512 slots" may
be more than a conclusion from attempt 1's output.

**What the documents of this repository should have said**

- `heldout/formats.txt`: one whole message as the decoder prints it, with sample numbers. Single examples show
  neither the order of the lines nor that this decoder counts to 512.
- `heldout/harness.py`: how much "idle line first" is too much for `record()`. Here, as much as a BREAK.
- `heldout/README.md`: the simulation runs about 10,000 clock cycles per second, so choose the chip's clock first.
- `docs/info.md`: a word that arrives while the host reads an empty FIFO is not lost. I found that in
  `src/nandseq_host_spi.v`.

## Opened outside this repository

Drafts of the standard, in part: [revision 5.2, 2002](https://d1.amobbs.com/bbs_upload782111/files_35/ourdev_602877JSN6QU.pdf)
and [revision 1.1a, 1999](https://www.mikrocontroller.net/attachment/4868/DMX_512.PDF). Final limits:
[erwinrol.com](https://www.erwinrol.com/page/articles/dmx512/), [Wikipedia](https://en.wikipedia.org/wiki/DMX512),
[opendmx.net](https://opendmx.net/index.php/DMX512-A). Without result:
[the publisher's copy](https://tsp.esta.org/tsp/documents/docs/ANSI-ESTA_E1-11_2008R2018.pdf) (refused),
[Scribd](https://www.scribd.com/document/696421932/ANSI-ESTA-E1-11-2008R2018) (no text). Also two web searches for
the standard, and the help text of the installed cocotb.
