# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""EM4100: the chip is the RFID tag, the bench is the reader, whose 125 kHz field is the tag's clock.

The message is one frame of 64 bits. Open in the specification, so from the payload: the version or customer
number (8 bits, 1 byte) and the data (32 bits, 4 bytes). See notes.md.
"""
import json
from functools import reduce
from operator import xor
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, Timer

from harness import OUT, RANDOMNESS, payload, start
from test import CLK_NS                 # test/test.py: a clock cycle of the simulation
from nandseq import asm, isa

MESSAGES = 17                           # the recording starts inside the first one, so 16 of them are in it from end to end
LINE, FIELD = 8, 19                     # lane pins: uo_out[0] switches the tag's modulator, ui_in[3] hears the field
FIELD_HZ, FIELD_CYCLES = 125_000, 8     # a period of the field is 8 cycles of the chip's clock,
CLOCK_HZ = FIELD_HZ * FIELD_CYCLES      # which is 1 MHz here. The programs only count periods
BIT = 64 * FIELD_CYCLES

TAG, CLOCK = asm.assemble_file(Path(__file__).with_name("em4100.pio"))


def parity(n):
    return n.bit_count() & 1


def fields(number):
    """What the host sends for 5 bytes of payload, as a list of (value, bits) in the order on the wire: ten rows of
    4 bits, each with its even parity, then the even parity of each of the 4 columns."""
    rows = [n for byte in number for n in (byte >> 4, byte & 15)]
    return [f for n in rows for f in ((n, 4), (parity(n), 1))] + [(reduce(xor, rows), 4)]


def words(message):
    """The 54 bits of a message in two FIFO words: 27 bits each, at the top."""
    bits = "".join(f"{value:0{n}b}" for value, n in message)
    return [int(bits[:27], 2) << 5, int(bits[27:], 2) << 5]


def said(message):
    """What the decoder must say about it: every bit, and each field after the first bit that it covers."""
    bits = "1" * 9 + "".join(f"{value:0{n}b}" for value, n in message) + "0"
    at = {0: ("header", "Header"), 63: ("stopbit", "Stop bit")}
    for row in range(10):
        kind, name = ("version-customer", "Version/customer") if row < 2 else ("data", "Data")
        at[9 + 5 * row] = (kind, f"{name}: {message[2 * row][0]:X}")
    return [line for i, bit in enumerate(bits) for line in (("bit", bit), at.get(i)) if line]


def cycles(n):
    return Timer(n * CLK_NS, "ns")


async def field(dut, h):
    """The reader: its field, as the tag's clock extractor sees it."""
    await FallingEdge(dut.clk)
    while True:
        for level in (1, 0):
            h.set_ui(FIELD - 16, level)
            await cycles(FIELD_CYCLES // 2)


@cocotb.test()
async def em4100(dut):
    data = payload(RANDOMNESS, "em4100", 5 * MESSAGES)
    messages = [fields(data[i:i + 5]) for i in range(0, len(data), 5)]
    h = await start(dut)
    await h.load(TAG, lane=0, pinctrl=isa.pinctrl(set_count=1, set_base=LINE, out_count=1, out_base=LINE))
    await h.load(CLOCK, lane=1, offset=len(TAG.words), pinctrl=isa.pinctrl(set_count=0, in_base=FIELD))
    cocotb.start_soon(field(dut, h))
    await h.push32(words(messages[0]))
    await h.start(0b11)
    # The decoder takes the first edge that it sees for the end of a bit, and only the first 0 of a frame could tell it
    # better. So the recording starts in the middle of the first bit: the modulator has gone on, and off again.
    for level in (0, 1):
        while int(dut.uo_out.value) >> (LINE - 8) & 1 == level:
            await FallingEdge(dut.clk)
    await h.record(1)
    for message in messages[1:]:
        while await h.read_reg(isa.REG_FLEVEL) & 15 > 2:        # room for two words
            await cycles(32 * BIT)
        await h.push32(words(message))
    while not await h.read_reg(isa.REG_FDEBUG) >> 24 & 1:       # TXSTALL: the lane waits for a message again
        await cycles(8 * BIT)
    await h.stop_recording()
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "em4100", "wires": {"data": LINE}, "options": {"polarity": "active-high", "datarate": 64, "coilfreq": FIELD_HZ},
         "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for m in messages for c, t in said(m)))
