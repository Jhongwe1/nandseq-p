# FlexRay

**Verdict: PASS, at attempt 2 of 10**, in a simulation of the chip. The host sends only the fields of each frame and
the chip makes the rest of the signal, so this is not "pass with host coding".

FlexRay is a 10 Mbit/s bus between the control units of a car. NANDseq-P is a chip with four small processors, called
lanes, that share room for 32 instructions and switch pins at exact clock cycles. A host, for example a
microcontroller, loads the program over SPI and then sends the data.

## The message

One message is one frame. The test sends 32, filled from the public random number:

- **header**, 5 bytes: five flags, frame ID, payload length L, a checksum (CRC), cycle counter
- **payload**, 2 · L bytes, with L from 0 to 127
- **trailer**, 3 bytes: a CRC over all of that

On the wire (0 is LOW, 1 is HIGH):

    00000000 1   10 byte  10 byte ... 10 byte     01    01                    1111111111111111
    start        before every byte, a time mark   end   dynamic frames only   pause, 16 bits or more

The frame ID is also a time slot. Low IDs are *static* slots, whose frames all have the same length; the others are
*dynamic*, with any length and a second end mark. The last static ID is a setting of the network, not a field: I chose
31. That gave 22 static frames with L = 62 and 10 dynamic ones with L from 11 to 118.

## Who did what

- **Host sent:** 64 + 16 · L bits a frame, here 240 to 1,952, and 16 zero bits more if L is odd, to fill the last
  32-bit word. In all 35,104 bits, for 44,112 bit times on the wire.
- **Host computed:** both CRCs. It also watched the chip's TxEN pin, to know when the next words fit.
- **Chip made:** all marks, pauses and bit timing, and TxEN, which switches a bus driver on. It reads in the header
  how long the frame is and of which kind.
- **Used:** one lane, 30 of the 32 instructions, a 40 MHz clock, 4 cycles a bit: FlexRay's full 10 Mbit/s.

The other direction (not counted) works too: `listen.pio`, one lane and 13 instructions, hears the recording and gives
the host the same 32 frames. The test plays it at a quarter of the speed, because SPI reads are slow. On the
repository's Python model the program also keeps up at full speed.

## Limits

- The frames are valid one by one, but are not a real network's schedule: there is no clock synchronisation, startup
  or wakeup, and the second end mark always has its shortest length.
- During a frame the chip needs a new word every 160 cycles. If the host is late, a HIGH bit gets too long.
- After reset both pins are LOW, which tells a bus driver to send. Keep it off until the host has set them.

## What went wrong

1. **Attempt 1: the signal was right, my expected list was not.** I had guessed which bits the decoder marks and how
   it writes hex digits. The judge's printout showed both, and I corrected those rules. The values still come only
   from the random number, and the judge's second run, with other data, passed too.
2. **My first choice for the last static ID was 1023.** So many slots don't fit FlexRay's longest cycle, 16 ms; 31 do.
   The choice decides which random IDs are allowed, so attempt 2 sent other frames than attempt 1.
3. The assembler left a `__pycache__` in `sw/nandseq/`, outside my folder. I removed it.

## What the documents here should have said

- `heldout/formats.txt`: which bits get a mark (not the eight LOW ones at the start, then all up to the 11th of the
  pause); that the second end mark counts as three bits, not two; that data bytes have lowercase hex digits, and CRCs
  uppercase ones without leading zeros. This cost attempt 1.
- `docs/info.md`: how to feed a lane at full speed. At the fastest SPI clock (in a test: `SPI_HALF = 2`) four words
  take 586 cycles and last 640. That is too short to ask how full the chip's buffer is, so a pin has to tell.
- It also says that this clock is "at most clk/4", but `src/nandseq_host_spi.v` says "below". Exactly clk/4 worked.
- `isa.execctrl()` moves the end of the program's loop to instruction 31, unless you pass `wrap_top=0`.

## Opened outside this repository

- FlexRay Protocol Specification 2.1 Rev. A (section 3.2, chapter 4, parts of 5, 8 and the appendices A and B):
  <https://www.plus.ac.at/wp-content/uploads/2021/02/FlexRayCommunicationSystem.pdf>
- two web searches, which led to it; I opened no other result
- the output of `sigrok-cli --show -P flexray`, and two files of this session: `env.sh` (folder names) and its log

I met no decoder source, no sigrok test, no other result and no PIO program for FlexRay.
