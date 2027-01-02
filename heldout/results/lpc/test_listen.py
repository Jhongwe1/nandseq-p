# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""LPC, the other direction: a lane hears the wires of the bus and hands the host the cycles.

First the recording that the judge read, at half the speed, because the lane needs 8 clock cycles for an LCLK period.
Then its first cycle with one bit inverted, which must give another message. The recording has no writes and no wait
states, so 16 of the cycles that test_lpc.py runs after it come last, on wires that this file makes in the same shape.
"""
from array import array
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_lpc import CYCLES, LCLK, LFRAME, Cycle, Fields

LISTEN, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
HEARS = {0: 0, 1: 1, 2: 2, 3: 3, LFRAME: 4, LCLK: 5}             # recorded lane pin: the lane pin that hears it


def wires(cycle, idle=0):
    """LAD, LCLK and LFRAME# in a cycle, as lpc.pio makes them, and `idle` LCLK periods after it."""
    addr = [int(digit, 16) for digit in f"{cycle.addr:0{8 if cycle.memory else 4}x}"]
    data = [cycle.data & 15, cycle.data >> 4]
    lads = [0, cycle.kind, *addr, *(data if cycle.write else []), 15, 15,
            *cycle.sync, *([] if cycle.write else data), 15, 15] + [15] * idle
    samples, last = [], 15
    for k, lad in enumerate(lads):
        lframe = (k > 0) << LFRAME
        samples += [1 << LCLK | lframe | last] + [lframe | lad] * 3
        last = lad
    return samples


def messages(words):
    """The words from the lane as [(CYCTYPE+DIR, ADDR, SYNC, DATA)]."""
    out = []
    while words:
        count = 3 if words[0] >> 14 & 1 else 2                   # memory or I/O
        bits = "".join(f"{word:016b}" for word in words[:count])
        words = words[count:]
        kind, addr, end = int(bits[:4], 2), int(bits[4:-12], 2), int(bits[-12:], 2)
        out.append((kind, addr, end & 15, end >> 4) if kind & 2 else (kind, addr, end >> 8, end & 255))
    return out


def said(cycles):
    """What the lane must say about these cycles."""
    return [(c.kind, c.addr, c.sync[-1], c.data) for c in cycles]


async def hear(dut, h, samples, hold=2):
    """Play a recording, and read what the lane says meanwhile."""
    playing = cocotb.start_soon(replay(dut, h, samples, HEARS, hold))
    words = []
    while True:
        done = playing.done()
        if (await h.status())["rx_not_empty"] & 1:
            words += await h.pop(1)
        elif done:
            return messages(words)
        else:
            await ClockCycles(dut.clk, 200)


@cocotb.test()
async def listen(dut):
    fields = Fields(payload(RANDOMNESS, "lpc", 4096))            # the messages of test_lpc.py
    recorded = [Cycle(fields, recorded=True) for _ in range(CYCLES)]
    others = [Cycle(fields, recorded=False) for _ in range(16)]
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    await h.load(LISTEN, execctrl=isa.execctrl(jmp_pin=2))
    await h.start()
    assert await hear(dut, h, samples) == said(recorded)

    first = recorded[0]
    at = next(i for i, sample in enumerate(samples) if not sample >> LFRAME & 1)
    end = at + len(wires(first))
    assert [sample & 0x30F for sample in samples[at:end]] == wires(first), "this file's wires are not the recorded ones"
    bad = samples[:end + 40]
    for i in range(at + 9, at + 13):                             # the first digit of ADDR, after START and CYCTYPE+DIR
        bad[i] ^= 1
    first.addr ^= 1 << (28 if first.memory else 12)
    assert await hear(dut, h, bad) == said([first])

    more = array("I", [sample for c in others for sample in wires(c, idle=300)])      # the host reads slowly
    assert await hear(dut, h, more) == said(others)
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    assert not await h.read_reg(isa.REG_FDEBUG) & 1, "RXSTALL: the host was too slow, and the lane had to wait"
