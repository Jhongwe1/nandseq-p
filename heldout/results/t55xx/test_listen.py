# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the field that the judge's attempt recorded, and must give the host every
command that was sent, bit for bit. Two changed copies of the first command follow: with one 0 as long as a 1 it
must hear a 1 there, and from a reader with a clock 1 % fast the same command."""
from array import array
from pathlib import Path

import cocotb

from harness import OUT, read_samples, replay, start
from nandseq import asm, isa

COIL, WIRE = 9, 19                      # lane pins: the recorded one, and ui_in[3], which hears it
FC = 2                                  # samples in a field clock


def field_back(samples):
    """Where the field comes back: the first 1 after every gap. Number k is where bit k begins."""
    quiet, back = 0, []
    for i, sample in enumerate(samples):
        if not sample >> COIL & 1:
            quiet += 1
            continue
        if quiet > 4 * FC:
            back.append(i)
        quiet = 0
    return back


@cocotb.test()
async def listen(dut):
    samples = read_samples(OUT.parent / "samples.bin")
    said = [line.split("\t") for line in (OUT.parent / "expected.txt").read_text().splitlines()]
    sent = "".join({"bit_value": text, "write_mode_exit": "\n"}.get(c, "") for c, text in said).split()
    assert len(sent) == 24

    h = await start(dut)
    [program] = asm.assemble_file(Path(__file__).with_name("listen.pio"))
    await h.load(program, clkdiv=FC // 2, pinctrl=isa.pinctrl(in_base=WIRE))
    await h.write_reg(isa.REG_NSCTRL, 1)

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {COIL: WIRE}))
        await h.write_reg(isa.REG_CTRL, isa.ctrl(enable=1, restart=1))      # by now the field is on
        commands, bits = [], ""
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                word = f"{(await h.pop(1))[0]:b}"[1:]                       # without the mark
                bits += word
                if len(word) < 31:
                    commands.append(bits)
                    bits = ""
        assert await h.read_reg(isa.REG_FDEBUG) == 0, "the lane had to wait for the host"
        return commands

    assert await hear(samples) == sent

    back = field_back(samples)
    first = samples[:back[len(sent[0])] + 500 * FC]
    k = sent[0].index("0")
    longer = first[:back[k]] + first[back[k]:back[k] + FC] * 32 + first[back[k]:]
    assert await hear(longer) == [sent[0][:k] + "1" + sent[0][k + 1:]]
    fast = array("I", (sample for i, sample in enumerate(first) if i % 100))
    assert await hear(fast) == [sent[0]]
