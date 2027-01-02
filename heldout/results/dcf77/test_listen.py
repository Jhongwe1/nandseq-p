# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded DATA wire and hands the host the 32 telegrams that were sent.
From a copy in which one pulse has the other length it must hear the other bit, and from a copy in which one pulse
is missing, no telegram."""
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_dcf77 import DATA, SECOND, TELEGRAMS, taker, telegram  # noqa: E402

PROGRAM, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
EAR = 19                            # ui_in[3]


@cocotb.test()
async def listen(dut):
    take = taker(payload(RANDOMNESS, "dcf77", 8192))
    sent = [t[1:20] + t[21:] for t in (telegram(take) for _ in range(TELEGRAMS))]       # what the host sent: no M, no S
    samples = read_samples(OUT.parent / "samples.bin")

    h = await start(dut)
    await h.load(PROGRAM, clkdiv=1, execctrl=isa.execctrl(jmp_pin=EAR, wrap_top=0, wrap_bottom=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=EAR))
    await h.start()

    async def hear(recording):
        """The telegrams that the host gets: three words between two gaps are one."""
        playing = cocotb.start_soon(replay(dut, h, recording, {DATA: EAR}))
        telegrams, words, last = [], [], False
        while not last:
            last = playing.done()                                                       # then look once more
            await ClockCycles(dut.clk, SECOND)
            gap = await h.read_reg(isa.REG_IRQ) & 1                                     # before the words: they come first
            while (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
            if gap:
                await h.write_reg(isa.REG_IRQ, 1)
                if len(words) == 3:
                    telegrams.append([w >> 13 + i & 1 for w in words for i in range(19)])
                words = []
        return telegrams

    assert await hear(samples) == sent

    first = next(i for i, s in enumerate(samples) if s >> DATA & 1)                     # M of the lane's own telegram
    minute = samples[:first + 63 * SECOND]                                              # that one (3 s) and the first of the 32

    def second(n):
        return first + (3 + n) * SECOND

    other = minute[:]
    for i in range(second(5) + SECOND // 10, second(5) + SECOND // 5):                  # second 5: 0.1 s becomes 0.2 s, or back
        other[i] ^= 1 << DATA
    flipped = sent[0][:]
    flipped[5 - 1] ^= 1                                                                 # the first of the 57 bits is second 1
    assert await hear(other) == [flipped]

    lost = minute[:]
    for i in range(second(30), second(31)):
        lost[i] &= ~(1 << DATA)
    assert await hear(lost) == []
