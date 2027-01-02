# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip is the charger, and hears the packets that test_qi.py recorded.

It must hear the same 16 packets. Then it hears a changed copy, in which
- the packets with an even number of bytes begin and end with the load off, as the specification draws them;
- one packet has two wrong bits, chosen so that its checksum is still right. Only the parity bits show the
  error, and the chip checks those: it must hear all packets but this one.
"""
from functools import reduce
from operator import xor
from pathlib import Path

import cocotb

from harness import OUT, read_samples, replay, start
from nandseq import asm, isa
from test_qi import CLKDIV, PIN, TICKS, message_size, packets, pause

EDGE, RX = asm.assemble_file(Path(__file__).with_name("listen.pio"))
WIRE = 19                                   # ui_in[3]
PINS = isa.pinctrl(set_count=0, in_base=WIRE)
BIT = TICKS * CLKDIV                        # samples in a bit; the recording has one a clock cycle
OVER = 0xFFFFFFFF


def received(words):
    """The host's part: a packet counts if it has the size that its header says, and the right checksum."""
    good, packet = [], []
    for word in words:
        if word != OVER:
            packet.append(word >> 22 & 0xFF)
            continue
        if packet and len(packet) == 2 + message_size(packet[0]) and reduce(xor, packet) == 0:
            good.append(bytes(packet))
        packet = []
    return good


def changed(samples, sent, wrong):
    """The copy. `wrong` is the number of the packet that gets two wrong bits: bit 3 of B0 and of the checksum."""
    copy = samples[:]

    def invert(first, last):                                    # moves nothing but the edges at both ends
        for i in range(first, last):
            copy[i] ^= 1 << PIN

    edges = [i for i in range(1, len(samples)) if (samples[i] ^ samples[i - 1]) >> PIN & 1]
    begins = [at for before, at in zip([0, *edges], edges) if at - before > 5 * BIT]
    assert len(begins) == len(sent)
    for number, (begin, packet) in enumerate(zip(begins, sent)):
        even = len(packet) % 2 == 0
        preamble = begin + BIT // 2 if even else begin          # an even one begins with "load on"
        if even:
            invert(begin, preamble + (11 + 11 * len(packet)) * BIT)
        if number == wrong:
            middle = preamble + (11 + 11 * 1 + 1 + 3) * BIT + BIT // 2      # preamble, header, start bit, bits 0-2
            invert(middle, middle + 11 * (len(packet) - 2) * BIT)
    return copy


@cocotb.test()
async def listen(dut):
    sent = packets()
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    await h.load(EDGE, lane=0, clkdiv=CLKDIV, pinctrl=PINS)
    await h.load(RX, lane=1, clkdiv=CLKDIV, pinctrl=PINS, offset=len(EDGE.words), entry="restart")
    await h.write_reg(isa.REG_NSCTRL, 1 << 1)                   # the WAIT timeout, for lane 1
    await h.start(0b11)

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {PIN: WIRE}))
        words = []
        while (waiting := (await h.status())["rx_not_empty"] & 2) or not playing.done():
            if waiting:
                words += await h.pop(1, lane=1)
            else:
                await pause(dut, 3)
        return received(words)

    assert await hear(samples) == sent
    assert await hear(changed(samples, sent, wrong=1)) == sent[:1] + sent[2:]
