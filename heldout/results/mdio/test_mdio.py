# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""MDIO, sent by the chip: 24 register accesses on the management bus of Ethernet (IEEE 802.3, Clauses 22 and 45).

mdio.pio is the station, on lane 0. The test is its host, and it plays the devices on the bus, which answer
the reads. The message is a frame: ST, OP, two addresses, DATA. All of it comes from the payload.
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

PROGRAM = asm.assemble_file(HERE / "mdio.pio")[0]
CLK_HZ, CLK_NS = 40_000_000, 25
CLKDIV = 4                                      # 4 ticks a bit: MDC at 2.5 MHz, the most that the standard allows
MDIO, MDC = 0, 8                                # uio[0], uo_out[0]
ACCESSES = 24

CLAUSE_22, CLAUSE_45 = 0b01, 0b00               # ST
OPS = {CLAUSE_22: {0b01: "WRITE", 0b10: "READ"},
       CLAUSE_45: {0b00: "ADDR", 0b01: "WRITE", 0b10: "READINC", 0b11: "READ"}}
CLASSES = ["bit-val", "frame", "decode"]        # the compared ones, in the order of pool.csv


def field(data, bits, allowed=None):
    """The next field of a message: the next bytes of the payload, big-endian, and of them the lowest bits."""
    while True:
        value = int.from_bytes([next(data) for _ in range((bits + 7) // 8)], "big") & ((1 << bits) - 1)
        if allowed is None or value in allowed:
            return value


def messages(data):
    """The frames, [(ST, OP, PHYAD or PRTAD, REGAD or DEVAD, DATA)], each field in the order of the wire.

    ST says which clause. An access of Clause 22 is one frame. Clause 45 has more registers than fit into a
    frame, so an access is two: one that gives the device the address of a register, and one that writes or
    reads that register. Each device keeps its own address (45.3), so the second frame goes where the first
    one went, and its ST, PRTAD and DEVAD are not open."""
    frames = []
    for _ in range(ACCESSES):
        st = field(data, 2, OPS)
        if st == CLAUSE_22:
            frames.append((st, field(data, 2, OPS[st]), field(data, 5), field(data, 5), field(data, 16)))
        else:
            port, device = field(data, 5), field(data, 5)
            frames.append((st, 0b00, port, device, field(data, 16)))
            frames.append((st, field(data, 2, (0b01, 0b10, 0b11)), port, device, field(data, 16)))
    return frames


def is_read(frame):
    return frame[1] >> 1                        # OP's first bit, in both clauses


def word(frame):
    """What the host sends for a frame. DATA of a read is not the host's to send."""
    st, op, first, second, data = frame
    return st << 30 | op << 28 | first << 23 | second << 18 | (0 if is_read(frame) else data << 2)


def expected(frames):
    """What the decoder has to say, [(class, text)]. A bit covers one clock of MDC, a field its bits, and the
    summary of a frame all of it, from PRE to DATA; the order is then that of judge.py."""
    said, register = [], None
    for n, (st, op, first, second, data) in enumerate(frames):
        at = 65 * n                             # 32 ones, 32 bits, one clock of IDLE
        bits = f"{'1' * 32}{st:02b}{op:02b}{first:05b}{second:05b}10{data:016b}1"
        said += [(at + i, at + i + 1, "bit-val", bit) for i, bit in enumerate(bits)]
        name, a, b = OPS[st][op], *(("PHYAD", "REGAD") if st == CLAUSE_22 else ("PRTAD", "DEVAD"))
        for begin, end, text in ((0, 32, "PRE #32"), (32, 34, f"ST (Clause {22 if st == CLAUSE_22 else 45})"),
                                 (34, 36, f"OP: {name}"), (36, 41, f"{a}: {first:02d}"), (41, 46, f"{b}: {second:02d}"),
                                 (46, 48, "TA"), (48, 64, f"DATA: {data:04X}")):
            said.append((at + begin, at + end, "frame", text))
        if name == "ADDR":
            register = data                     # no summary yet: it comes with the frame that uses the address
            continue
        where = f"ADDR: {register:04X} " if st == CLAUSE_45 else ""
        what = f"{'READ: ' if is_read((st, op)) else 'WRITE:'} {data:04X}"
        said.append((at, at + 64, "decode", f"{where}{what} {a}: {first:02d} {b}: {second:02d}"))
    said.pop(max(i for i, s in enumerate(said) if s[2] == "bit-val"))      # the last IDLE: no clock follows to end it
    said.sort(key=lambda s: (s[0], s[1], CLASSES.index(s[2])))
    return [(c, text) for _, _, c, text in said]


class Devices:
    """Every PHY of Clause 22 and every MMD of Clause 45 on the two wires. All they know is the standard: they wait
    for 32 ones, take the 32 bits from the first zero on, and in a read they drive the second bit of TA and DATA.

    A device changes MDIO 0 to 300 ns after MDC rises (22.3.4). These take one clock cycle, the least that the
    recording can show, and 12 cycles, which is 300 ns, in turn."""

    def __init__(self, dut, answers):
        self.dut, self.answers = dut, iter(answers)
        self.heard = []

    def mdc(self):
        return int(self.dut.uo_out.value) >> (MDC - 8) & 1

    async def rise(self):
        """Wait until MDC rises; the level of MDIO at that moment."""
        while self.mdc():
            await FallingEdge(self.dut.clk)
        while not self.mdc():
            await FallingEdge(self.dut.clk)
        return int(self.dut.uio.value) >> MDIO & 1

    async def drive(self, level, delay):
        """Change MDIO so that the recorder sees it `delay` samples after MDC rose. None lets go of the wire."""
        for _ in range(delay - 1):
            await FallingEdge(self.dut.clk)
        self.dut.dev_out.value = (level or 0) << MDIO
        self.dut.dev_oe.value = (level is not None) << MDIO

    async def run(self):
        while True:
            ones = 0
            while (bit := await self.rise()) or ones < 32:
                ones = ones + 1 if bit else 0
            bits, delay = [0], 12 if len(self.heard) % 2 else 1
            for n in range(1, 32):
                if n == 15 and bits[2]:                         # a read, and the first bit of TA has gone by
                    answer = next(self.answers)
                if n >= 15 and bits[2]:
                    await self.drive(answer >> (31 - n) & 1, delay)       # TA's zero, then DATA from bit 15 down
                bits.append(await self.rise())
            if bits[2]:
                await self.drive(None, delay)
            value = int("".join(map(str, bits)), 2)
            assert value >> 16 & 3 == 0b10, f"TA is {value >> 16 & 3:02b}"
            self.heard.append((value >> 30, value >> 28 & 3, value >> 23 & 31, value >> 18 & 31, value & 0xFFFF))


async def keep_time(dut):
    """Stop the test if the chip breaks a time of the standard. MDC: high and low for 160 ns or more, and 400 ns or
    more from rise to rise (22.2.2.11). MDIO, when the chip moves it: 10 ns or more away from a rise (22.3.4)."""
    now, rose, fell, moved, last = 0, -1000, -1000, -1000, None
    while True:
        await FallingEdge(dut.clk)
        now += CLK_NS
        oe = int(dut.uio_oe.value) >> MDIO & 1
        this = int(dut.uo_out.value) >> (MDC - 8) & 1, oe, oe and int(dut.uio_out.value) >> MDIO & 1
        if last and this[1:] != last[1:]:
            moved = now
            assert now - rose >= 10, f"MDIO moves {now - rose} ns after MDC rises"
        if last and this[0] > last[0]:
            assert now - fell >= 160 and now - rose >= 400, f"MDC low for {now - fell} ns, period {now - rose} ns"
            assert now - moved >= 10, f"MDIO moves {now - moved} ns before MDC rises"
            rose = now
        if last and this[0] < last[0]:
            assert now - rose >= 160, f"MDC high for {now - rose} ns"
            fell = now
        last = this


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def mdio(dut):
    frames = messages(iter(payload(RANDOMNESS, "mdio", 4096)))
    h = await start(dut)
    devices = Devices(dut, [f[4] for f in frames if is_read(f)])
    cocotb.start_soon(devices.run())
    cocotb.start_soon(keep_time(dut))
    await h.load(PROGRAM, clkdiv=CLKDIV, pinctrl=isa.pinctrl(
        out_count=1, set_count=1, out_base=MDIO, set_base=MDIO, in_base=MDIO, sideset_base=MDC))
    await h.start()
    await ClockCycles(dut.clk, 100)
    await h.record()
    for i in range(0, len(frames), 4):                          # as many as the FIFO holds
        await h.push32([word(f) for f in frames[i:i + 4]])
        for f in frames[i:i + 4]:
            while not (await h.status())["rx_not_empty"] & 1:
                pass
            got = (await h.pop(1))[0]
            assert got == f[4], f"the chip heard {got:05x}, not TA's 0 and {f[4]:04x}"
    await h.stop_recording()
    assert devices.heard == frames, "the devices heard other frames"
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "mdio", "wires": {"mdc": MDC, "mdio": MDIO}, "options": {}, "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{text}\n" for c, text in expected(frames)))
