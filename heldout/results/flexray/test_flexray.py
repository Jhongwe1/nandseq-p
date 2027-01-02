# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""FlexRay: 32 frames on channel A at 10 Mbit/s, from one lane at 40 MHz. notes.md explains the protocol.

Section numbers are those of the FlexRay Protocol Specification 2.1 Rev. A.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
import test as chip  # noqa: E402  test/test.py
from nandseq import asm, isa  # noqa: E402

TXD = 8                          # lane pin, uo_out[0]; TxEN is the next one, uo_out[1]
BIT = 4                          # clock cycles
TSS, IDLE = 8, 16                # bits, as flexray.pio makes them
FRAMES = 32
STATIC_SLOTS = 31                # frame IDs up to here are in the static segment, as flexray.pio has it. 31 slots fit the
                                 # longest cycle (16 ms) with every static payload length; 63 do not


# ------------------------------------------------------------------ the message: chapter 4
def bits(value, n):
    """The n bits of a value, in the order in which they go on the wire."""
    return [value >> k & 1 for k in range(n - 1, -1, -1)]


def crc(message, size, init, polynomial):
    """4.5.1"""
    register = init
    for bit in message:
        top = register >> (size - 1)
        register = register << 1 & (1 << size) - 1
        if bit ^ top:
            register ^= polynomial
    return register


