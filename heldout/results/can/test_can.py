# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""CAN 2.0: the chip sends data frames in both formats, and a second node on the bus checks and acknowledges them.

The specification is Bosch's "CAN Specification 2.0", part B (notes.md has the link). Section numbers are those of
the edition that NXP publishes.

The chip sends remote frames too, but sigrok's decoder can't read them: it takes as many data bytes as the DLC says,
and a remote frame has none (10.3.2). So they come after the recording, and only the second node checks them.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import Timer, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, host, isa

PROGRAM = asm.assemble_file(Path(__file__).with_name("can.pio"))[0]
BUS = 0                                   # lane pin 0, uio[0]: the one wire of the bus, with a pull-up
CLOCK_HZ = 40_000_000
CLKDIV = 4
BIT = 20 * CLKDIV                         # clock cycles: 500 kbit/s
FRAMES = 32                               # data frames, recorded
REMOTE = 8                                # remote frames, after the recording


def bits(value, n):
    return [value >> i & 1 for i in range(n - 1, -1, -1)]


def number(some_bits):
    return int("".join(map(str, some_bits)), 2)


def crc15(stream):
    """The shift register of section 10.3.1.5."""
    crc = 0
    for bit in stream:
        flip = bit ^ (crc >> 14)
        crc = (crc << 1) & 0x7FFF
        if flip:
            crc ^= 0x4599
    return crc


class Payload:
    """Hands out the payload: a field of n bits takes the next ceil(n / 8) bytes, big-endian, and keeps the lowest
    n bits. If the specification does not allow that value, it takes the next bytes."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, n, allowed=lambda value: True):
        while True:
            size = (n + 7) // 8
            value = int.from_bytes(self.data[self.at:self.at + size], "big") & ((1 << n) - 1)
            self.at += size
            assert self.at <= len(self.data), "the payload is too short"
            if allowed(value):
                return value


class Frame:
    """One message. Every field that the specification leaves open comes from the payload, in the order of the wire."""

    def __init__(self, take, rtr=0):
        self.rtr = rtr                                            # must be 0 in a data frame and 1 in a remote frame
        self.ident = take(11, lambda v: v >> 4 != 0x7F)           # the first 7 bits must not all be 1 (10.3.1.2)
        self.ide = take(1)                                        # 0: standard format, 1: extended format
        self.ext_ident = take(18) if self.ide else None
        self.dlc = take(4, lambda v: v <= 8)                      # other values are not permitted (10.3.1.3)
        self.data = bytes(take(8) for _ in range(0 if rtr else self.dlc))
        # the two parts that the host sends: up to IDE, and the rest. SRR must be 1, the reserved bits r1 and r0 0
        self.head = bits(self.ident, 11) + [1 if self.ide else rtr, self.ide]
        self.rest = (bits(self.ext_ident, 18) + [rtr, 0] if self.ide else []) + [0] + bits(self.dlc, 4)
        self.rest += [b for byte in self.data for b in bits(byte, 8)]
        self.crc = crc15([0] + self.head + self.rest)             # the start of frame counts too
        self.rest += bits(self.crc, 15)

    def to_fifo(self):
        """What the host pushes: the two parts as big-endian numbers in whole bytes."""
        return b"".join(number(p).to_bytes((len(p) + 7) // 8, "big") for p in (self.head, self.rest))

    def said(self):
        """What the decoder must say about a data frame: (class, text) in the order of the wire."""
        rtr = ("rtr", "Remote transmission request: data frame")
        out = [("sof", "Start of frame"), ("id", f"Identifier: {self.ident} ({self.ident:#x})")]
        if self.ide:
            out += [("srr", "Substitute remote request: 1"), ("ide", "Identifier extension bit: extended frame"),
                    ("ext-id", f"Extended Identifier: {self.ext_ident} ({self.ext_ident:#x})"), rtr,
                    ("reserved-bit", "Reserved bit 1: 0")]
        else:
            out += [rtr, ("ide", "Identifier extension bit: standard frame")]
        out += [("reserved-bit", "Reserved bit 0: 0"), ("dlc", f"Data length code: {self.dlc}")]
        out += [("data", f"Data byte {i}: 0x{byte:02x}") for i, byte in enumerate(self.data)]
        return out + [("crc-sequence", f"CRC-15 sequence: 0x{self.crc:04x}"), ("crc-delimiter", "CRC delimiter: 1"),
                      ("ack-slot", "ACK slot: ACK"), ("ack-delimiter", "ACK delimiter: 1"), ("eof", "End of frame")]


def messages():
    """The data frames, and the remote frames from the payload after them."""
    take = Payload(payload(RANDOMNESS, "can", 64 * (FRAMES + REMOTE))).take
    return [Frame(take) for _ in range(FRAMES)], [Frame(take, rtr=1) for _ in range(REMOTE)]


class Node:
    """The other device: a CAN node that receives. It has only the wire: it starts its own bit clock at the edge of
    each start of frame, samples every bit at 75 %, takes out the stuff bits, checks the CRC and every bit of fixed
    form, and pulls the bus low in the ACK slot."""

    BIT_NS = BIT * 25                                             # the simulated clock has 25 ns (harness.start)

    def __init__(self, dut):
        self.dut = dut
        self.heard = []                                           # each frame: its bits from start of frame to CRC
        self.stuff_bits = 0
        self.over = None                                          # when the last end of frame was over, in ns
        self.gaps = []                                            # bit times from there to the next start of frame

    def level(self):
        return int(self.dut.uio.value) >> BUS & 1

    async def sample(self):
        """The level at the next sample point."""
        await Timer(self.to_sample, "ns")
        self.to_sample = self.BIT_NS
        return self.level()

    async def stuff_bit(self):
        """After five equal bits: take out the opposite one that must follow."""
        if self.run == 5:
            bit = await self.sample()
            assert bit != self.last, "stuff error: six equal bits"
            self.last, self.run = bit, 1
            self.stuff_bits += 1

    async def receive(self, n):
        """The next n bits of the message, without stuff bits."""
        out = []
        for _ in range(n):
            await self.stuff_bit()
            bit = await self.sample()
            self.run = self.run + 1 if bit == self.last else 1
            self.last = bit
            out.append(bit)
        return out

    async def frame(self):
        self.to_sample, self.last, self.run = self.BIT_NS * 3 // 4, None, 0
        got = await self.receive(1 + 13)                          # start of frame, identifier, RTR or SRR, IDE
        if got[-1]:
            got += await self.receive(18 + 2)                     # identifier, RTR, r1
        rtr = got[-2]
        got += await self.receive(5)                              # r0, DLC
        got += await self.receive(0 if rtr else 8 * number(got[-4:]))
        crc = await self.receive(15)
        await self.stuff_bit()                                    # the CRC too may end with five equal bits
        assert number(crc) == crc15(got), "CRC error"
        assert await self.sample() == 1, "the CRC delimiter is not 1"
        await Timer(self.BIT_NS // 4, "ns")
        assert self.level() == 1, "the chip does not let go of the bus in the ACK slot"
        self.dut.dev_oe.value = 1 << BUS                          # pull it low: dev_out is 0
        await Timer(self.BIT_NS, "ns")
        self.dut.dev_oe.value = 0
        self.to_sample = self.BIT_NS * 3 // 4
        for what in ["ACK delimiter"] + 7 * ["end of frame"] + 3 * ["intermission"]:
            assert await self.sample() == 1, f"a 0 in the {what}"
        self.over = get_sim_time("ns") - 2.75 * self.BIT_NS
        self.heard.append(got + crc)

    async def listen(self, count):
        for _ in range(count):
            while self.level():
                await ValueChange(self.dut.uio)
            if self.over is not None:
                self.gaps.append((get_sim_time("ns") - self.over) / self.BIT_NS)
            await self.frame()


async def set_up(h):
    await h.load(PROGRAM, clkdiv=CLKDIV, entry="idle", execctrl=isa.execctrl(jmp_pin=BUS, wrap_top=0),
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, autopull=1, pull_thresh=8, in_shiftdir=0, autopush=1, push_thresh=1),
                 pinctrl=isa.pinctrl(out_count=1, out_base=BUS, set_count=1, set_base=BUS, in_base=BUS))
    # from here on direction 1 lets go of the wire; in this order it stays high on the way
    await h.force(0xE001)                                         # set pins, 1
    await h.force(0xE081)                                         # set pindirs, 1
    await h.write_reg(isa.REG_PAD_OEINV, 1 << BUS)
    await h.force(0xE000)                                         # set pins, 0
    await h.start()


async def send(h, frames):
    """Push each frame as soon as the chip has reported the one before. Returns the chip's words: 0 = acknowledged."""
    async def reported():
        while not (await h.status())["rx_not_empty"] & 1:
            pass
    words = []
    for k, frame in enumerate(frames):
        if k:
            await reported()
        todo = frame.to_fifo()
        await h.xfer(host.push8(todo[:4]))                        # first the new frame: the bus waits for it
        todo = todo[4:]
        if k:
            words += await h.pop(1)
        while todo:
            room = 4 - (await h.read_reg(isa.REG_FLEVEL) & 15)
            if room:
                await h.xfer(host.push8(todo[:room]))
                todo = todo[room:]
    await reported()
    return words + await h.pop(1)


