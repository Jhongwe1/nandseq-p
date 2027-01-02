# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""DSI, the lighting bus: the chip is the control unit and sends 32 dimming values, one frame each.

The values are the payload's bytes in order: a frame has one open field, the 8-bit dimming value, and the
specification allows all 256. Nothing on this bus answers a frame, so the bench plays no other device. It
does listen, by the specification's rules (`ballast`): they are stricter than a decoder has to be.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import Timer, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start      # first: it also puts sw/ on the path
from nandseq import asm, host, isa

DSI_TX = asm.assemble_file(Path(__file__).with_name("dsi.pio"))[0]
CLOCK_HZ = 120_000                      # the chip's clock. Slow, so that the simulation takes seconds
CLKDIV = CLOCK_HZ // 4800               # the program runs 4 ticks per half-bit, and 1200 half-bits a second
HALF_BIT = 4 * CLKDIV                   # in clock cycles
LINE = 8                                # the lane pin of the DSI line: uo_out[0]
FRAMES = 32
CYCLE_NS = 25                           # a clock cycle in the simulation (harness.start)


async def watch(dut, edges):
    """Note every change of the line: (clock cycle, new level)."""
    level = 0
    while True:
        await ValueChange(dut.uo_out)
        now = int(dut.uo_out.value) >> (LINE - 8) & 1
        if now != level:
            edges.append((round(get_sim_time("ns")) // CYCLE_NS, now))
            level = now


def ballast(edges):
    """The dimming values that a ballast takes from the line, by sections 3.1 and 4 of the specification. A fault
    in a frame or a pause that is too short fails the test. Edges must fit to the clock cycle; 10 % is allowed."""
    values = []
    while edges:
        begin = edges[0][0]
        end = begin + 21 * HALF_BIT
        frame = [(t, level) for t, level in edges if t < end]
        bits = [[level for t, level in frame if t <= begin + k * HALF_BIT][-1] for k in range(21)]
        first, second = bits[1:17:2], bits[2:17:2]
        assert all((t - begin) % HALF_BIT == 0 for t, _ in frame), f"frame {len(values)}: an edge off the bit grid"
        assert bits[0] == 1, f"frame {len(values)}: start bit"
        assert all(a != b for a, b in zip(first, second)), f"frame {len(values)}: Manchester code"
        assert bits[17:] == [0] * 4, f"frame {len(values)}: stop bits"
        values.append(int("".join(map(str, first)), 2))
        edges = edges[len(frame):]
        assert not edges or edges[0][0] - end >= 0.005 * CLOCK_HZ, f"frame {len(values)}: less than 5 ms after the last"
    return bytes(values)


@cocotb.test()
async def dsi(dut):
    data = payload(RANDOMNESS, "dsi", FRAMES)
    h = await start(dut)
    await h.load(DSI_TX, clkdiv=CLKDIV, shiftctrl=isa.shiftctrl(pull_thresh=8, out_shiftdir=0),
                 pinctrl=isa.pinctrl(set_count=1, set_base=LINE, out_count=1, out_base=LINE))
    await h.start()                                             # the lane waits at its PULL, the line is low
    edges = []
    cocotb.start_soon(watch(dut, edges))
    await h.record(6 * HALF_BIT)

    async def fifo_empty():                                     # the lane has taken the last byte, and sends it now
        while await h.read_reg(isa.REG_FLEVEL) & 15:
            await Timer(HALF_BIT * CYCLE_NS, "ns")
    for i in range(0, FRAMES, 4):
        await fifo_empty()
        await h.xfer(host.push8(data[i:i + 4]))
    await fifo_empty()
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:    # STALLED: back at the PULL, all is sent
        await Timer(HALF_BIT * CYCLE_NS, "ns")
    await h.stop_recording()
    assert ballast(edges) == data
    (OUT / "plan.json").write_text(json.dumps({"decoder": "dsi", "wires": {"dsi": LINE},
                                               "options": {"polarity": "active-high"}, "clock_hz": CLOCK_HZ}) + "\n")
    # A start bit is always the same, a high after a low line. Read as Manchester code, that rising edge is a 0.
    (OUT / "expected.txt").write_text("".join(f"raw\tStartbit: 0\nraw\tData: {value:02X}\n" for value in data))
