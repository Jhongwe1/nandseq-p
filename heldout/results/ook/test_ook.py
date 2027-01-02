# SPDX-License-Identifier: Apache-2.0
"""Oregon Scientific v3.0 messages (the PCR800 rain gauge) from the chip's pin, for sigrok's decoder `ook`.

The specification: "Oregon Scientific RF Protocol Description (Versions 1.0, 2.1, 3.0)", June 2011. The page
numbers below are its pages. ook.pio is the program; notes.md explains both.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

PROGRAM = next(p for p in asm.assemble_file(HERE / "ook.pio") if p.name == "ook")
PIN = 8                         # uo_out[0]: the level that switches the transmitter on and off
MESSAGES = 16
BIT_RATE = 1024                 # page 1
BIT_TICKS = 14                  # ook.pio
# The chip only counts cycles, so this test runs it at 114688 Hz and keeps the protocol's real 1024 bits a
# second: 112 samples a bit, and a simulation that ends. At 40 MHz the divider is 2790 (1024.07 bits a second).
CLKDIV = 8
BIT = BIT_TICKS * CLKDIV        # clock cycles
CLOCK_HZ = BIT_RATE * BIT

PREAMBLE = [1] * 24             # page 3
SYNC = [0, 1, 0, 1]             # page 3, in the order of transmission
PCR800 = [0x2, 0x9, 0x1, 0x4]   # page 10: the sensor ID, in the order of transmission


def digits(value, count):
    """The nibbles of a number, least significant first."""
    return [value >> 4 * k & 15 for k in range(count)]


def checksum(nibbles):
    """Page 8: the 8-bit sum of all nibbles before it. Page 13 gives two messages to check it with."""
    return sum(nibbles) & 0xFF


for message in ("1D20485C480882835", "1D2016B1091073A14"):
    nibbles = [int(c, 16) for c in message]
    assert digits(checksum(nibbles[:-2]), 2) == nibbles[-2:], message


class Fields:
    """The open fields of the messages, filled from the payload as the prompt says: a field of n bits takes the
    next ceil(n / 8) bytes, big-endian, and keeps the lowest n bits; a value that is not allowed is skipped."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, bits, allowed=lambda value: True):
        while True:
            size = -(-bits // 8)
            assert self.at + size <= len(self.data), "the payload is too short"
            value = int.from_bytes(self.data[self.at:self.at + size], "big") & ((1 << bits) - 1)
            self.at += size
            if allowed(value):
                return value


def bcd(value):
    return all(c in "0123456789" for c in f"{value:x}")


def pcr800(fields):
    """One message from the sensor ID to the post-amble: 22 nibbles in the order of transmission (pages 8 and 12)."""
    channel = fields.take(4)
    rolling = fields.take(8)                                    # nibbles 5..6: the high one first (page 13)
    flags = fields.take(4)
    rate = fields.take(16, bcd)                                 # nibbles 11..8: 0.01 inches per hour
    total = fields.take(24, bcd)                                # nibbles 17..12: 0.001 inches
    nibbles = [*PCR800, channel, rolling >> 4, rolling & 15, flags, *digits(rate, 4), *digits(total, 6)]
    nibbles += digits(checksum(nibbles), 2)
    # The post-amble has "unknown contents", but not every value: page 16 says that a version 3.0 message ends with
    # RF going off at a clock transition, which is the middle of a bit (page 1). So its last bit is a 1.
    return nibbles + digits(fields.take(8, lambda value: value >> 7), 2)


def on_air(nibbles):
    """Every bit of a message in the order of transmission (pages 3 and 10: nibbles are sent LSB first)."""
    return PREAMBLE + SYNC + [n >> k & 1 for n in nibbles for k in range(4)]


async def send(h, nibbles):
    """What the host does: two nibbles a byte, the first one in the low half, pushed as the FIFO takes them."""
    for low, high in zip(nibbles[::2], nibbles[1::2]):
        while (await h.status())["tx_full"] & 1:
            pass
        await h.xfer(host.push8([low | high << 4]))


@cocotb.test()
async def ook(dut):
    fields = Fields(payload(RANDOMNESS, "ook", 1 << 14))
    messages = [pcr800(fields) for _ in range(MESSAGES)]
    assert all(len(m) == PROGRAM.symbol("NIBBLES") for m in messages)

    h = await start(dut)
    await h.load(PROGRAM, clkdiv=CLKDIV,
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, autopull=1, pull_thresh=8, in_shiftdir=0),
                 pinctrl=isa.pinctrl(set_count=1, set_base=PIN))
    await h.start()
    await h.record(16 * BIT)
    for m in messages:
        await send(h, m)
    while await h.read_reg(3) & 15:                             # FLEVEL: the last byte is still in the FIFO
        pass
    await h.stop_recording((8 + 8 + 16 + 4) * BIT)              # that byte, the one before it, the gap, a little more

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "ook", "wires": {"data": PIN}, "clock_hz": CLOCK_HZ,
        "options": {"decodeas": "Manchester", "preamble": "1111"}}) + "\n")
    # Every bit, then the decoder's mark for the end of a burst (formats.txt: "T"), once a message. It stands
    # where the last bit ends, so in the judge's order it comes after that bit.
    expected = [said for m in messages for said in [*(("1111", str(bit)) for bit in on_air(m)), ("frame", "T")]]
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))
