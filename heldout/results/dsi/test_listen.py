# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""DSI, the other direction: the chip is a ballast, and hears the line that test_dsi.py recorded.

It must hand the host the same 32 values, also with the line played at the shortest and the longest bit time
of the specification (section 3.1: 10 % off). From a damaged copy it must drop the bad frames and no other
(section 4.3.1).
"""
from array import array
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_dsi import CLOCK_HZ, CYCLE_NS, FRAMES, HALF_BIT, LINE

DSI_RX = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
CLKDIV = CLOCK_HZ // 12000              # the program runs 10 ticks per half-bit
RX_PIN = 19                             # the lane pin that hears the line: ui_in[3]


def frames(samples):
    """The sample at which each frame starts: the first high, and the first one after each frame's 21 half-bits."""
    starts, at = [], 0
    while (rise := next((i for i in range(at, len(samples)) if samples[i] >> LINE & 1), None)) is not None:
        starts.append(rise)
        at = rise + 21 * HALF_BIT
    return starts


def stretched(samples, factor):
    """The same line with every bit time multiplied by `factor`."""
    return array("I", (samples[int(i / factor)] for i in range(int(len(samples) * factor))))


@cocotb.test()
async def listen(dut):
    data = payload(RANDOMNESS, "dsi", FRAMES)
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    # wrap_top=0: load() ORs this with the program's own wrap, and isa.execctrl() would put 31 there
    await h.load(DSI_RX, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=RX_PIN, wrap_top=0, wrap_bottom=0),
                 shiftctrl=isa.shiftctrl(in_shiftdir=0), pinctrl=isa.pinctrl(set_count=0, in_base=RX_PIN))
    await h.write_reg(isa.REG_NSCTRL, 1)                        # the WAIT timeout, for lane 0
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {LINE: RX_PIN}))
        words = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
            await Timer(4 * HALF_BIT * CYCLE_NS, "ns")          # the FIFO holds four frames of 28 half-bits
        return bytes(words)

    assert await hear(samples) == data
    for factor in (0.9, 1.1):
        assert await hear(stretched(samples, factor)) == data, f"bit time times {factor}"

    # one damaged copy of the first ten frames, and what must come out of it
    begin = frames(samples)
    assert len(begin) == FRAMES
    bad, expected = samples[:begin[10]], list(data[:10])

    def invert(start, count):
        for i in range(round(start), round(start + count)):
            bad[i] ^= 1 << LINE
    invert(begin[1] + 7 * HALF_BIT, 2 * HALF_BIT)               # both halves of D4: a good frame, another value
    expected[1] ^= 1 << 4
    invert(begin[2] + 8 * HALF_BIT, HALF_BIT)                   # one half of D4: no Manchester code
    invert(begin[4], HALF_BIT)                                  # no start bit
    invert(begin[5] + 17 * HALF_BIT, HALF_BIT)                  # the first stop bit is high
    invert(begin[7] + 20 * HALF_BIT, HALF_BIT)                  # the last one is
    invert(begin[9] - HALF_BIT, 0.3 * HALF_BIT)                 # a glitch just before a frame: nothing is lost
    for lost in (7, 5, 4, 2):
        del expected[lost]
    assert await hear(bad) == bytes(expected)
    assert await h.read_reg(isa.REG_FDEBUG) & 1 == 0, "RXSTALL: the FIFO was full"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0, "a reserved instruction ran"
