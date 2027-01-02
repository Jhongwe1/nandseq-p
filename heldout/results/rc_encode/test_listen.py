# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded wire, and hands the host the 16 words that test_rc_encode.py
sent. From a copy with one pulse changed, in one of a frame's four code words, it must not hand over that frame."""
from pathlib import Path

import cocotb

from harness import OUT, read_samples, replay, start
from nandseq import asm, isa
from test_rc_encode import ALPHA, DOUT, FRAME, FRAMES, PINS, pin_states

PT2262_RX = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
WIRE = 19                                                        # lane pin 19 is ui_in[3]


@cocotb.test()
async def listen(dut):
    states = pin_states(FRAMES * PINS)
    words = [sum(s << (30 - 2 * i) for i, s in enumerate(states[k:k + PINS])) for k in range(0, len(states), PINS)]
    samples = read_samples(OUT.parent / "samples.bin")

    h = await start(dut)
    await h.load(PT2262_RX, clkdiv=ALPHA // 2, execctrl=isa.execctrl(jmp_pin=WIRE, wrap_top=0, wrap_bottom=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=WIRE), entry="start")
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {DOUT: WIRE}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return heard

    assert await hear(samples) == words

    # the first two frames again, now with the first pulse of the second code word changed: short <-> long
    first = next(i for i, s in enumerate(samples) if s >> DOUT & 1)
    bad = samples[:first + 2 * FRAME * ALPHA - ALPHA]
    pulse = first + FRAME // 4 * ALPHA
    for i in range(pulse + 4 * ALPHA, pulse + 12 * ALPHA):
        bad[i] ^= 1 << DOUT
    assert await hear(bad) == words[1:2]
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
