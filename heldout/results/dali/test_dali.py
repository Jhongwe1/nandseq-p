# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""DALI: the chip is the controller and sends 32 forward frames; this bench plays the lamps, which answer queries.

Bits, frames, times and commands: NXP AN10760. Which query has which answer: Motorola DRM004, appendix A.
notes.md has the links.
"""
import itertools
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, First, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

FRAMES = 32
LINE = 0                                    # the DALI line is uio[0], with a pull-up
CLOCK_HZ = 192_000                          # what the judge is told; the simulation runs at 25 ns a cycle
DIVIDER = round(CLOCK_HZ / (2400 * 8))      # dali.pio: 8 ticks a Te, and 2400 Te a second
TE = 8 * DIVIDER * 25                       # in ns of the simulation

# ------------------------------------------------------------------ what the specification allows
# Commands (the second byte, when S = 1) that it reserves
RESERVED = {*range(9, 16), *range(34, 42), *range(48, 64), *range(129, 144), *range(156, 160), *range(166, 176),
            *range(197, 224)}
# Special commands: the first byte, and its data byte: a fixed value, any byte, or a short address as 0AAAAAA1
ANY, SHORT = "any", "short"
SPECIAL = {0xA1: 0, 0xA3: ANY, 0xA5: ANY, 0xA7: 0, 0xA9: 0, 0xAB: 0, 0xB1: ANY, 0xB3: ANY, 0xB5: ANY, 0xB7: SHORT,
           0xB9: SHORT, 0xBB: 0, 0xBD: 0, 0xC1: ANY}
# Queries: some have a byte as the answer; to the others YES is FF and NO is silence
BYTE = {0x90, *range(0x97, 0x9B), *range(0xA0, 0xA6), *range(0xB0, 0xC5)}
YES_NO = {*range(0x91, 0x97), 0x9B}
SPECIAL_BYTE, SPECIAL_YES_NO = {0xBB}, {0xA9, 0xB9}


def query(first, second):
    """What a frame asks for: "byte", "yes or no", or None."""
    if first in SPECIAL:
        return "byte" if first in SPECIAL_BYTE else "yes or no" if first in SPECIAL_YES_NO else None
    return None if not first & 1 else "byte" if second in BYTE else "yes or no" if second in YES_NO else None


def messages(data, count):
    """`count` frames from the payload, field by field as they go on the line: [(first byte, second byte, answer)].
    The answer is None for no answer. Fields: Y, address, S, command; then, after a query, the lamp's answer."""
    data = iter(data)

    def field(bits, allowed=lambda value: True):
        while True:
            value = next(data) & (1 << bits) - 1            # no field has more than 8 bits: one byte each
            if allowed(value):
                return value

    out = []
    for _ in range(count):
        y = field(1)
        # Y = 0: a short address, 0-63. Y = 1: a group 00gggg, everybody 111111, or a special command
        address = field(6, lambda a: not y or a < 16 or a == 63 or (0x81 | a << 1) in SPECIAL)
        special = y and (0x81 | address << 1) in SPECIAL
        s = 1 if special else field(1)                      # a special command has S = 1: not open
        first = y << 7 | address << 1 | s
        if special and SPECIAL[first] == SHORT:
            second = field(6) << 1 | 1
        elif special and SPECIAL[first] != ANY:
            second = SPECIAL[first]
        else:                                               # S = 0: a light level, 0-255. S = 1: a command
            second = field(8, lambda c: special or not s or c not in RESERVED)
        asks = query(first, second)
        answer = field(8) if asks == "byte" else 0xFF if asks and field(1) else None
        out.append((first, second, answer))
    return out


