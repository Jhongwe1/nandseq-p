# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""T55xx: the chip is an RFID reader and sends commands to an Atmel T5557 tag. "Figure", "Table" and "page" are
those of the T5557 datasheet, Rev. 4517G.

One message is one command (Figure 11). Every field that the datasheet leaves open comes from the payload. The
host pushes the bits of the command and nothing else; t55xx.pio makes the 125 kHz field and the gaps in it. The
bench plays the other device, the tag, which only listens on this wire: it must take the same commands, with every
time inside Table 2.
"""
import json
from itertools import groupby
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, host, isa

GATE, COIL = 8, 9                       # lane pins: uo_out[0], from lane 0 to lane 1, and uo_out[1], the wire
CLOCK_HZ = 250_000                      # the same programs run at 40 MHz, with CLKDIV 320 and 160 instead of 2 and 1
FC = CLOCK_HZ // 125_000                # clock cycles in a field clock, the unit of every time below
CYCLE_NS = 25                           # of the simulation: harness.start()

# The values of a configuration that Figure 3 defines; the others are reserved
RATE = [8, 16, 32, 40, 50, 64, 100, 128]                    # field clocks per bit, when the tag answers
MODULATION = {0b00000: "Direct", 0b00001: "PSK1", 0b00010: "PSK2", 0b00011: "PSK3", 0b00100: "FSK1", 0b00101: "FSK2",
              0b00110: "FSK1a", 0b00111: "FSK2a", 0b01000: "Manchester", 0b10000: "Biphase"}
SUBCARRIER = [2, 4, 8]                                      # field clocks; only for the PSK modulations


class Payload:
    def __init__(self, data):
        self.data = data

    def take(self, n, allowed=lambda value: True):
        """A field of n bits: the lowest bits of the next bytes. A value that is not allowed is passed over."""
        size = (n + 7) // 8
        while True:
            head, self.data = self.data[:size], self.data[size:]
            assert len(head) == size, "the payload is used up"
            value = int.from_bytes(head, "big") & ((1 << n) - 1)
            if allowed(value):
                return value


class Command:
    """`fields`: (the decoder's class, number of bits, value), in the order on the wire. `meaning`: what the data
    bits say to the tag: (first bit, last bit, text), counted from 1 as in the datasheet."""

    def __init__(self, fields, meaning=()):
        self.fields, self.meaning = fields, meaning
        self.bits = "".join(f"{value:0{n}b}" for _, n, value in fields)

    def to_host(self):
        """What the host pushes: the bits, with zeros in front to fill the first byte."""
        return int(self.bits, 2).to_bytes((len(self.bits) + 7) // 8, "big")

    def said(self):
        """What the decoder must say, in the judge's order: by first bit, by last bit, by class as in pool.csv. It
        writes hex without leading zeros, and names the fields of commands of 2, 38 and 70 bits only: of the
        wake-up (34) and the direct access (6) it gives the bits."""
        order = "bit_value start_gap write_mode_exit opcode lock data password address bitrate".split()
        form = {"opcode": "Opcode: {:02b}", "lock": "Lock: {}", "data": "Data: {:X}", "password": "Password: {:X}",
                "address": "Addr: {}"}
        notes = [(-1, -1, "start_gap", "Start gap")]
        notes += [(i, i, "bit_value", bit) for i, bit in enumerate(self.bits)]
        at = 0
        for name, n, value in self.fields if len(self.bits) in (2, 38, 70) else ():
            if name:
                notes.append((at, at + n - 1, name, form[name].format(value)))
            if name == "data":
                notes += [(at + first - 1, at + last - 1, "bitrate", text) for first, last, text in self.meaning]
            at += n
        end = len(self.bits)
        notes.append((end, end, "write_mode_exit", "Write mode exit"))
        return [(c, text) for _, _, c, text in sorted(notes, key=lambda x: (x[0], x[1], order.index(x[2])))]


def page(opcode):
    return opcode in (0b10, 0b11)       # page 0 and page 1 of the memory; 00 is the reset, 01 a test mode (page 8)


def configuration(take):
    """The 32 bits of block 0 and what they mean (Figure 3). Bits that the figure fixes are 0."""
    key, rate, modulation = take(4), take(3), take(5, MODULATION.__contains__)
    psk = MODULATION[modulation].startswith("PSK")          # then the rate has to be a multiple (Table 1, note 2)
    carrier = take(2, lambda v: v < 3 and not (psk and RATE[rate] % SUBCARRIER[v]))
    aor, max_block, pwd, st, por = take(1), take(3), take(1), take(1), take(1)
    data = (key << 28 | rate << 18 | modulation << 12 | carrier << 10 | aor << 9 | max_block << 5 | pwd << 4 | st << 3 | por)
    return data, [(1, 4, f"Safer Key: {key:X}"), (12, 14, f"Data Bit Rate: RF/{RATE[rate]}"),
                  (16, 20, f"Modulation: {MODULATION[modulation]}"), (21, 22, f"PSK-CF: RF/{SUBCARRIER[carrier]}"),
                  (23, 23, f"AOR: {aor}"), (25, 27, f"Max-Block: {max_block}"), (28, 28, f"PWD: {pwd}"),
                  (29, 29, f"ST-sequence terminator: {st}"), (32, 32, f"POR delay: {por}")]


def write(take, what, protected):
    """Standard or protected write (Figure 11): user data, or what the tag itself uses (Figure 4): its
    configuration in block 0 of page 0, or its password in block 7."""
    opcode = take(2, page) if what == "user data" else 0b10
    fields = [("opcode", 2, opcode)] + ([("password", 32, take(32))] if protected else []) + [("lock", 1, take(1))]
    if what == "configuration":
        (data, meaning), block = configuration(take), 0
    else:
        data = take(32)
        last = 2 if opcode & 1 else 7                       # page 1 has blocks 1 and 2 only
        block = 7 if what == "password" else take(3, lambda v: 1 <= v <= last)
        meaning = [(1, 32, f"Password: {data:X}")] if block == 7 else []
    return Command(fields + [("data", 32, data), ("address", 3, block)], meaning)


def wake_up(take):
    return Command([("opcode", 2, 0b10), ("password", 32, take(32))])


def direct_access(take):
    return Command([("opcode", 2, take(2, page)), (None, 1, 0), ("address", 3, take(3))])


def regular_read(take):
    return Command([("opcode", 2, take(2, page))])


def reset(take):
    return Command([("opcode", 2, 0b00)])


async def ready(h):
    """The lane is waiting for a command."""
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:
        pass


async def send(h, command):
    await ready(h)
    data, room = command.to_host(), isa.FIFO_DEPTH
    while data:                                              # up to 9 bytes: top the FIFO up
        if room:
            await h.xfer(host.push8(data[:room]))
            data = data[room:]
        room = isa.FIFO_DEPTH - (await h.read_reg(isa.REG_FLEVEL) & 15)


async def listen(dut, field):
    """One look at the coil in every field clock, from the first one on: is there a period of the field?"""
    def coil():
        return int(dut.uo_out.value) >> (COIL - 8) & 1
    while not coil():
        await FallingEdge(dut.clk)
    while True:
        field.append(coil())
        await Timer(FC * CYCLE_NS, "ns")


def tag(field):
    """The commands that a T5557 in normal write mode takes, as strings of bits (Table 2, pages 7 and 12)."""
    commands, bits = [], None                                # None: read mode
    for on, run in groupby(field):
        time = len(list(run))
        if not on:
            least, most = (10, 50) if bits is None else (8, 30)
            assert least <= time <= most, f"a gap of {time} field clocks"
            bits = bits or ""
        elif bits is None:
            assert time >= 375, "the tag needs 3 ms to start"
        elif time > 64:
            assert len(bits) in (70, 38, 34, 6, 2), f"a command of {len(bits)} bits"
            assert time >= 750, "programming a block takes up to 6 ms"
            commands.append(bits)
            bits = None
        else:
            assert 16 <= time <= 31 or 48 <= time <= 63, f"{time} field clocks between two gaps"
            bits += "0" if time <= 31 else "1"
    return commands


@cocotb.test()
async def t55xx(dut):
    take = Payload(payload(RANDOMNESS, "t55xx", 1024)).take
    commands = []
    for i, short in enumerate((wake_up, direct_access, regular_read, reset)):
        for protected in (False, True):
            commands += [write(take, "user data", protected), write(take, "configuration", protected)]
        commands += [write(take, "password", i % 2), short(take)]
    h = await start(dut)
    gaps, carrier = asm.assemble_file(Path(__file__).with_name("t55xx.pio"))
    await h.load(gaps, lane=0, clkdiv=FC, pinctrl=isa.pinctrl(set_count=1, set_base=GATE))
    await h.load(carrier, lane=1, offset=len(gaps.words), clkdiv=FC // 2,
                 pinctrl=isa.pinctrl(in_base=GATE, sideset_base=COIL))
    field = []
    cocotb.start_soon(listen(dut, field))
    await h.start(0b11)
    await ClockCycles(dut.clk, 100)                          # by now the field is on
    await h.record()
    for command in commands:
        await send(h, command)
    await ready(h)
    await h.stop_recording()
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << 24, "lane 0 has waited for data, and nothing else"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    assert tag(field) == [command.bits for command in commands]
    (OUT / "plan.json").write_text(json.dumps({"decoder": "t55xx", "wires": {"data": COIL},
                                               "options": {"em4100_decode": "off"}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{text}\n" for command in commands for c, text in command.said()))
