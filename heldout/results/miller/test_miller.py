# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NFC frames from a reader to a card at 106 kbit/s, in modified Miller code.

A message is one standard frame (ISO/IEC 14443-3 6.2.3.2) of two data bytes and their CRC_A, the form of the
command HLTA and of both examples in the standard's annex B. The host pushes the four bytes as one word; the
chip sends the start, every byte with bit 0 first and an odd parity bit after it, the end, and the gap.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

CLOCK_HZ = 13_560_000       # the carrier of NFC: the standard counts time in its periods
CLK_NS = 25                 # the same clock in the simulation, which only counts cycles
BIT, PAUSE = 128, 32        # clock cycles
ANSWER = 1236               # a card may start to answer this long after the last pause (table 2)
LINE = 8                    # uo_out[0]: 1 = field on, 0 = pause
FRAMES = 32

PROGRAM = asm.assemble_file(Path(__file__).with_name("miller.pio"))[0]


def crc_a(data):
    crc = 0x6363
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0x8408 if crc & 1 else 0)
    return crc.to_bytes(2, "little")


def frame_bits(message):
    """All bits of a frame: the start, which is coded as a 0, the bytes with their parity, and the end's 0."""
    bits = [0]
    for byte in message:
        ones = [byte >> k & 1 for k in range(8)]
        bits += ones + [1 - sum(ones) % 2]
    return bits + [0]


# the standard's own example (annex B.1, example 2): S 0100 1000 1 0010 1100 0 0110 0100 0 1111 0011 1 E
EXAMPLE = [0, *map(int, "01001000" "1" "00101100" "0" "01100100" "0" "11110011" "1"), 0]
assert frame_bits(b"\x12\x34" + crc_a(b"\x12\x34")) == EXAMPLE


def pauses(bits):
    """Where the standard puts the pauses of a frame, in clock cycles from its start: a 1 has one in the middle
    of the bit, a 0 after a 0 at the start of the bit, and a 0 after a 1 none. The frame's start has one too."""
    return [BIT * k + (BIT // 2 if bit else 0) for k, bit in enumerate(bits) if bit or k == 0 or not bits[k - 1]]


async def watch(dut, falls, rises):
    """Note when the line changes, in clock cycles."""
    level = 1
    while True:
        await ValueChange(dut.uo_out)
        now = int(dut.uo_out.value) >> (LINE - 8) & 1
        if now != level:
            (rises if now else falls).append(round(get_sim_time("ns")) // CLK_NS)
            level = now


@cocotb.test()
async def miller(dut):
    data = payload(RANDOMNESS, "miller", 2 * FRAMES)
    messages = [data[i:i + 2] + crc_a(data[i:i + 2]) for i in range(0, len(data), 2)]
    h = await start(dut, clk_ns=CLK_NS)
    await h.load(PROGRAM, clkdiv=BIT // 16, shiftctrl=isa.shiftctrl(out_shiftdir=1, pull_thresh=32),
                 pinctrl=isa.pinctrl(set_count=0, sideset_base=LINE))
    await h.start()
    await ClockCycles(dut.clk, 100)                             # the field is on
    falls, rises = [], []
    cocotb.start_soon(watch(dut, falls, rises))
    await h.record()
    for message in messages:
        while (await h.status())["tx_full"] & 1:
            pass
        await h.push32([int.from_bytes(message, "little")])
    while await h.read_reg(isa.REG_FLEVEL) & 15:                # until the chip has taken the last one
        pass
    await h.stop_recording(60 * BIT)                            # a frame is 39 bits

    # sigrok is not strict about time, so check it here: every pause where the standard has it, to the cycle
    at = 0
    for message in messages:
        want = pauses(frame_bits(message))
        got = falls[at:at + len(want)]
        assert [t - got[0] for t in got] == want, f"{message.hex()}: pauses at {got}, not at {want}"
        assert at == 0 or got[0] - rises[at - 1] > ANSWER, "the gap is too short"
        at += len(want)
    assert at == len(falls) == len(rises)
    assert all(b - a == PAUSE for a, b in zip(falls, rises))

    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "miller", "wires": {"data": LINE}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    with open(OUT / "expected.txt", "w") as out:
        for message in messages:
            bits = [str(b) for b in frame_bits(message)]
            groups = "".join(b + " " * (k % 4 == 3) for k, b in enumerate(bits))    # a space after every 4th bit
            # both the first bit and the whole frame begin at the frame's start; the bit ends first
            for line in [("bit", bits[0]), ("bitstring", groups), *(("bit", b) for b in bits[1:])]:
                out.write("\t".join(line) + "\n")
