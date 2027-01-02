# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded wire, and hands the host the messages that were sent.
From a copy in which one pause is missing it hands over all but that frame, and sets its flag."""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_miller import BIT, FRAMES, LINE, PAUSE, crc_a, frame_bits

EAR = 19                    # ui_in[3]
PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]


@cocotb.test()
async def listen(dut):
    data = payload(RANDOMNESS, "miller", 2 * FRAMES)
    messages = [data[i:i + 2] + crc_a(data[i:i + 2]) for i in range(0, len(data), 2)]
    samples = read_samples(OUT.parent / "samples.bin")
    first = next(i for i, sample in enumerate(samples) if not sample >> LINE & 1)       # the first frame's start
    bad = samples[:first + 3 * 60 * BIT]                                                # three frames
    gone = first + BIT * frame_bits(messages[0]).index(1) + BIT // 2                    # the pause of its first 1
    for i in range(gone, gone + PAUSE):
        assert not bad[i] >> LINE & 1
        bad[i] |= 1 << LINE

    h = await start(dut)
    h.set_ui(EAR - 16, 1)
    await h.load(PROGRAM, clkdiv=BIT // 32, execctrl=isa.execctrl(jmp_pin=EAR, wrap_top=0),
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1, pull_thresh=32),
                 pinctrl=isa.pinctrl(set_count=0, in_base=EAR))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {LINE: EAR}))
        heard = []
        while True:
            over = playing.done()
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0].to_bytes(4, "little"))
            elif over:
                return heard

    assert await hear(samples) == messages
    assert await h.read_reg(isa.REG_IRQ) == 0
    assert await hear(bad) == messages[1:3]
    assert await h.read_reg(isa.REG_IRQ) == 1
