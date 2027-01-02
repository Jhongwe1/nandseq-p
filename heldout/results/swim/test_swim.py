# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""SWIM, the one-wire debug port of ST's STM8 microcontrollers: the chip is the debug tool (ST's manual UM0470).

swim.pio does the protocol. This file sets the chip up, gives it the fields of each message, takes the bytes that
a read brings back, and plays the device on the other end of the wire.
"""
import json
import sys
from collections import namedtuple
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

CLK_HZ = 40_000_000
WIRE = 0                                                    # uio[0]
COMMANDS, BYTES, READ, ENTER = range(4)                     # the lanes
SEND, RECEIVE, ENTRY = asm.assemble_file(Path(__file__).with_name("swim.pio"))
SRST, ROTF, WOTF = range(3)                                 # UM0470 table 1
NAMES = {SRST: "system reset", ROTF: "read on-the-fly", WOTF: "write on-the-fly"}

Message = namedtuple("Message", "command count address data", defaults=(0, 0, b""))


# ------------------------------------------------------------------------------------------ the messages
def messages(randomness, number=16):
    """A message is one command with all that belongs to it. Every field comes from the payload, in the order of the
    wire: command, byte count, address, data. The data of a read is what the device has at that address."""
    data = iter(payload(randomness, "swim", 8192))

    def field(bits, allowed=lambda value: True):
        while True:
            value = int.from_bytes(bytes(next(data) for _ in range((bits + 7) // 8)), "big") & ((1 << bits) - 1)
            if allowed(value):
                return value

    out = []
    for _ in range(number):
        command = field(3, NAMES.__contains__)              # the other five codes are reserved
        if command == SRST:
            out.append(Message(SRST))
        else:
            count, address = field(8, lambda n: n > 0), field(24)         # "from 1 to 255"
            out.append(Message(command, count, address, bytes(field(8) for _ in range(count))))
    return out


def said(sent):
    """What the decoder must say. Every frame is a header (0 from the tool, 1 from the device), its bits, their
    parity and an acknowledge. A text about a field starts together with the first bit of that field.

    The manual defines a synchronization frame as a low of 128 SWIM clocks, which is 16 us. The low that opens the
    entry sequence is 16 us long too, so on the wire it is one, and the decoder must say so: once for the chip's,
    then the pulses, then once for the device's answer."""
    out = [("enterseq", t) for t in ("synchronization frame", "enter sequence", "synchronization frame")]

    def frame(header, value, bits, *text):
        ones = [value >> k & 1 for k in range(bits - 1, -1, -1)]
        out.extend([("bit", f"{header}"), ("bit", f"{ones[0]}"), *text])
        out.extend(("bit", f"{b}") for b in (*ones[1:], sum(ones) % 2, 1))
        out.append(("ack", "ack"))

    for m in sent:
        frame(0, m.command, 3, ("cmd", NAMES[m.command]))
        if m.command == SRST:
            continue
        frame(0, m.count, 8, ("bytes", f"byte count 0x{m.count:02x}"))
        frame(0, m.address >> 16, 8, ("address", f"address 0x{m.address:06x}"))
        frame(0, m.address >> 8 & 0xFF, 8)
        frame(0, m.address & 0xFF, 8)
        header, kind = (0, "data-write") if m.command == WOTF else (1, "data-read")
        for b in m.data:
            frame(header, b, 8, (kind, f"0x{b:02x}"))
    return out


