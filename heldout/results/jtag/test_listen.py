# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded JTAG wires, at an eighth of the speed because the host
reads slowly, and hands the host the scans that test_jtag.py drew. Not counted."""
import sys
from array import array
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_jtag import TCK, TDI, TDO, TMS, draw_scans  # noqa: E402

WIRES = {TDI: 19, TDO: 20, TMS: 21, TCK: 22}               # recorded lane pin: the pin that hears it, ui_in[3..6]
TCK_LANE, TAP_LANE = 0, 1


def scans_in(words):
    """The scans in the words from lane `tap`, in the form that draw_scans gives them."""
    clocks = iter([c for word in words for c in (word >> 4 * i & 15 for i in range(8)) if c])
    tms = lambda: next(clocks) >> 2 & 1   # noqa: E731
    scans = []
    for select in clocks:
        parts, more = [], True
        while more:
            n = tdi = tdo = last = 0
            while not last:
                clock = next(clocks)
                tdi, tdo, last = tdi | (clock & 1) << n, tdo | (clock >> 1 & 1) << n, clock >> 2 & 1
                n += 1
            parts.append((n, tdi, tdo))
            rests = not tms()
            more = rests and not tms()
        scans.append((select >> 2 & 1, parts, rests))
    return scans


def wave(scans):
    """A recording made up here, for scans that go on after Pause: samples.bin has none."""
    clocks = [(1, 0, 1)] * 5 + [(0, 0, 1)]                  # (TMS, TDI, TDO) at each clock
    for ir, parts, rests in scans:
        clocks += [(1, 0, 1)] * (1 + ir) + [(0, 0, 1)] * 2
        for k, (n, tdi, tdo) in enumerate(parts):
            clocks += [(int(i == n - 1), tdi >> i & 1, tdo >> i & 1) for i in range(n)]
            if rests or k < len(parts) - 1:                 # Pause for three clocks, then Exit2
                clocks += [(0, 0, 1)] * 3 + [(1, 0, 1)]
            if k < len(parts) - 1:
                clocks.append((0, 0, 1))
        clocks += [(1, 0, 1), (0, 0, 1)]
    return array("I", [tms << TMS | tdi << TDI | tdo << TDO | tck << TCK
                       for tms, tdi, tdo in clocks for tck in (0, 0, 0, 0, 1, 1, 1, 1)])


async def hear(dut, h, recording, hold=8):
    playing = cocotb.start_soon(replay(dut, h, recording, WIRES, hold))
    words = []
    while True:
        over = playing.done()
        level = await h.read_reg(isa.REG_FLEVEL) >> 8 * TAP_LANE + 4 & 15
        if level:
            words += await h.pop(level, TAP_LANE)
        elif over:
            return scans_in(words)


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def listen(dut):
    """The same scans from the recording, one changed bit from a copy with one bit inverted, and scans that go on
    after Pause."""
    scans = draw_scans(resume=False)
    samples = read_samples(OUT.parent / "samples.bin")
    ir, [(n, tdi, tdo)], rests = scans[0]
    rises = [i for i in range(1, len(samples)) if samples[i] & ~samples[i - 1] & 1 << TCK]
    first = rises[5 + 1 + 3 + ir]                           # reset, Run-Test/Idle, and 3 or 4 clocks to Shift
    bad = samples[:]
    for i in range(first - 4, first + 4):                   # TDI around the clock that shifts the first bit
        bad[i] ^= 1 << TDI

    tck, tap = asm.assemble_file(HERE / "listen.pio")
    pins = isa.pinctrl(set_count=0, in_base=WIRES[TDI])
    h = await start(dut)
    await h.load(tck, lane=TCK_LANE, pinctrl=pins)
    await h.load(tap, lane=TAP_LANE, offset=len(tck.words), entry="idle", pinctrl=pins,
                 execctrl=isa.execctrl(jmp_pin=WIRES[TMS], wrap_top=0, wrap_bottom=0),
                 shiftctrl=isa.shiftctrl(in_shiftdir=1, autopush=1))
    await h.start(1 << TCK_LANE | 1 << TAP_LANE)

    assert await hear(dut, h, samples) == scans
    assert await hear(dut, h, bad) == [(ir, [(n, tdi ^ 1, tdo)], rests)] + scans[1:]
    longer = draw_scans(resume=True)
    assert await hear(dut, h, wave(longer), hold=16) == longer      # without gaps, a word comes every 64 samples
    assert await h.read_reg(isa.REG_FDEBUG) == 0, "the RX FIFO was never full"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
