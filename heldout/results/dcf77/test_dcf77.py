# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""DCF77, the German time signal: 32 telegrams of one minute each, sent by dcf77.pio and recorded.

A telegram is 59 bits, one a second, and then a second without a pulse. Its fields, their order and their limits
are those of Recommendation ITU-R TF.583-5, figure 7. The host puts 57 of the bits into the FIFO and nothing else;
the chip makes the other two, the pulses and the gap.
"""
import json
import sys
from calendar import monthrange
from datetime import date
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

PROGRAM, = asm.assemble_file(Path(__file__).with_name("dcf77.pio"))
DATA = 8                            # uo_out[0]
SECOND = 640                        # lane ticks; here also clock cycles, because the chip's clock is 640 Hz
TELEGRAMS = 32                      # 32 x 57 bits fill 57 FIFO words, so no word needs padding
PARITY = {28: "minute", 35: "hour", 58: "date"}


def taker(data):
    """A function that takes the next field from the payload: ceil(bits / 8) bytes, big-endian, of which the lowest
    `bits` bits count. If the specification does not allow the value, the next bytes have their turn."""
    data = iter(data)

    def take(bits, allowed=lambda value: True):
        while True:
            value = int.from_bytes(bytes([next(data) for _ in range((bits + 7) // 8)]), "big") & ((1 << bits) - 1)
            if allowed(value):
                return value
    return take


def bcd(value):
    """The number in a BCD field, or None if one of its digits is above 9."""
    return None if value & 15 > 9 or value >> 4 > 9 else 10 * (value >> 4) + (value & 15)


def is_day(year, month, day, weekday):
    try:
        return date(2000 + year, month, day).isoweekday() == weekday
    except ValueError:                                          # 29 February in a year that has none
        return False


def lowest_first(value, bits):
    return [value >> i & 1 for i in range(bits)]


def even(bits):
    """The bits and their parity bit: together an even number of ones."""
    return [*bits, sum(bits) & 1]


def telegram(take):
    """The bits of seconds 0 to 58, in the order in which they are sent. Day, weekday, month and year together are a
    date that exists (in 20YY); the other fields do not depend on each other."""
    others = take(14)                                           # warnings, weather: the specification leaves them open
    r, a1 = take(1), take(1)
    zone = take(2, lambda v: v in (1, 2))                       # Z1 is set in summer time, Z2 in winter time, never both
    a2 = take(1)
    minute = take(7, lambda v: bcd(v) in range(60))
    hour = take(6, lambda v: bcd(v) in range(24))
    day = take(6, lambda v: bcd(v) in range(1, 32))
    weekday = take(3, lambda v: v in range(1, 8))               # Monday is 1
    month = take(5, lambda v: bcd(v) in range(1, 13) and bcd(day) <= monthrange(2000, bcd(v))[1])
    year = take(8, lambda v: bcd(v) is not None and is_day(bcd(v), bcd(month), bcd(day), weekday))
    return [0, *lowest_first(others, 14), r, a1, *lowest_first(zone, 2), a2,
            1, *even(lowest_first(minute, 7)), *even(lowest_first(hour, 6)),
            *even(lowest_first(day, 6) + lowest_first(weekday, 3) + lowest_first(month, 5) + lowest_first(year, 8))]


async def watch(dut, edges):
    """Note the clock cycle of every change of DATA."""
    level = 0
    while True:
        await dut.uo_out.value_change
        if int(dut.uo_out.value) >> (DATA - 8) & 1 != level:
            level ^= 1
            edges.append(round(get_sim_time("ns") / 25))        # harness.start simulates a clock of 25 ns


def edges_wanted(minutes):
    """Where the specification puts the edges, in clock cycles from the first one."""
    edges, second = [], 0
    for bits in minutes:
        for bit in bits:
            edges += [second * SECOND, second * SECOND + (SECOND // 5 if bit else SECOND // 10)]
            second += 1
        second += 1                                             # the second without a pulse
    return edges


@cocotb.test()
async def dcf77(dut):
    take = taker(payload(RANDOMNESS, "dcf77", 8192))
    telegrams = [telegram(take) for _ in range(TELEGRAMS)]
    stream = [bit for t in telegrams for bit in t[1:20] + t[21:]]           # without M and S
    words = [sum(bit << i for i, bit in enumerate(stream[k:k + 32])) for k in range(0, len(stream), 32)]
    assert len(stream) == 32 * len(words)

    h = await start(dut)
    await h.load(PROGRAM, clkdiv=1, pinctrl=isa.pinctrl(set_count=1, set_base=DATA, out_count=1, out_base=DATA))
    edges = []
    cocotb.start_soon(watch(dut, edges))
    await h.start()                                             # the lane waits for its first word, DATA low
    await h.record()
    await h.push32(words[:4])
    for word in words[4:]:
        while (await h.status())["tx_full"] & 1:                # no hurry: a word lasts half a minute
            await ClockCycles(dut.clk, SECOND)
        await h.push32([word])
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:       # until the lane waits for more
        await ClockCycles(dut.clk, SECOND)
    await h.stop_recording()
    assert await h.read_reg(isa.REG_NSDEBUG) == 0

    # the lane starts with a telegram of its own, M and S only, so that there is a pulse before the first gap
    assert [e - edges[0] for e in edges] == edges_wanted([[0, 1], *telegrams])

    said = []
    for t in telegrams:
        for second, bit in enumerate(t):
            if second in PARITY:
                said.append((f"{PARITY[second]}-parity", f"{PARITY[second].capitalize()} parity: OK"))
            said.append(("raw-bits", f"Bit {second}: {bit}"))
    (OUT / "plan.json").write_text(json.dumps({"decoder": "dcf77", "wires": {"data": DATA}, "clock_hz": SECOND}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{text}\n" for c, text in said))
