# usb_signalling: USB low-speed packets

**Verdict: PASS, on the first of ten attempts**, without host coding: the host sent only the packets' own bits.
sigrok's decoder said exactly the 2446 things that the test had computed from the data (2347 with the other data).

**The protocol.** USB at low speed (keyboards, mice) sends 1.5 Mbit/s on two wires, D+ and D-. When nobody sends,
a resistor in the device holds D- high: that is state J, and its reverse is K. A 0 is sent as a change between J
and K, a 1 as no change. After six 1s in a row the sender puts in an extra 0, a "stuffed" bit, so that the
receiver never waits too long for a change. A packet is:

1. SYNC, the bits 00000001, from which the receiver takes the bit timing;
2. PID, the packet's type: 4 bits, then the same 4 bits inverted;
3. for a token (OUT, IN, SETUP) a 7-bit address, a 4-bit endpoint and a 5-bit CRC; for data (DATA0, DATA1) 0 to
   8 bytes and a 16-bit CRC; for a handshake (ACK, NAK, STALL) nothing;
4. the end of packet: both wires low (SE0) for two bits, then J for one.

**The message** is one packet. The test sends 64: 24 tokens, 15 data packets and 25 handshakes, with 6 stuffed bits.
The payload gives, in wire order, the type (4 bits; types that low speed does not have are skipped), then address
and endpoint, or the number of data bytes (4 bits; above 8 is skipped) and the bytes.

**The host sent** PID, fields and CRC, one byte per FIFO entry: 8 bits for a handshake, 24 for a token, 24 + 8n for
n data bytes, 1672 bits in all. It computed the inverted half of the PID and the CRCs. It sends no length and no end
mark: when a byte has gone out and the FIFO is empty, the packet is over. So it may not pause inside a packet, and
before the next one it waits until the lane is idle (it reads the lane's program counter).

**The chip did** the rest: SYNC, the coding into J and K, stuffed bits, end of packet, at least two bits of J
between packets, and taking and releasing the bus. It used one of its four lanes (small processors that run
Raspberry Pi's PIO instructions) and 17 of the 32 instructions; D+ is `uio[0]`, D- is `uio[1]`. The other device
only listens, so the test bench plays its resistor and nothing more.

**Clock:** 18 MHz, 12 cycles a bit. A byte then takes 96 cycles on the wire, and the test's host needs the same 96 to
send one, so even the longest low-speed packet, 11 bytes, runs through the 4-entry FIFO.

**Checked apart, in scratch files that are not kept:** a receiver of my own, written from the specification, read
the 64 packets back from the recording before the attempt. The drawn data has no stuffed bit right before an end of
packet; 24 packets that have one were right too.

**Not sent:** full speed (12 Mbit/s is 3 cycles a bit at 36 MHz, and this program needs at least 5), a bus reset and
the keep-alive. The decoder knows these too.

**The other direction** (not counted): `listen.pio`, one lane, 27 instructions, hears the recording four times slower
than a 36 MHz chip would hear a real bus, because the host needs about 800 cycles to fetch a byte. The host gets
all 64 packets, and from a copy with one bit inverted on the wires a different first packet, as it must. In scratch
runs it also heard a sender 1.5 % too fast or too slow, the most that low speed allows; at 4 % too slow it failed.

**What went wrong, and what the documents should have said**

- The assembler refused the labels `next` and `zero`, which are words of the PIO language. `docs/isa.md` should list
  the words that can't be labels.
- The speed of the test's host decides the clock and the use of the FIFO: 96 cycles to push a byte, about 590 to read
  a word. Only a constant in `test/test.py` tells; `harness.py` should.
- `prompt.md` says how to draw a field, but not a length that the specification leaves open. I drew it like a field.
- `formats.txt` has no sample numbers, so it does not show which annotations overlap. That an end of packet reads SE0,
  EOP, SE0 was my guess from the specification. It was right.

**Opened outside this repository:** the USB 2.0 specification, chapters 7 and 8 and section 11.8.4
(https://www.pjrc.com/tmp/usb20.pdf, found with two web searches); the output of `sigrok-cli --show -P usb_signalling`;
`env.sh` of this session, which only sets the temporary folder. I met no decoder source, no sigrok test and no PIO
program for USB.
