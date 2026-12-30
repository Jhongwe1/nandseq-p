# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""DALI, the other direction: the chip hears the line that test_dali.py recorded. Four lanes run listen.pio at once:
one at the right speed, one 11 % fast and one 9 % slow, for DALI lets a sender be 10 % off, and one that hears a copy
with one bit inverted. The first three must hand the host exactly what was sent, and the fourth must not."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_dali import CLOCK_HZ, DIVIDER, FRAMES, LINE, messages  # noqa: E402

GOOD, BAD = 19, 20                          # ui_in[3] hears the recording, ui_in[4] the damaged copy
LANES = ((DIVIDER, GOOD), (DIVIDER - 1, GOOD), (DIVIDER + 1, GOOD), (DIVIDER, BAD))


@cocotb.test()
async def listen(dut):
    sent = []
    for first, second, answer in messages(payload(RANDOMNESS, "dali", 4096), FRAMES):
        sent.append(0x10000 | first << 8 | second)
        if answer is not None:
            sent.append(0x100 | answer)
    samples = read_samples(OUT.parent / "samples.bin")
    bad, bit = samples[:], CLOCK_HZ // 1200
    begin = next(i for i in range(len(bad)) if not bad[i] >> LINE & 1)
    for i in range(begin + 16 * bit, begin + 17 * bit):     # both halves of the first frame's last bit
        bad[i] ^= 1 << LINE

    h = await start(dut)
    h.set_ui(GOOD - 16, 1)
    h.set_ui(BAD - 16, 1)
    program, = asm.assemble_file(HERE / "listen.pio")
    for lane, (divider, pin) in enumerate(LANES):
        await h.load(program, lane, clkdiv=divider, execctrl=isa.execctrl(jmp_pin=pin, wrap_top=0),
                     pinctrl=isa.pinctrl(set_count=0, in_base=pin))
    await h.start(0b1111)
    playing = [cocotb.start_soon(replay(dut, h, s, {LINE: pin})) for s, pin in ((samples, GOOD), (bad, BAD))]
    heard, ready = [[] for _ in LANES], 0
    while ready or not all(p.done() for p in playing):
        ready = (await h.status())["rx_not_empty"]
        for lane in range(len(LANES)):
            if ready >> lane & 1:
                heard[lane] += await h.pop(1, lane)
    for lane in range(3):
        assert heard[lane] == sent, f"lane {lane}"
    assert heard[3] == [sent[0] ^ 1, *sent[1:]]
    dut._log.info(f"{len(sent)} frames heard by each lane")