@cocotb.test()
async def can(dut):
    frames, remote = messages()
    h = await start(dut)
    await set_up(h)
    node = Node(dut)
    await h.record(11 * BIT)                                      # a node joins the bus after 11 bits of 1
    listening = cocotb.start_soon(node.listen(FRAMES))
    words = await send(h, frames)
    await listening
    await h.stop_recording(BIT)
    on_the_wire = sum(1 + len(f.head + f.rest) + 10 for f in frames) + node.stuff_bits
    dut._log.info(f"{FRAMES} data frames, {sum(f.ide for f in frames)} of them extended: {on_the_wire} bits on the wire, "
                  f"{node.stuff_bits} of them stuff bits; {h.fifo_bits} bits from the host; "
                  f"{min(node.gaps)} to {max(node.gaps)} bits between frames")

    listening = cocotb.start_soon(node.listen(REMOTE))
    words += await send(h, remote)
    await listening
    assert node.heard == [[0] + f.head + f.rest for f in frames + remote], "the other node heard something else"
    assert words == [0] * (FRAMES + REMOTE), "the chip did not see every acknowledge"
    assert await h.read_reg(isa.REG_FDEBUG) & 0x00FF00FF == 0, "a FIFO lost a word"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0

    (OUT / "plan.json").write_text(json.dumps({"decoder": "can", "wires": {"can_rx": BUS}, "clock_hz": CLOCK_HZ,
                                               "options": {"nominal_bitrate": CLOCK_HZ // BIT}}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{text}\n" for f in frames for c, text in f.said()))