def messages(data, count):
    """The fields of `count` frames, from the test data. 4.2, 4.3, 5.3.2.2 and 5.3.3.2 say what a frame may hold."""
    data = iter(data)
    static_length = None

    def field(n, allowed=lambda value: True):
        while True:
            value = int.from_bytes(bytes(next(data) for _ in range((n + 7) // 8)), "big") & (1 << n) - 1
            if allowed(value):
                return value

    for _ in range(count):
        f = {"ppi": field(1)}                                      # before it comes the reserved bit, always 0
        f["nfi"] = field(1, lambda v: v or not f["ppi"])           # 0 is a null frame: it has no preamble
        f["sync"] = field(1)
        f["startup"] = field(1, lambda v: f["sync"] or not v)      # a startup frame is a sync frame
        only_static = f["sync"] or not f["nfi"]                    # no sync and no null frames in the dynamic segment
        f["id"] = field(11, lambda v: 0 < v <= (STATIC_SLOTS if only_static else 2047))
        f["dynamic"] = f["id"] > STATIC_SLOTS
        if f["dynamic"]:
            f["length"] = field(7, lambda v: v or not f["ppi"])    # the preamble is a message ID, 2 bytes of the payload
        else:                                                      # all static frames of a cluster have the same length
            f["length"] = static_length = field(7) if static_length is None else static_length
        f["header_crc"] = crc([f["sync"], f["startup"], *bits(f["id"], 11), *bits(f["length"], 7)], 11, 0x01A, 0x385)
        f["cycle"] = field(6)
        f["data"] = [field(8) if f["nfi"] else 0 for _ in range(2 * f["length"])]    # in a null frame all bytes are 0
        body = [0, f["ppi"], f["nfi"], f["sync"], f["startup"], *bits(f["id"], 11), *bits(f["length"], 7),
                *bits(f["header_crc"], 11), *bits(f["cycle"], 6), *(b for byte in f["data"] for b in bits(byte, 8))]
        f["frame_crc"] = crc(body, 24, 0xFEDCBA, 0x5D6DCB)         # the start value of channel A
        f["bits"] = body + bits(f["frame_crc"], 24)
        yield f


def words(f):
    """What the host sends for a frame: its bits, 32 to a FIFO entry."""
    padded = f["bits"] + [0] * (-len(f["bits"]) % 32)
    return [int("".join(map(str, padded[i:i + 32])), 2) for i in range(0, len(padded), 32)]


# ------------------------------------------------------------------ the wire: 3.2.1.1
def line(f):
    """The levels of TxD for a frame, one a bit, while TxEN is LOW. The chip has to make them from words(f)."""
    levels = [0] * TSS + [1]
    for i in range(0, len(f["bits"]), 8):
        levels += [1, 0] + f["bits"][i:i + 8]
    return levels + [0, 1] + [0, 1] * f["dynamic"]


CLASSES = """tss fss reserved-bit ppi null-frame sync-frame startup-frame id length header-crc cycle data-byte frame-crc
             cid-delimiter bss bit cid dts cas""".split()              # in the order of pool.csv


def annotations(f):
    """What the decoder says about a frame, in the order of judge.py: [(class, text)].

    The texts come from the fields and formats.txt. Attempt 1 showed the rest: data bytes have lowercase digits; every
    bit is marked, from the FSS to the 11th of the idle line; and one HIGH bit more counts as DTS than in the
    specification, so that the 11 begin one bit later."""
    end = TSS + 1 + 10 * len(f["bits"]) // 8                       # all positions are in bits: here the FES begins,
    idle = end + 2 + (3 if f["dynamic"] else 0)                    # and here the idle line
    levels = line(f) + [1] * 12
    said = [(0, TSS, "tss", "Transmission start sequence"), (TSS, TSS + 1, "fss", "FSS"),
            (end, end + 2, "cid-delimiter", "Frame end sequence"), (idle, idle + 11, "cid", "Channel idle delimiter")]
    if f["dynamic"]:
        said.append((end + 2, idle, "dts", "Dynamic trailing sequence"))
    for i in range(TSS, idle + 11):
        said.append((i, i + 1, "bss" if TSS < i < end and (i - TSS - 1) % 10 < 2 else "bit", str(levels[i])))

    at = 0
    for n, name, text in [
            (1, "reserved-bit", "Reserved bit: 0"),
            (1, "ppi", f"Payload preamble indicator: {f['ppi']}"),
            (1, "null-frame", f"Null frame indicator: {'data' if f['nfi'] else 'null'} frame"),
            (1, "sync-frame", f"Sync frame indicator: {f['sync']}"),
            (1, "startup-frame", f"Startup frame indicator: {f['startup']}"),
            (11, "id", f"Frame ID: {f['id']}"),
            (7, "length", f"Payload length: {f['length']}"),
            (11, "header-crc", f"Header CRC: 0x{f['header_crc']:X} (OK)"),
            (6, "cycle", f"Cycle: {f['cycle']}"),
            *((8, "data-byte", f"Data byte {k}: 0x{byte:02x}") for k, byte in enumerate(f["data"])),
            (24, "frame-crc", f"Frame CRC: 0x{f['frame_crc']:X} (OK)")]:
        first, last = (TSS + 1 + 10 * (b // 8) + 2 + b % 8 for b in (at, at + n - 1))      # behind the BSS of its byte
        said.append((first, last + 1, name, text))
        at += n
    return [(name, text) for _, _, name, text in sorted(said, key=lambda a: (a[0], a[1], CLASSES.index(a[2])))]


# ------------------------------------------------------------------ the host
class Bus:
    """What the host sees on TxD and TxEN: their levels in every clock cycle, and the cycles in which TxEN fell."""

    def __init__(self, dut):
        self.dut, self.levels, self.starts = dut, [], []

    async def watch(self):
        before = 3
        while True:
            await FallingEdge(self.dut.clk)
            now = int(self.dut.uo_out.value) >> (TXD - 8) & 3
            if now < 2 <= before:
                self.starts.append(len(self.levels))
            self.levels.append(now)
            before = now


async def feed(dut, h, bus, frames):
    """Push all frames, 4 words at a time. With SCK at its limit, clk / 4, a push takes 586 cycles, and the lane sends
    4 words in 640: the time in between is too short to ask how full the FIFO is. But TxEN tells the host when a frame
    starts, and from there on the lane takes one word every 40 bits. When one word is left, the next 4 can go."""
    chip.SPI_HALF = 2
    stream = [(k, i, word) for k, f in enumerate(frames) for i, word in enumerate(words(f))]
    for j in range(0, len(stream), 4):
        if j:
            k, i, _ = stream[j - 2]
            while len(bus.starts) <= k:
                await ClockCycles(dut.clk, 1)
            wait = bus.starts[k] + BIT * (TSS + 1 + 40 * i) - len(bus.levels)      # until the lane has taken this word
            if wait > 0:
                await ClockCycles(dut.clk, wait)
        await h.push32([word for _, _, word in stream[j:j + 4]])
    chip.SPI_HALF = 6


@cocotb.test()
async def flexray(dut):
    frames = list(messages(payload(RANDOMNESS, "flexray", 1 << 16), FRAMES))
    h = await start(dut)
    await h.load(asm.assemble_file(HERE / "flexray.pio")[0], clkdiv=1,
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, in_shiftdir=0, autopull=1),
                 pinctrl=isa.pinctrl(out_base=TXD, out_count=1, set_base=TXD, set_count=2))
    await h.force(0xE003)                                                  # set pins, 3: the idle bus
    await h.start()
    await h.record()
    bus = Bus(dut)
    watching = cocotb.start_soon(bus.watch())
    await feed(dut, h, bus, frames)
    await ClockCycles(dut.clk, BIT * (len(line(frames[-1])) + 2 * IDLE))
    watching.cancel()
    await h.stop_recording()

    # the wire is what the specification says, in every clock cycle, and the pauses are the program's own
    want = [level for f in frames for level in [*line(f), *[3] * IDLE] for _ in range(BIT)]
    first = bus.starts[0]
    got = bus.levels[first:first + len(want)]
    assert got == want, f"wrong {next(i for i, (g, w) in enumerate(zip(got, want)) if g != w)} cycles after the first TSS began"
    assert set(bus.levels[:first] + bus.levels[first + len(want):]) == {3}
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << 24, "TXSTALL, because the lane waits for the next frame, and no lost word"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "flexray", "wires": {"channel": TXD},
        "options": {"channel_type": "A", "bitrate": chip.CLK_HZ // BIT}, "clock_hz": chip.CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{name}\t{text}\n" for f in frames for name, text in annotations(f)))
