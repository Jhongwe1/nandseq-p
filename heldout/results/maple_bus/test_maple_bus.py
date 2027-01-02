# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Maple bus, the serial bus between the SEGA Dreamcast and its controllers.

The chip is the console and sends 16 frames. The bench is the device that each frame is addressed to: it hears the
frame, checks it and answers on the same two wires. Every field that the specification leaves open comes from the
payload. "The patent" below is US 6,324,603 B1, SEGA's own description of the bus.
"""
import json
from functools import reduce
from operator import xor
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from harness import OUT, RANDOMNESS, payload, start
import test as chip  # test/test.py
from nandseq import asm, host, isa

PROGRAM = asm.assemble_file(Path(__file__).with_name("maple_bus.pio"))[0]
SDCKB, SDCKA = 0, 1          # uio[0], uio[1]: two-way pins, because the other device answers on the same wires
CLKDIV = 5                   # 4 ticks of 125 ns a bit: 2 Mbit/s, the fastest that the bus allows
PINS = isa.pinctrl(set_count=1, set_base=SDCKB, out_count=2, out_base=SDCKB, sideset_base=SDCKA)
MESSAGES = 16
chip.SPI_HALF = 4            # the host's SCK at clk/8, the fastest that docs/info.md allows: no frame waits for the host

# The patent's command reference (columns 79-83): how many data words a command of the console may have. 0Eh is from
# Comstedt's list. The patent lets the console use all other codes from 01h to FEh too: a device that doesn't know
# one answers Command Unknown.
WORDS = {0x01: [0], 0x02: [0], 0x03: [0], 0x04: [0], 0x09: [1], 0x0A: [2], 0x0B: [2], 0x0C: range(2, 256), 0x0D: [2],
         0x0E: range(2, 256)}
# Not the console's: the answers of a device, and FCh, which asks for a damaged frame again (none is damaged here)
WORDS |= {code: [] for code in (0x05, 0x06, 0x07, 0x08, 0xF9, 0xFA, 0xFB, 0xFC, 0xFD, 0xFE)}
# What a device answers to each: (code, data words). Device Status, Device All Status, Device Reply
ANSWERS = {0x01: (0x05, 28), 0x02: (0x06, 28), 0x03: (0x07, 0), 0x04: (0x07, 0)}
# 09h-0Eh name a function of the device. Here the name is random, so it has no such function: Function Type Unknown
ANSWERS |= {code: (0xFE, 0) for code in range(0x09, 0x0F)}
COMMAND_UNKNOWN = (0xFD, 0)


class Draw:
    """The payload, field by field, in the order of the wire. Every field of a frame is a byte or a row of bytes."""

    def __init__(self):
        self.data, self.at = payload(RANDOMNESS, "maple_bus", 1 << 16), 0

    def byte(self, allowed=range(256)):
        while True:
            self.at += 1
            if self.data[self.at - 1] in allowed:
                return self.data[self.at - 1]


def frame(draw, size, source, dest, command):
    """The bytes of a frame in the order of the wire. The checksum is the exclusive OR of all bytes before it."""
    body = [size, source, dest, command, *(draw.byte() for _ in range(4 * size))]
    return bytes([*body, reduce(xor, body)])


def request(draw):
    """The next frame of the console."""
    size = draw.byte()                                                            # 0 to 255 words of data
    source = draw.byte([port << 6 for port in range(4)])                          # the console's port, A to D
    dest = draw.byte([source | unit for unit in (0x20, 1, 2, 4, 8, 16)])          # a device on it, or a unit in the device
    command = draw.byte([c for c in range(0x01, 0xFF) if size in WORDS.get(c, range(256))])
    return frame(draw, size, source, dest, command)


def answer(draw, heard):
    """What the device that `heard` is addressed to must answer."""
    _, console, me, command = heard[:4]
    code, size = ANSWERS.get(command, COMMAND_UNKNOWN)
    if me & 0x20:                                                                 # the device itself, not a unit in it:
        me = draw.byte([me | units for units in range(32)])                       # it also says which units it holds
    return frame(draw, size, me, console, code)


class Device:
    """The other device on the two wires."""

    def __init__(self, dut):
        self.dut = dut

    async def change(self, before):
        """Wait until a wire changes: the new levels of SDCKA and SDCKB."""
        while True:
            await self.dut.uio.value_change
            await FallingEdge(self.dut.clk)
            wires = int(self.dut.uio.value)
            now = wires >> SDCKA & 1, wires >> SDCKB & 1
            if now != before:
                assert now[0] == before[0] or now[1] == before[1], "both wires changed at once"
                return now

    async def hear(self):
        """One frame, by the patent's rules (column 36): its bytes, the checksum included."""
        (a, b), falls_a, falls_b, clock, bits = (1, 1), 0, 0, None, []
        while True:
            (was_a, was_b), (a, b) = (a, b), await self.change((a, b))
            if a < was_a:                                   # SDCKA falls. Count it, until SDCKB falls
                falls_a, falls_b = falls_a + 1, 0
                if clock == SDCKA:
                    bits.append(b)
                    clock = SDCKB
            elif b < was_b:                                 # SDCKB falls
                falls_a, falls_b = 0, falls_b + 1
                if clock == SDCKB:
                    bits.append(a)
                    clock = SDCKA
            elif a > was_a and falls_b == 4:                # START: SDCKB fell 4 times while SDCKA was low
                clock, bits = SDCKA, []
            elif b > was_b and falls_a == 2:                # END: SDCKA fell twice while SDCKB was low
                assert len(bits) % 8 == 1, f"{len(bits)} bits"     # the first of the two falls looks like a bit
                return int("".join(map(str, bits[:-1])), 2).to_bytes(len(bits) // 8, "big")

    async def say(self, data, step=10):
        """Send one frame: one level after the other, 250 ns each, which is how fast real controllers send."""
        levels = [(0, 1), *4 * [(0, 0), (0, 1)], (1, 1)]                          # START, as (SDCKA, SDCKB)
        for byte in data:
            for k in (7, 5, 3, 1):
                x, y = byte >> k & 1, byte >> k - 1 & 1
                levels += [(1, 0), (1, x), (0, x), (0, 1), (y, 1), (y, 0)]        # SDCKA clocks x, then SDCKB clocks y
        levels += [(1, 0), (1, 1), (1, 0), (0, 0), (1, 0), (0, 0), (1, 0), (1, 1)]                     # END
        for a, b in levels:
            self.dut.dev_out.value = a << SDCKA | b << SDCKB
            self.dut.dev_oe.value = 1 << SDCKA | 1 << SDCKB
            await ClockCycles(self.dut.clk, step)
        self.dut.dev_oe.value = 0


async def send(h, data):
    """The host's whole part: the bytes of the frame, as the TX FIFO takes them."""
    async def room():
        return isa.FIFO_DEPTH - (await h.read_reg(isa.REG_FLEVEL) & 15)
    words = [int.from_bytes(data[i:i + 4], "big") for i in range(0, len(data) - 1, 4)]
    while words:
        if free := await room():
            await h.push32(words[:free])
            words = words[free:]
    while not await room():
        pass
    await h.xfer(host.push8(data[-1:]))                     # the checksum


def annotations(data):
    """What sigrok must say about one frame."""
    names = [("size", "Size"), ("source", "SrcAP"), ("dest", "DstAP"), ("command", "Cmd"),
             *[("data", "Data")] * (len(data) - 5), ("checksum", "Cksum")]
    return [("start", "Start pattern"), *((c, f"{name}: {byte:02X}") for (c, name), byte in zip(names, data)),
            ("end", "End pattern")]


@cocotb.test(timeout_time=100, timeout_unit="ms")           # 16 of the longest frames and their answers take 75 ms
async def maple_bus(dut):
    draw, device, expected = Draw(), Device(dut), []
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=CLKDIV, pinctrl=PINS)
    await h.start()
    await h.record()
    for _ in range(MESSAGES):
        sent = request(draw)
        hearing = cocotb.start_soon(device.hear())
        await send(h, sent)
        heard = await hearing
        assert heard == sent, f"the device heard {heard.hex()}, not {sent.hex()}"
        reply = answer(draw, heard)
        await ClockCycles(dut.clk, 200)                     # 5 us. A device has 1 ms to answer
        await device.say(reply)
        expected += annotations(sent) + annotations(reply)
    await h.stop_recording()
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "maple_bus", "wires": {"sdcka": SDCKA, "sdckb": SDCKB}, "options": {}, "clock_hz": chip.CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))
