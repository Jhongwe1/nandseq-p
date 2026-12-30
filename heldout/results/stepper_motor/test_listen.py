# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: a lane hears the recorded STEP and DIR wires, at their own speed, and hands the host the
directions (listen.pio). It must hear what was sent and, from a copy in which DIR is inverted around one step,
the same with that one step the other way."""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_stepper_motor import DIR, STEP, STEPS  # noqa: E402

DIR_IN, STEP_IN = 19, 20             # lane pins: ui_in[3] and ui_in[4]
PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
DAMAGED = 100                        # the step whose direction the copy inverts


@cocotb.test()
async def listen(dut):
    sent = [byte & 1 for byte in payload(RANDOMNESS, "stepper_motor", STEPS)]
    samples = read_samples(OUT.parent / "samples.bin")
    rises = [i for i in range(1, len(samples)) if samples[i] >> STEP & 1 and not samples[i - 1] >> STEP & 1]
    bad = samples[:]
    for i in range(rises[DAMAGED] - 100, rises[DAMAGED] + 100):
        bad[i] ^= 1 << DIR
    h = await start(dut)
    await h.load(PROGRAM, shiftctrl=isa.shiftctrl(in_shiftdir=1, autopush=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=DIR_IN))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {DIR: DIR_IN, STEP: STEP_IN}))
        words = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
        return [word >> k & 1 for word in words for k in range(32)]

    assert await hear(samples) == sent
    assert await hear(bad) == sent[:DAMAGED] + [1 - sent[DAMAGED]] + sent[DAMAGED + 1:]