# -------------------------------------------------------------------------------------------- the device
class Device:
    """The SWIM module of an STM8, as far as the wire shows it, with a clock of its own. It checks what the chip does
    against the manual: the entry sequence, every low time, the length of the bits, the header and the parity of
    every frame. It notes the messages in `heard`. `memory` has the bytes that reads will find, in order, and
    `refuse` says for one frame after the other whether to refuse it."""

    def __init__(self, dut, memory=b"", refuse=(), clock_ns=125.0):
        self.dut, self.memory, self.refuse, self.clock = dut, iter(memory), iter(refuse), clock_ns
        self.edge = 0.0                                     # when the last bit began, in ns
        self.heard, self.refused = [], 0

    async def level(self, wanted):
        """Wait for this level of the wire, and return the time."""
        while (int(self.dut.uio.value) >> WIRE & 1) != wanted:
            await ValueChange(self.dut.uio)
            await ReadOnly()                                # the simulator can show other levels before it settles
        return get_sim_time("ns")

    async def pull(self, at, clocks):
        """Pull the wire low at a time, for so many SWIM clocks."""
        self.edge = max(at, get_sim_time("ns") + 1)
        await Timer(round((self.edge - get_sim_time("ns")) * 1000), unit="ps")
        self.dut.dev_oe.value = 1 << WIRE
        await Timer(round(clocks * self.clock * 1000), unit="ps")
        self.dut.dev_oe.value = 0
        await self.level(1)

    async def bit(self):
        """The tool's next bit. At low speed table 3 of the manual allows 20 % on the low times."""
        self.edge = await self.level(0)
        low = (await self.level(1) - self.edge) / self.clock
        assert 1.6 <= low <= 2.4 or 16 <= low <= 24, f"low for {low} SWIM clocks"
        return int(low < 8.5)

    async def wake_up(self):
        """The entry sequence (3.2 of the manual), then the synchronization frame."""
        fell = await self.level(0)
        rose = await self.level(1)
        assert 16_000 <= rose - fell <= 16_500, f"the first low is {rose - fell} ns"
        for half in [500_000] * 4 + [250_000] * 4:
            for level in (0, 1):
                before, rose = rose, await self.level(level)
                assert abs((rose - before) / half - 1) < 0.01, f"{rose - before} ns, not {half}"
        await self.pull(rose + 20_000, 128)

    async def take(self, bits):
        """A frame from the tool: returns its bits as a number. If it is refused, the same must come again."""
        first = None
        while True:
            frame = []
            for k in range(bits + 2):
                before = self.edge
                frame.append(await self.bit())
                assert k == 0 or self.edge - before == 22 * 125, f"a bit of {self.edge - before} ns"
            assert frame[0] == 0 and sum(frame) % 2 == 0, f"header or parity: {frame}"
            assert first in (None, frame), f"{first} was refused, and {frame} came"
            first = frame
            no = next(self.refuse, False)
            await self.pull(self.edge + 22 * self.clock + 12, 20 if no else 2)     # 12: its clock is not in step
            if not no:
                return int("".join(map(str, frame[1:-1])), 2)
            self.refused += 1

    async def give(self, byte):
        """A frame to the tool, which must acknowledge it."""
        ones = [byte >> k & 1 for k in range(7, -1, -1)]
        self.edge += 12
        for b in (1, *ones, sum(ones) % 2):
            await self.pull(self.edge + 22 * self.clock, 2 if b else 20)
        parity = self.edge
        assert await self.bit() == 1, "the tool refuses"
        assert self.edge - parity >= 21 * self.clock, "the tool answers before the parity bit is over"

    async def listen(self):
        while True:
            command = await self.take(3)
            if command == SRST:
                self.heard.append(Message(SRST))
                continue
            count = await self.take(8)
            address = int.from_bytes([await self.take(8) for _ in range(3)], "big")
            data = bytearray()
            for _ in range(count):
                if command == WOTF:
                    data.append(await self.take(8))
                else:
                    data.append(next(self.memory))
                    await self.give(data[-1])
            self.heard.append(Message(command, count, address, bytes(data)))


# ---------------------------------------------------------------------------------------------- the host
async def set_up(h):
    """Load the programs, set the lanes, and let go of the wire without a glitch on it."""
    pins = isa.pinctrl(set_count=0, out_count=1, out_base=WIRE, sideset_base=WIRE, in_base=WIRE)
    for lane, bits, parity in ((COMMANDS, 3, 31), (BYTES, 8, 0)):       # STATUS: TX level < 31 always, < 0 never
        await h.load(SEND, lane, entry="idle", clkdiv=10, pinctrl=pins,
                     execctrl=isa.execctrl(jmp_pin=WIRE, wrap_top=0, status_sel=0, status_n=parity),
                     shiftctrl=isa.shiftctrl(out_shiftdir=0, pull_thresh=bits))
    at = len(SEND.words)
    await h.load(RECEIVE, READ, offset=at, clkdiv=5, pinctrl=pins,
                 execctrl=isa.execctrl(wrap_top=0, status_sel=2, status_n=0),                  # STATUS: IRQ flag 0
                 shiftctrl=isa.shiftctrl(in_shiftdir=0, autopush=1, push_thresh=10))
    at += len(RECEIVE.words)
    await h.load(ENTRY, ENTER, offset=at, clkdiv=323, pinctrl=isa.pinctrl(set_count=1, set_base=WIRE, in_base=WIRE))
    # its last instruction goes on at `answer` in swim_send
    await h.write_reg(isa.reg_sm(ENTER, isa.SM_EXECCTRL), isa.execctrl(
        jmp_pin=WIRE, wrap_top=at + len(ENTRY.words) - 1, wrap_bottom=SEND.symbol("answer")))
    await h.force(0xE001, ENTER)                            # set pins, 1
    await h.write_reg(isa.REG_PAD_OEINV, 1 << WIRE)         # the chip drives the pin, high
    await h.force(0xE081, ENTER)                            # set pindirs, 1: it lets go
    await h.force(0xE000, ENTER)                            # set pins, 0


