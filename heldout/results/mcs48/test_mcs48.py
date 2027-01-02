# SPDX-License-Identifier: Apache-2.0
"""Intel MCS-48, external program memory: the chip fetches instructions as an 8039 does, and the bench is its ROM.

The times are from the A.C. characteristics of Intel's 8048AH family (notes.md has the links), which are formulas of
the machine cycle tCY. Here tCY is 1.5 us: a 10 MHz crystal, where Intel allows 1 to 11.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

PROGRAM = asm.assemble_file(HERE / "mcs48.pio")[0]
FETCHES = 32
CLK_NS, CLKDIV = 25, 2
TCY = 30 * CLKDIV * CLK_NS                                  # ns
BUS, P20, ALE, PSEN = 0, 8, 12, 13                          # lane pins: D0-7, A8-11, ALE, /PSEN

# What Intel promises to whoever connects a memory: before this edge, that signal has not changed for so many ns
LIMITS = {
    ("ale", 1): {"psen": 4 / 15 * TCY - 40, "p2": 4 / 15 * TCY - 200},                                 # tCA2, tPL
    ("ale", 0): {"ale": 7 / 30 * TCY - 170, "bus": 2 / 15 * TCY - 110, "p2": 2 / 15 * TCY - 110},      # tLL, tAL, tAL
    ("bus", None): {"ale": 1 / 15 * TCY - 40},                                                         # tLA
    ("psen", 0): {"ale": 1 / 10 * TCY - 75, "bus": 1 / 30 * TCY - 40},                                 # tLAFC2, tAFC2
    ("psen", 1): {"psen": 2 / 5 * TCY - 200, "p2": 2 / 5 * TCY - 200},                                 # tCC2, twice
}
# What Intel asks of the memory, in clock cycles: its byte comes at most so long after the address and after /PSEN
# falls, and is gone at most so long after /PSEN rises
T_AD, T_RD, T_DR = (int(ns / CLK_NS) for ns in (1 / 2 * TCY - 220, 4 / 15 * TCY - 170, 1 / 10 * TCY - 30))


def fetches():
    """[(address, instruction)] from the payload. The address is a field of 12 bits, the instruction one of 8. A ROM
    holds one byte at an address: an address that comes again reads the first byte again."""
    data, rom = payload(RANDOMNESS, "mcs48", 3 * FETCHES), {}
    fields = [(int.from_bytes(data[i:i + 2], "big") & 0xFFF, data[i + 2]) for i in range(0, len(data), 3)]
    return [(address, rom.setdefault(address, byte)) for address, byte in fields]


class Rom:
    """The other device: a ROM behind an address latch. It is as slow as Intel allows, and drives the inverted byte
    until the right one is due. It also checks every edge that the chip makes against LIMITS."""

    def __init__(self, dut, content):
        self.dut, self.content = dut, content
        self.last, self.changed, self.rises = {}, dict.fromkeys(("ale", "psen", "p2", "bus"), -10**6), []

    def check(self, now, pins):
        new = {name: now for name in pins if pins[name] != self.last.get(name, pins[name])}
        for name in new:
            changed = {**self.changed, **new, name: self.changed[name]}     # a change of another signal on this edge counts
            for signal, least in LIMITS.get((name, pins[name]), {}).items():
                still = (now - changed[signal]) * CLK_NS
                assert still >= least, f"{name} became {pins[name]} after {signal} was still for {still} ns, not {least:.0f}"
        if "ale" in new and pins["ale"]:
            self.rises.append(now)
        self.changed.update(new)
        self.last = pins

    async def run(self):
        dut, now, latch, address, valid, low, high = self.dut, 0, 0, None, 0, 0, 0
        while True:
            await FallingEdge(dut.clk)
            now += 1
            uo, driven = int(dut.uo_out.value), int(dut.uio_oe.value) == 0xFF
            ale, psen, p2 = uo >> ALE - 8 & 1, uo >> PSEN - 8 & 1, uo & 0xF
            self.check(now, {"ale": ale, "psen": psen, "p2": p2, "bus": int(dut.uio_out.value) if driven else None})
            latch = int(dut.uio.value) if ale else latch
            valid = valid + 1 if address == p2 << 8 | latch else 1          # clock cycles since the address came
            address = p2 << 8 | latch
            low, high = (0, high + 1) if psen else (low + 1, 0)             # and since /PSEN fell, or rose
            if low:
                byte = self.content.get(address, 0)
                dut.dev_out.value = byte if low >= T_RD and valid >= T_AD else byte ^ 0xFF
                dut.dev_oe.value = 0xFF
            elif high >= T_DR:
                dut.dev_oe.value = 0


@cocotb.test()
async def mcs48(dut):
    sent = fetches()
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=CLKDIV,
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, autopull=1, pull_thresh=24,
                                         in_shiftdir=0, autopush=1, push_thresh=16),
                 pinctrl=isa.pinctrl(set_count=0, out_count=12, out_base=BUS, in_base=BUS, sideset_base=ALE))
    await h.start()
    await ClockCycles(dut.clk, 200)
    rom = Rom(dut, dict(sent))
    cocotb.start_soon(rom.run())
    await h.record()
    got = []
    for i in range(0, FETCHES, 8):                          # four FIFO words: two addresses, then two instructions, in each
        a = [address for address, _ in sent[i:i + 8]]
        await h.push32([a[k] | a[k + 1] << 12 for k in range(0, 8, 2)])
        for word in await h.pop(4):
            got += [word >> 8 & 0xFF, word & 0xFF]
    await h.stop_recording()
    assert got == [byte for _, byte in sent], "the chip's own view of the instructions"
    cycles = {(b - a) * CLK_NS for a, b in zip(rom.rises, rom.rises[1:])}
    assert cycles == {TCY}, f"ALE should rise every {TCY} ns, without a pause: {cycles}"

    wires = {"ale": ALE, "psen": PSEN, **{f"d{k}": BUS + k for k in range(8)}, **{f"a{8 + k}": P20 + k for k in range(4)}}
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "mcs48", "wires": wires, "options": {}, "clock_hz": 10**9 // CLK_NS}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"romdata\t{address:04X}:{byte:02X}\n" for address, byte in sent))
