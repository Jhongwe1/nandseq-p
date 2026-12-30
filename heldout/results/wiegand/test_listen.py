# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction (not counted): listen.pio hears the two recorded wires and hands the host the messages.

It must hear exactly what was sent. From a damaged copy it must hear the damage, and only that: a bit inverted in
the first message, a pulse missing in the second, the third as it was sent.
"""
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # first: it puts sw/ on the path
from nandseq import asm, isa
from test_wiegand import BITS, CLK_HZ, DATA0, DATA1, MESSAGES, MS, messages

HERE = Path(__file__).resolve().parent
BOTH = 1 << DATA0 | 1 << DATA1
MARKER = 1 << BITS                                              # what listen.pio puts in front of 26 bits


def pulses(samples):
    """The recording's low pulses: [(first sample, sample after the last)]."""
    edges = [i for i in range(1, len(samples)) if (samples[i] ^ samples[i - 1]) & BOTH]
    return list(zip(edges[::2], edges[1::2]))


@cocotb.test()
async def listen(dut):
    sent = messages(payload(RANDOMNESS, "wiegand", 4 * MESSAGES), MESSAGES)
    samples = read_samples(OUT.parent / "samples.bin")          # one a clock cycle, so replay needs no other clock
    h = await start(dut, clk_ns=10**9 // CLK_HZ)
    await h.load(asm.assemble_file(HERE / "listen.pio")[0], clkdiv=1,
                 execctrl=isa.execctrl(jmp_pin=DATA1, wrap_top=0, wrap_bottom=0),
                 shiftctrl=isa.shiftctrl(in_shiftdir=0, in_count=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=DATA0))
    await h.push32([25 * MS // 4])                              # 25 ms of silence end a message
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {DATA0: DATA0, DATA1: DATA1}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
            else:
                await ClockCycles(dut.clk, MS)
        return heard

    at = pulses(samples)
    bad = samples[:at[3 * BITS][0]]                             # three messages, and the silence after each
    for i in range(*at[0]):
        bad[i] ^= BOTH                                          # the first bit on the other wire
    for i in range(*at[2 * BITS - 1]):
        bad[i] |= BOTH                                          # the last pulse of the second message gone
    assert await hear(bad) == [MARKER | sent[0] ^ 1 << BITS - 1, (MARKER | sent[1]) >> 1, MARKER | sent[2]]
    assert await hear(samples) == [MARKER | message for message in sent]
    assert not await h.read_reg(isa.REG_FDEBUG) & 1, "a message waited for the host (RXSTALL)"
