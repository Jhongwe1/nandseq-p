# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""LPC: the chip is the host and runs bus cycles on a peripheral that the bench plays.

The recording holds I/O reads and memory reads without wait states, because sigrok's decoder reads no other cycles
(attempt 3 showed it: it takes a write for a read, and a second clock of SYNC for DATA). The program can do them. So
after the recording it runs as many cycles of all four kinds, with wait states, which only the peripheral checks.
Section numbers are those of Intel's LPC Interface Specification, revision 1.1.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ValueChange

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

CYCLES = 32                                                      # in the recording, and again after it
LCLK, LFRAME, LRESET = 8, 9, 10                                  # lane pins; LAD[3:0] are lane pins 0-3
WIRES = {"lframe": LFRAME, "lclk": LCLK, "lad0": 0, "lad1": 1, "lad2": 2, "lad3": 3, "lreset": LRESET}
CLOCK, HOST, RESET = asm.assemble_file(Path(__file__).with_name("lpc.pio"))

# CYCTYPE + DIR (4.2.1.2): bit 2 memory, bit 1 write. The other values are DMA, another message, or reserved
KINDS = {0b0000: "I/O read", 0b0010: "I/O write", 0b0100: "Memory read", 0b0110: "Memory write"}
READS = [0b0000, 0b0100]
READY, SHORT_WAIT, LONG_WAIT, ERROR = 0b0000, 0b0101, 0b0110, 0b1010      # SYNC (4.2.1.8)


class Fields:
    """The payload as fields: n bits take the next ceil(n / 8) bytes, big-endian, and keep the lowest n bits.
    A value that is not allowed is dropped, and the next bytes are taken."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, bits, allowed=None):
        while True:
            end = self.at + (bits + 7) // 8
            assert end <= len(self.data), "the payload is used up"
            value = int.from_bytes(self.data[self.at:end], "big") & ((1 << bits) - 1)
            self.at = end
            if allowed is None or value in allowed:
                return value


class Cycle:
    """One message, its open fields in the order of the wire. The peripheral decides SYNC and a read's DATA."""

    def __init__(self, fields, recorded):
        self.kind = fields.take(4, READS if recorded else KINDS)
        self.memory, self.write = self.kind >> 2 & 1, self.kind >> 1 & 1
        self.addr = fields.take(32 if self.memory else 16)
        if self.write:
            self.data = fields.take(8)
        self.sync = [fields.take(4, (READY, ERROR) if recorded else (READY, ERROR, SHORT_WAIT, LONG_WAIT))]
        while self.sync[-1] in (SHORT_WAIT, LONG_WAIT):          # it may not change its mind about the wait code,
            full = self.sync[-1] == SHORT_WAIT and len(self.sync) == 8       # and short waits end after 8 clocks
            self.sync.append(fields.take(4, (READY, ERROR) if full else (READY, ERROR, self.sync[-1])))
        if not self.write:
            self.data = fields.take(8)

    def words(self):
        """What the host sends: CYCTYPE+DIR, ADDR and a write's DATA, one after the other, in whole words."""
        bits = f"{self.kind:04b}" + (f"{self.addr:032b}" if self.memory else f"{self.addr:016b}")
        bits += f"{self.data:08b}" if self.write else ""
        return [int(bits[i:i + 32].ljust(32, "0"), 2) for i in range(0, len(bits), 32)]

    def said(self):
        """What the decoder must say about a read, in the order of the wire."""
        return [("start", "Start of cycle for a target"),
                ("cycle-type", f"Cycle type: {KINDS[self.kind]}"),
                ("addr", f"Address: 0x{self.addr:0{8 if self.memory else 4}x}"),
                ("tar1", "TAR, cycle 0: 1111"), ("tar1", "TAR, cycle 1: 1111"),
                ("sync", f"SYNC, cycle 0: {self.sync[0]:04b}"),
                ("data", f"DATA: 0x{self.data:02x}"),
                ("tar2", "TAR, cycle 0: 1111"), ("tar2", "TAR, cycle 1: 1111")]


