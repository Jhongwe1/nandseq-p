# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: one lane hears the recorded DATA wire on an input pin, and the host gets back the words that it
gave to ir_rc5. In a copy with one bit inverted it must hear that bit inverted, and the next message as before."""
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
import test_ir_rc5 as sender  # noqa: E402

LISTEN = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
EAR = 19                                # lane pin: ui_in[3]


@cocotb.test()
async def listen(dut):
    sent = [control << 11 | system << 6 | command for control, system, command in sender.messages()]
    samples = read_samples(OUT.parent / "samples.bin")
    first = next(i for i, sample in enumerate(samples) if sample >> sender.DATA & 1) - sender.HALF
    bad = samples[:first + 2 * sender.REPEAT]               # two messages, with the last bit of the first one inverted
    for i in range(first + 13 * sender.BIT, first + 14 * sender.BIT):
        bad[i] ^= 1 << sender.DATA

    h = await start(dut)
    await h.load(LISTEN, clkdiv=sender.RC5_DIV, pinctrl=isa.pinctrl(set_count=0, in_base=EAR))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {sender.DATA: EAR}))
        heard = []
        while not playing.done():
            await ClockCycles(dut.clk, sender.BIT)
            while (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return heard

    assert await hear(samples) == sent
    assert await hear(bad) == [sent[0] ^ 1, sent[1]]
    assert await h.read_reg(isa.REG_FDEBUG) & 1 == 0, "a word was lost"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
