# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip plays a rotary encoder: 8 lines that show the position of a shaft in Gray code. sigrok's decoder
`graycode` reads them.

The message is one step of the shaft. Its only field is the direction, one bit: 1 is forward, 0 is backward.
Nobody answers an encoder, so the test bench drives no wire.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

SHAFT, DISC = asm.assemble_file(Path(__file__).with_name("graycode.pio"))
LINES = {f"d{n}": n for n in range(8)}       # line n is lane pin n (uio[n])
DIRECTION = 8                                # the spare pin between the two lanes (uo_out[0])
STEPS = 512
STEP = 64                                    # clock cycles from one step to the next, as `shaft` counts them
CLOCK_HZ = 250_000                           # so 3906 steps a second, 916 turns a minute: the specification's
                                             # encoder (PS-4256) may turn 1000 times a minute


async def encoder(dut):
    """The chip as an encoder that stands at position 0."""
    h = await start(dut)
    await h.load(DISC, lane=1, entry="entry", execctrl=isa.execctrl(jmp_pin=DIRECTION, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, out_count=len(LINES), out_base=LINES["d0"]))
    await h.load(SHAFT, lane=0, offset=len(DISC.words), pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=DIRECTION))
    await h.start(0b11)
    await ClockCycles(dut.clk, 100)
    return h


async def turn(h, steps):
    """All that the host does: 32 directions to a FIFO word, the first one on top. Returns when the shaft rests."""
    for i in range(0, len(steps), 32):
        while (await h.status())["tx_full"] & 1:
            pass
        await h.push32([int("".join(map(str, steps[i:i + 32])), 2)])
    while await h.read_reg(isa.REG_FLEVEL):
        pass
    await ClockCycles(h.dut.clk, 33 * STEP)   # the last word has left the FIFO: 32 steps, and the pause after them


@cocotb.test()
async def graycode(dut):
    """Random steps, recorded for the judge."""
    steps = [byte & 1 for byte in payload(RANDOMNESS, "graycode", STEPS)]
    h = await encoder(dut)
    await h.record()
    await turn(h, steps)
    await h.stop_recording()

    position, expected = 0, []
    for forward in steps:                     # the decoder tells a position when the shaft leaves it
        expected += [("phase", position % 256), ("count", position)]
        position += 1 if forward else -1
    (OUT / "plan.json").write_text(json.dumps({"decoder": "graycode", "wires": LINES, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))


@cocotb.test()
async def full_turn(dut):
    """Once around and back, not recorded: all 256 positions. Line 6 first changes 64 steps from the start, and
    the random steps do not get that far."""
    h = await encoder(dut)
    seen = []

    async def watch():
        while True:
            await ValueChange(dut.uio)
            seen.append((get_sim_time("step"), int(dut.uio.value)))
    cocotb.start_soon(watch())
    await turn(h, [1] * 256 + [0] * 256)
    positions = [*range(1, 256), 0, *range(255, -1, -1)]
    assert [lines for _, lines in seen] == [p ^ p >> 1 for p in positions]
    times = [time for time, _ in seen]
    assert {b - a for a, b in zip(times, times[1:])} == {STEP * 25_000}, "one step every 64 clock cycles, in ps"