class Peripheral:
    """The other device. It takes the levels from just before LCLK rises, and changes what it drives just after. It
    fails the test if the chip drives LAD when it may not, or does not when it must."""

    def __init__(self, dut, cycles):
        self.dut, self.cycles, self.done = dut, cycles, 0

    def look(self):
        out = int(self.dut.uo_out.value)
        return out >> (LCLK - 8) & 1, out >> (LFRAME - 8) & 1, int(self.dut.uio.value) & 15, int(self.dut.uio_oe.value) & 15

    async def clock(self, chip_drives):
        """The next rising edge of LCLK: LFRAME# and LAD."""
        now = (1, 0, 0, 0)
        while True:
            await FallingEdge(self.dut.clk)
            before, now = now, self.look()
            if now[0] and not before[0]:
                assert before[3] == (15 if chip_drives else 0), f"the chip drives LAD {before[3]:04b}"
                return before[1:3]

    async def digit(self):
        lframe, lad = await self.clock(chip_drives=True)
        assert lframe, "LFRAME# is low in the middle of a cycle"
        return lad

    async def drive(self, lad):
        """Drive LAD, or let go of it (None), for one clock."""
        self.dut.dev_out.value, self.dut.dev_oe.value = lad or 0, 0 if lad is None else 15
        assert await self.clock(chip_drives=False) == (1, 15 if lad is None else lad)

    async def run(self):
        for cycle in self.cycles:
            await ValueChange(self.dut.uio_oe)                   # it sleeps until the chip drives LAD
            assert await self.clock(chip_drives=True) == (0, 0b0000), "START"
            kind = await self.digit()
            addr = 0
            for _ in range(8 if kind & 4 else 4):
                addr = addr << 4 | await self.digit()
            if kind & 2:
                data = await self.digit()
                data |= await self.digit() << 4
                assert data == cycle.data, f"DATA {data:02x}, not {cycle.data:02x}"
            assert (kind, addr) == (cycle.kind, cycle.addr), f"{kind:04b} {addr:x}, not {cycle.kind:04b} {cycle.addr:x}"
            assert await self.digit() == 15, "TAR, first clock"
            await self.drive(None)
            for code in cycle.sync:
                await self.drive(code)
            if not cycle.write:
                await self.drive(cycle.data & 15)
                await self.drive(cycle.data >> 4)
            await self.drive(15)
            await self.drive(None)
            self.done += 1


@cocotb.test()
async def lpc(dut):
    fields = Fields(payload(RANDOMNESS, "lpc", 4096))
    cycles = [Cycle(fields, recorded=k < CYCLES) for k in range(2 * CYCLES)]
    h = await start(dut)
    await h.load(CLOCK, lane=0, pinctrl=isa.pinctrl(set_count=1, set_base=LCLK))
    await h.load(HOST, lane=1, offset=len(CLOCK.words), pinctrl=isa.pinctrl(
        out_count=4, out_base=0, in_base=0, set_count=1, set_base=LRESET, sideset_base=LFRAME))
    peripheral = Peripheral(dut, cycles)
    playing = cocotb.start_soon(peripheral.run())
    await h.start(0b01)                                          # LCLK runs before LRESET# goes high (section 9)
    for instruction in RESET.words:
        await h.force(instruction, lane=1)
    await h.start(0b10)
    await h.record()
    for k, cycle in enumerate(cycles):
        if k == CYCLES:
            await h.stop_recording()
        await h.push32(cycle.words(), lane=1)
        while not (await h.status())["rx_not_empty"] >> 1 & 1:
            assert not playing.done() or playing.result() is None
        answer = (await h.pop(1, lane=1))[0]
        assert answer >> 20 == (0xFF if cycle.write else cycle.data) << 4 | cycle.sync[-1], f"cycle {k}: {answer:08x}"
        assert peripheral.done == k + 1
    await playing
    await ClockCycles(dut.clk, 100)
    assert int(dut.uio_oe.value) & 15 == 0 and await h.read_reg(isa.REG_NSDEBUG) == 0
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "lpc", "wires": WIRES, "options": {}, "clock_hz": 40_000_000}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for cycle in cycles[:CYCLES] for c, t in cycle.said()))
