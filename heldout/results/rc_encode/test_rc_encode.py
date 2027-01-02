# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip as a PT2262 remote control encoder: 16 code frames on uo_out[0], from rc_encode.pio on lane 0.

The PT2262 only sends, so the bench plays no other device. Pages are those of the PT2262 datasheet, V3.8.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import Timer, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

PT2262 = asm.assemble_file(Path(__file__).with_name("rc_encode.pio"))[0]
DOUT = 8                        # lane pin 8 is uo_out[0]
CLOCK_HZ = 100_000              # the chip's clock in this recording; at 40 MHz the divider would be 4000, and the wire the same
ALPHA = 10                      # clock cycles in one lane tick, which is 1 a: 100 us, an oscillator of 10 kHz (3.3 Mohm, page 6)
FRAMES, WORDS, PINS = 16, 4, 12
FRAME = WORDS * (PINS * 32 + 128)                                # the length of a code frame in a: 2048
CYCLE_NS = 25                   # the simulator's clock period; the chip only counts cycles

SAID = {0: ("bit-0", "0"), 1: ("bit-1", "1"), 2: ("bit-f", "f")}  # what the decoder calls the three states of a pin
SHORT, LONG = [(1, 4), (0, 12)], [(1, 12), (0, 4)]               # page 4: the two pulses, as (level, length in a)
AD_BIT = {0: SHORT + SHORT, 1: LONG + LONG, 2: SHORT + LONG}
SYNC_BIT = [(1, 4), (0, 124)]                                    # page 5


def pin_states(count):
    """The states of the pins, in the order on the wire: A0 to A11 of the first frame, then the next frame. Each
    is a field of 2 bits, so it takes one byte and keeps its 2 low bits. A pin has three states: 0, 1 and 2 ("f").
    3 is none of them, and then the next byte counts."""
    states = [byte & 3 for byte in payload(RANDOMNESS, "rc_encode", 4 * count) if byte & 3 != 3]
    assert len(states) >= count
    return states[:count]


async def watch(dut, changes):
    """Note each change of DOUT as (clock cycle, new level)."""
    level = 0
    while True:
        await ValueChange(dut.uo_out)
        new = int(dut.uo_out.value) >> (DOUT - 8) & 1
        if new != level:
            level = new
            changes.append((round(get_sim_time("ns") / CYCLE_NS), level))


@cocotb.test()
async def rc_encode(dut):
    states = pin_states(FRAMES * PINS)
    frames = [states[i:i + PINS] for i in range(0, len(states), PINS)]

    h = await start(dut, clk_ns=CYCLE_NS)
    await h.load(PT2262, clkdiv=ALPHA, pinctrl=isa.pinctrl(set_count=1, set_base=DOUT, out_count=1, out_base=DOUT))
    await h.start()
    changes = []
    cocotb.start_soon(watch(dut, changes))
    await h.record()

    for pins in frames:                                          # one FIFO word for each frame: the 12 states, A0 first
        while (await h.status())["tx_full"] & 1:
            await Timer(FRAME * ALPHA * CYCLE_NS // 8, "ns")
        await h.push32([sum(state << (30 - 2 * i) for i, state in enumerate(pins))])
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:      # STALLED: it waits for a 17th word
        await Timer(ALPHA * CYCLE_NS, "ns")
    await h.stop_recording()

    # the wire, to the clock cycle, against the datasheet; the last low has no end
    times = [t for t, _ in changes]
    wire = [(level, b - a) for (a, level), b in zip(changes, times[1:])] + [(changes[-1][1], 124 * ALPHA)]
    sheet = [(level, n * ALPHA) for pins in frames for _ in range(WORDS)
             for level, n in [x for state in pins for x in AD_BIT[state]] + SYNC_BIT]
    assert wire == sheet, next((i, w, s) for i, (w, s) in enumerate(zip(wire, sheet)) if w != s)
    assert await h.read_reg(isa.REG_NSDEBUG) == 0

    expected = [said for pins in frames for _ in range(WORDS) for said in [*(SAID[s] for s in pins), ("bit-sync", "Sync")]]
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "rc_encode", "wires": {"data": DOUT}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))
