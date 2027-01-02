# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded CEC line and hands the host every block. They must be
the blocks that test_cec.py sent, and not from a copy with one bit inverted."""
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from messages import EVERYBODY, Fields, message
from nandseq import asm, isa
from test_cec import CEC, CLKDIV, CLOCK_HZ, MESSAGES

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]


def words(m):
    """A message as the listener reports it: information bits, EOM and ACK of each block, the first one marked."""
    everybody = m.blocks[0] & 15 == EVERYBODY
    for i, b in enumerate(m.sent):
        ack = (i != m.refused) == everybody                   # a broadcast is accepted with a 1, all else with a 0
        yield (0xFFFFFC00 if i == 0 else 0) | b << 2 | (i == len(m.blocks) - 1) << 1 | ack


@cocotb.test()
async def listen(dut):
    fields = Fields(payload(RANDOMNESS, "cec", 1 << 16))
    sent = [list(words(message(fields))) for _ in range(MESSAGES)]
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=CEC, wrap_top=0),
                 shiftctrl=isa.shiftctrl(in_shiftdir=0), pinctrl=isa.pinctrl(set_count=0, in_base=CEC))
    await h.write_reg(isa.REG_NSCTRL, 1)                      # WAIT gives up when X has run out
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {CEC: CEC}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
            else:
                await ClockCycles(dut.clk, 5 * CLOCK_HZ // 1000)        # 5 ms; a block takes 24
        return heard

    assert await hear(samples) == [word for blocks in sent for word in blocks]

    levels = bytes(s >> CEC & 1 for s in samples)
    falls = [i for i in range(1, len(levels)) if levels[i - 1] > levels[i]]
    bad = samples[:falls[1 + 10 * len(sent[0])]]              # the first frame, up to the next start bit
    for i in range(falls[1] + 6 * CLOCK_HZ // 10_000, falls[1] + 15 * CLOCK_HZ // 10_000):
        bad[i] ^= 1 << CEC                                    # its first bit: low for 0.6 ms, not 1.5, or the reverse
    assert await hear(bad) == [sent[0][0] ^ 1 << 9, *sent[0][1:]]
