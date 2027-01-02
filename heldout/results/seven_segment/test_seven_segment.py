# SPDX-License-Identifier: Apache-2.0
"""A 7-segment display: 64 hexadecimal characters, each with its decimal point on or off.

The host gives lane 0 one byte for a character, as the payload says. The font, the 200 us time slots and the dark
gaps, without which two equal characters would look like one, come from seven_segment.pio. No other device takes
part: a display only listens.
"""
import json
from itertools import groupby
from pathlib import Path

import cocotb
from cocotb.triggers import Timer
from harness import OUT, RANDOMNESS, payload, read_samples, start
from test import CLK_NS                                         # test/test.py: a clock cycle in simulated time
from nandseq import asm, host, isa

MESSAGES = 64
# The chip's clock. At 40_000_000 this test passes too, but it is five times as many cycles to simulate.
CLOCK_HZ = 8_000_000
LIT, DARK = CLOCK_HZ * 1875 // 10**7, CLOCK_HZ * 125 // 10**7   # 187.5 us and 12.5 us, in clock cycles
TICK = (LIT + DARK) // 32                                       # lane 1's clock divider: 50, or 250 at 40 MHz
SEVEN_SEGMENT, SLOT, OUTPUTS = asm.assemble_file(Path(__file__).with_name("seven_segment.pio"))
WIRES = {"dp": 7, "a": 8, "b": 9, "c": 10, "d": 11, "e": 12, "f": 13, "g": 14}     # lane pins
SCRATCH = 0                                                     # lane pins 0-4

# The segments of every character: Table 15 of the MAX6950/MAX6951 datasheet, and for D the DM9368's truth table,
# because Table 15 has a misprint there. Only for checking: the chip has its own table.
FONT = ("abcdef", "bc", "abdeg", "abcdg", "bcfg", "acdfg", "acdefg", "abc",
        "abcdefg", "abcdfg", "abcefg", "cdefg", "adef", "bcdeg", "adefg", "aefg")


def messages():
    """[(character, point)]: a field of 4 bits and a field of 1 bit, so each takes the low bits of its own byte."""
    data = payload(RANDOMNESS, "seven_segment", 2 * MESSAGES)
    return [(c & 15, p & 1) for c, p in zip(data[::2], data[1::2])]


async def set_up(h):
    """Load both programs, make the scratch pins and dp outputs, and start both lanes on the same clock edge."""
    wires = dict(out_base=WIRES["dp"], out_count=len(WIRES))
    await h.load(SEVEN_SEGMENT, lane=0, offset=SEVEN_SEGMENT.origin, clkdiv=2, entry="fetch",
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=0),
                 pinctrl=isa.pinctrl(sideset_base=SCRATCH, in_base=SCRATCH, set_base=SCRATCH, set_count=5, **wires))
    await h.load(SLOT, lane=1, offset=len(SEVEN_SEGMENT.words), clkdiv=TICK, pinctrl=isa.pinctrl(set_count=0, **wires))
    for word in OUTPUTS.words:
        await h.force(word, lane=0)
    await h.start(0b11)


async def feed(h, data):
    """Push bytes as lane 0's FIFO takes them, until it has passed on the last one. One byte leaves it in a time
    slot, and it holds four: looking every other slot keeps it from running dry."""
    while True:
        level = await h.read_reg(isa.REG_FLEVEL) & 15
        if data and level < isa.FIFO_DEPTH:
            room = isa.FIFO_DEPTH - level
            await h.xfer(host.push8(data[:room], lane=0))
            data = data[room:]
        elif not data and level == 0:
            return
        await Timer(2 * (LIT + DARK) * CLK_NS, "ns")


def check(samples, sent):
    """The recorded wires against the font and the time slots, before sigrok sees them."""
    levels = (sum((s >> pin & 1) << k for k, pin in enumerate(WIRES.values())) for s in samples)     # dp is bit 0
    runs = [(level, len(list(run))) for level, run in groupby(levels)]
    lit = [{name for k, name in enumerate(WIRES) if level >> k & 1} for level, _ in runs]
    assert lit[::2] == [set()] * (len(sent) + 1), "the wires are not dark between two characters"
    assert lit[1::2] == [set(FONT[c]) | ({"dp"} if p else set()) for c, p in sent], "not the segments of the font"
    times, gaps = {n for _, n in runs[1::2]}, {n for _, n in runs[2:-1:2]}
    assert len(times) == len(gaps) == 1 and sum(times | gaps) == LIT + DARK, f"lit for {times} cycles, dark for {gaps}"
    assert min(gaps) >= DARK, f"dark for {gaps} cycles"
    return times.pop(), gaps.pop()


@cocotb.test()
async def seven_segment(dut):
    sent = messages()
    h = await start(dut)
    await set_up(h)
    await h.record()
    await feed(h, bytes(point << 4 | character for character, point in sent))
    await h.stop_recording(2 * (LIT + DARK))                    # the last character waits for its slot and is shown
    assert await h.read_reg(isa.REG_NSDEBUG) == 0, "a reserved or dropped instruction"
    dut._log.info("every character is lit for %d cycles, then dark for %d", *check(read_samples(OUT / "samples.bin"), sent))

    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "seven_segment", "wires": WIRES, "options": {"polarity": "common-cathode"}, "clock_hz": CLOCK_HZ}) + "\n")
    # Two lines for a message: the dark gap in front of it, which the decoder writes as a space, and the character.
    (OUT / "expected.txt").write_text("".join(f"decoded-digit\t \ndecoded-digit\t{c:X}{'.' * p}\n" for c, p in sent))
