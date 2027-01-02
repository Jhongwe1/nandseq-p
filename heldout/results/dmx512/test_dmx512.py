# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""DMX512-A packets from one lane, on uo_out[0]. The host writes one byte per slot; dmx512.pio does the rest.

sigrok accepts timing that the standard does not. So this test also compares the line with the standard's
timing diagram, to the clock cycle, and the distance between two BREAKs with the standard's limits."""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ClockCycles, ValueChange

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

PACKETS = 16
CLOCK_HZ = 4_000_000                                # a multiple of 2 MHz; slower than 40 MHz simulates faster
TICK = CLOCK_HZ // 2_000_000                        # clock cycles in a tick of 0.5 us: 8 ticks are a bit of 4 us
DMX = 8                                             # the lane pin of uo_out[0]
PROGRAM = asm.assemble_file(HERE / "dmx512.pio")[0]
SLOTS = PROGRAM.symbol("SLOTS")

# The START Codes that anybody may send with any data after them: the NULL START Code, and the eight that the
# standard keeps for experiments. The others are reserved, or say what the data slots must hold (text, test,
# system information), or belong to whoever registered them.
START_CODES = {0x00, *range(0xF0, 0xF8)}


def packets(count):
    """The slots of each packet, START Code first, from the payload in the order of the wire."""
    data = iter(payload(RANDOMNESS, "dmx512", 1 << 16))
    return [[next(b for b in data if b in START_CODES), *(next(data) for _ in range(SLOTS))] for _ in range(count)]


async def feed(h, slots, lane=0):
    """Push the slots, four in a FIFO word with the first in the low byte, whenever the FIFO has room."""
    assert len(slots) % 4 == 0, "the chip would send the rest of the last word as slots"
    words = [int.from_bytes(slots[i:i + 4], "little") for i in range(0, len(slots), 4)]
    room = 4
    while words:
        if room:
            await h.push32(words[:room], lane)
            words = words[room:]
        room = 4 - (await h.read_reg(isa.REG_FLEVEL) >> (8 * lane) & 15)


async def watch(dut, edges):
    """Note every change of the line: (clock cycle, new level)."""
    while True:
        level = int(dut.uo_out.value) >> (DMX - 8) & 1
        if not edges or level != edges[-1][1]:
            edges.append((round(get_sim_time("ns") / 25), level))
        await ValueChange(dut.uo_out)


def drawing(packet):
    """The standard's timing diagram of one packet: its edges, (tick after the start of the BREAK, new level)."""
    levels = [0] * 352 + [1] * 32                   # BREAK 176 us, mark after break 16 us
    for byte in packet:
        for bit in (0, *(byte >> k & 1 for k in range(8)), 1, 1):
            levels += [bit] * 8
        levels += [1] * 9                           # mark between slots 4.5 us
    return [(i, level) for i, level in enumerate(levels) if i == 0 or level != levels[i - 1]]


def check(sent, edges):
    """The line shows exactly these packets, and their BREAKs are as far apart as the standard asks."""
    assert edges.pop(0)[1] == 1, "the line must be high before the first packet"
    breaks = []
    for number, packet in enumerate(sent):
        ideal = drawing(packet)
        breaks.append(edges[0][0])
        seen = [((cycle - breaks[-1]) / TICK, level) for cycle, level in edges[:len(ideal)]]
        assert seen == ideal, f"packet {number} is not as the standard draws it"
        del edges[:len(ideal)]
    assert not edges, "the line must stay high after the last packet"
    shortest = 92 + 12 + 44 * (SLOTS + 1)           # us: the shortest BREAK, mark after break and slots
    spacing = [(b - a) * 1e6 / CLOCK_HZ for a, b in zip(breaks, breaks[1:])]
    # 10 % more than the shortest: the standard's rule for packets with an alternate START Code
    assert max(1204, 1.1 * shortest) <= min(spacing) and max(spacing) <= 1e6, spacing
    return spacing


@cocotb.test()
async def dmx512(dut):
    sent = packets(PACKETS)
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=TICK, pinctrl=isa.pinctrl(set_count=1, out_count=1, set_base=DMX, out_base=DMX))
    await h.start()                                 # the line goes high and stays high: idle
    await ClockCycles(dut.clk, 100)
    edges = []
    watching = cocotb.start_soon(watch(dut, edges))
    # sigrok reads either wire of the pair: the first steady level of more than 88 us is the BREAK for it. So the
    # recorder starts when the first word is on its way into the chip, about 45 us before the first BREAK.
    feeding = cocotb.start_soon(feed(h, bytes(byte for packet in sent for byte in packet)))
    await ClockCycles(dut.clk, 400)
    await h.record(cycles_before=0)
    await feeding
    await h.stop_recording(30 * 88 * TICK)          # up to 20 slots are still to come, then idle line
    watching.cancel()
    spacing = check(sent, edges)
    dut._log.info(f"{len(sent)} packets as the standard draws them, {min(spacing)} to {max(spacing)} us from BREAK to BREAK")

    said = []
    for start_code, *slots in sent:
        said += [("break", "Break"), ("startcode", "Start code"), ("data", f"{start_code} / {start_code:#x}")]
        for n, value in enumerate(slots, 1):
            said += [("channel", f"Channel {n}"), ("data", f"{value} / {value:#x}")]
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in said))
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "dmx512", "wires": {"dmx": DMX}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
