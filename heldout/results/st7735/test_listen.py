# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio on lane 0 hears the wires that test_st7735.py recorded, at an eighth of the speed because
the host reads slowly, and hands the host the same messages. And from a damaged copy, what the datasheet says."""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_st7735 import CSX, DCX, SCL, SDA, messages  # noqa: E402

PROGRAM, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
HEARS = {SCL: 0, SDA: 1, DCX: 2, CSX: 3}                        # recorded pin: the pin that hears it, uio[0] to uio[3]


def damage(samples):
    """The first ten packets, with faults in three of them."""
    def edges(wire, level):
        return [i for i in range(1, len(samples)) if samples[i - 1] >> wire & 1 != samples[i] >> wire & 1 == level]

    fall, select, release = edges(SCL, 0), edges(CSX, 0), edges(CSX, 1)
    bad = samples[:select[10]]
    for wire, first, end in ((SDA, select[0], fall[0]),         # packet 0: its first bit, D7, is inverted
                             (DCX, select[1], fall[8 + 6]),     # packet 1: D/CX is wrong up to the seventh bit
                             (CSX, fall[16 + 4], release[2])):  # packet 2: CSX rises after the fifth bit, SCL goes on
        for i in range(first, end):
            bad[i] ^= 1 << wire
    return bad


@cocotb.test()
async def listen(dut):
    samples, sent = read_samples(OUT.parent / "samples.bin"), messages()
    h = await start(dut)
    await h.load(PROGRAM, execctrl=isa.execctrl(jmp_pin=HEARS[CSX], wrap_top=0), shiftctrl=isa.shiftctrl(in_shiftdir=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=HEARS[SCL]))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, HEARS, hold=8))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                word, = await h.pop(1)
                heard.append((word & 1, word >> 1))
        return heard

    assert await hear(samples) == sent
    (dcx, byte), second, _, *more = sent[:10]
    assert await hear(damage(samples)) == [(dcx, byte ^ 0x80), second, *more]
    assert await h.read_reg(isa.REG_FDEBUG) & 1 == 0, "RXSTALL: the host was too slow"
