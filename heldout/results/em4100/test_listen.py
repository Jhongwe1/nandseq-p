# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded line and hands the host the 54 bits of every message.

The listener gets every 4th sample: a chip on a 250 kHz clock, next to the tag on its 1 MHz. The recording starts in
the middle of the first bit, so the bench plays the half before it. Not counted in the trial.
"""
from array import array
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_em4100 import BIT, LINE, MESSAGES, fields, words

EAR = 19                                # ui_in[3]
STEP = 4
LISTEN = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]


@cocotb.test()
async def listen(dut):
    data = payload(RANDOMNESS, "em4100", 5 * MESSAGES)
    sent = [w >> 5 for i in range(0, len(data), 5) for w in words(fields(data[i:i + 5]))]
    samples = array("I", [1 << LINE]) * (BIT // 2) + read_samples(OUT.parent / "samples.bin")
    bad = samples[:]
    for i in range(9 * BIT, 10 * BIT):                          # the first data bit of the first message, inverted
        bad[i] ^= 1 << LINE
    h = await start(dut)
    await h.load(LISTEN, clkdiv=BIT // STEP // 32, execctrl=isa.execctrl(jmp_pin=EAR, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=EAR))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording[::STEP], {LINE: EAR}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return heard

    assert await hear(samples) == sent
    assert await hear(bad) == [sent[0] ^ 1 << 26] + sent[1:]    # the host sees it by the parity of the row