async def pause(h):
    """Leave the SPI port alone for half a frame."""
    await Timer(500 * 25, unit="ns")
    await RisingEdge(h.dut.clk)


async def free(h):
    """Wait until every byte is sent and acknowledged: none is left in a TX FIFO, and the wire is free."""
    while await h.read_reg(isa.REG_FLEVEL) & (15 << 8 * COMMANDS | 15 << 8 * BYTES):
        await pause(h)
    while not await h.read_reg(isa.REG_IRQ) & 1:
        await pause(h)


async def send(h, m):
    """One message: the command to its lane, everything else to the other. Returns the bytes that come back."""
    await free(h)
    await h.xfer(host.push8([m.command << 5], COMMANDS))    # 3 bits, at the top of a FIFO entry
    if m.command == SRST:
        return b""
    out, room = bytes([m.count]) + m.address.to_bytes(3, "big") + (m.data if m.command == WOTF else b""), 4
    while True:
        await h.xfer(host.push8(out[:room], BYTES))
        out, room = out[room:], 0
        if not out:
            break
        while room < 2:
            await pause(h)
            room = 4 - (await h.read_reg(isa.REG_FLEVEL) >> 8 * BYTES & 15)
    back = bytearray()
    while m.command == ROTF and len(back) < m.count:
        await pause(h)
        ready = await h.read_reg(isa.REG_FLEVEL) >> 8 * READ + 4 & 15
        if ready >= min(2, m.count - len(back)):
            for word in await h.pop(ready, READ):           # each is a header, a byte and its parity
                assert word >> 9 == 1 and (word & 0x1FF).bit_count() % 2 == 0, f"{word:010b}"
                back.append(word >> 1 & 0xFF)
    return bytes(back)


async def session(h, sent):
    """All the messages. The bytes of a read must be what the device has."""
    for m in sent:
        assert await send(h, m) == (m.data if m.command == ROTF else b""), "what the chip read"
    await free(h)
    assert await h.read_reg(isa.REG_NSDEBUG) == 0


def in_memory(sent):
    return b"".join(m.data for m in sent if m.command == ROTF)


# --------------------------------------------------------------------------------------------- the tests
@cocotb.test()
async def swim(dut):
    """The one that is recorded and judged."""
    sent = messages(RANDOMNESS)
    h = await start(dut)
    device = Device(dut, in_memory(sent))

    async def play():
        await device.wake_up()
        await device.listen()
    cocotb.start_soon(play())
    await set_up(h)
    await h.start(0b1111)                                   # the wire goes low 323 cycles later
    await h.record()
    await session(h, sent)
    await h.stop_recording(4000)
    assert device.heard == sent, "what the device heard"
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "swim", "wires": {"swim": WIRE}, "options": {}, "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in said(sent)))


@cocotb.test()
@cocotb.parametrize(clock_ns=[120.0, 130.0])
async def refusing(dut, clock_ns):
    """Not recorded. The device refuses two frames in five, and its clock is 4 % fast or slow: the chip must send a
    refused frame until it is taken. The messages are cut to 3 bytes, and there is no entry sequence."""
    sent = [m._replace(count=min(m.count, 3), data=m.data[:3]) for m in messages(RANDOMNESS)]
    h = await start(dut)
    device = Device(dut, in_memory(sent), (b % 5 < 2 for b in payload(RANDOMNESS, "swim refuses", 1000)), clock_ns)
    await set_up(h)
    cocotb.start_soon(device.listen())
    await h.start(0b0111)
    await h.write_reg(isa.REG_IRQ_FORCE, 1)                 # the wire is free: lane 3 would say so
    await session(h, sent)
    assert device.heard == sent and device.refused >= 10, f"{device.refused} refused"
