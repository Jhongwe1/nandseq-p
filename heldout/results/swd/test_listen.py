# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded wires and hands the host every transfer. Not counted.

It must hand over the messages of test_swd.py and nothing for the connect sequence before them, and it must notice
when one bit of the recording is inverted.
"""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
import test_swd as sent  # noqa: E402  the same folder's test: its messages and its pins

HEARD = {sent.SWDIO: 19, sent.SWCLK: 20}            # a recorded pin: the input pin that hears it
BIT = 8 * sent.CLKDIV                               # samples


def first_start(samples):
    """Where the first request starts: SWDIO rises after more than 10 idle bits."""
    low = 0
    for i, sample in enumerate(samples):
        if sample >> sent.SWDIO & 1:
            if low > 10 * BIT:
                return i
            low = 0
        else:
            low += 1


def message(bits):
    """What the host makes of the chip's bits: (APnDP, RnW, A[3:2], ACK, data), after the parity checks."""
    ap, read, address, ack = bits & 1, bits >> 1 & 1, bits >> 2 & 3, bits >> 8 & 7
    assert sent.parity(bits & 15) == bits >> 4 & 1
    if ack != sent.OK:
        return ap, read, address, ack, None
    data = bits >> (11 if read else 12) & (1 << 33) - 1
    assert not sent.parity(data), "parity of the data"
    return ap, read, address, ack, data & 0xFFFFFFFF


@cocotb.test()
async def listen(dut):
    drawn = sent.Drawn()
    messages = [drawn.message((0, 1, 0))] + [drawn.message() for _ in range(sent.MESSAGES)]
    expected = [(m.ap, m.read, m.address, m.ack, m.data if m.ack == sent.OK else None) for m in messages]
    samples = read_samples(OUT.parent / "samples.bin")
    request = first_start(samples)
    bad = samples[:request + 60 * BIT]              # the connect sequence and the first message
    for i in range(request + 11 * BIT + BIT // 2 + 4, request + 12 * BIT + BIT // 2 + 4):       # RDATA[0]
        bad[i] ^= 1 << sent.SWDIO

    h = await start(dut)
    h.set_ui(HEARD[sent.SWDIO] - 16, 1)
    await h.load(asm.assemble_file(HERE / "listen.pio")[0],
                 execctrl=isa.execctrl(jmp_pin=HEARD[sent.SWDIO], wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=HEARD[sent.SWDIO]))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, HEARD))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                word = (await h.pop(1))[0]
                # bit 6 is Park, a 1: this is the first of two words. Else the word has 12 bits, at its top
                heard.append(word | await sent.pop(h) >> 19 << 32 if word >> 6 & 1 else word >> 20)
        return heard

    assert [message(bits) for bits in await hear(samples)] == expected
    bits, = await hear(bad)
    assert message(bits ^ 1 << 11) == expected[0], "only RDATA[0] is inverted"