# ------------------------------------------------------------------ the lamps
class Lamps:
    """Every lamp on the line. They know the chip only by the wire: they hold each edge, the stop bits and the
    settling times against the specification, and one of them answers each query as `answers` says."""

    def __init__(self, dut, answers):
        self.dut, self.answers = dut, iter(answers)
        self.settle = itertools.cycle((7, 14.5, 22))        # Te from a query to its answer: earliest, between, latest
        self.heard, self.quiet = [], None                   # frames, and when the last one's stop bits ended

    async def hear(self):
        """The bits of one frame, start bit and all. Returns once its stop bits are over."""
        wire = self.dut.uio
        while int(wire.value) >> LINE & 1:
            await ValueChange(wire)
        begin = edge = get_sim_time("ns")
        assert self.quiet is None or begin - self.quiet >= 22 * TE, "the line did not settle for 22 Te"
        halves, level = [], 0
        while True:
            over = Timer(2.5 * TE, unit="ns")               # longer than any level inside a frame
            if await First(ValueChange(wire), over) is over:
                break
            now = get_sim_time("ns")
            count = round((now - edge) / TE)
            assert count in (1, 2) and abs(now - edge - count * TE) <= 0.1 * count * TE, f"{(now - edge) / TE} Te at one level"
            halves += [level] * count
            level, edge = 1 - level, now
        assert level == 1, "the line stays low"
        halves += [1] * (len(halves) % 2)                   # a last 1 ends high, as the stop bits begin
        pairs = list(zip(halves[::2], halves[1::2]))
        assert all(a != b for a, b in pairs), f"not bi-phase: {pairs}"
        await self.stop_bits(begin + len(halves) * TE)
        return [b for _, b in pairs]

    async def stop_bits(self, end):
        """The line stays high for 4 Te after the last bit, which ended at `end`."""
        self.quiet = end + 4 * TE
        rest = Timer(self.quiet - get_sim_time("ns"), unit="ns")
        assert await First(ValueChange(self.dut.uio), rest) is rest, "a stop bit is not high"

    async def answer(self, byte, settle):
        """A backward frame, `settle` Te after the stop bits of the question."""
        begin = self.quiet + settle * TE
        for i, bit in enumerate([1, *(byte >> k & 1 for k in range(7, -1, -1))]):
            for half, low in enumerate((bit, not bit)):
                await Timer(begin + (2 * i + half) * TE - get_sim_time("ns"), unit="ns")
                await FallingEdge(self.dut.clk)             # between two rising edges, as the host's pins do
                self.dut.dev_oe.value = low << LINE
        await Timer(TE, unit="ns")
        self.dut.dev_oe.value = 0
        await RisingEdge(self.dut.clk)                      # half a cycle later: now the wire is high
        await self.stop_bits(begin + 18 * TE)

    async def run(self):
        self.dut.dev_out.value = 0                          # they only ever pull the line low
        while True:
            bits = await self.hear()
            assert len(bits) == 17 and bits[0] == 1, f"not a forward frame: {bits}"
            value = int("".join(map(str, bits[1:])), 2)
            self.heard.append((value >> 8, value & 0xFF))
            if query(*self.heard[-1]):
                byte = next(self.answers)
                if byte is not None:
                    await self.answer(byte, next(self.settle))


# ------------------------------------------------------------------ the test
@cocotb.test()
async def dali(dut):
    sent = messages(payload(RANDOMNESS, "dali", 4096), FRAMES)
    h = await start(dut)
    program, = asm.assemble_file(HERE / "dali.pio")
    await h.load(program, clkdiv=DIVIDER, entry="settle",   # first of all, see that the line is quiet
                 execctrl=isa.execctrl(jmp_pin=LINE, wrap_top=0), pinctrl=isa.pinctrl(out_count=1, out_base=LINE, set_count=0))
    lamps = Lamps(dut, [a for first, second, a in sent if query(first, second)])
    cocotb.start_soon(lamps.run())                          # if one of its checks fails, the test fails
    await h.start()
    await h.record()
    for first, second, _ in sent:
        while (await h.read_reg(isa.REG_FLEVEL) & 15) > 2:  # room for two bytes in lane 0's TX FIFO
            await Timer(16 * TE, unit="ns")
        await h.xfer(host.push8([first, second]))
    # until the lane stalls: it waits for a frame again, so the last one is out, answered, and the line has settled
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:
        await Timer(16 * TE, unit="ns")
    await h.stop_recording()
    assert lamps.heard == [(first, second) for first, second, _ in sent], "the lamps heard something else"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0

    said = []
    for first, second, answer in sent:
        said += [("raw", "Startbit: 1"), ("raw", f"Raw data: {first:02X}"), ("raw", f"Raw data: {second:02X}")]
        if answer is not None:
            said += [("raw", "Startbit: 1"), ("raw", f"Reply: {answer:02X}")]
    (OUT / "plan.json").write_text(json.dumps({"decoder": "dali", "wires": {"dali": LINE}, "options": {"polarity": "active-low"},
                                               "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in said))
