# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""USB low speed: lane 0 sends 64 packets on D+ and D-, and sigrok's usb_signalling says which bits it saw.

The host pushes each packet's own bytes (PID, fields, CRC) and nothing else; usb_signalling.pio adds SYNC,
NRZI, stuffed bits and the end of packet. The other device is a low-speed one that only listens: all it does
to the wires is its pull-up on D-, which holds the bus idle while the chip does not drive it.
Section numbers are those of the USB 2.0 specification.
"""
import json
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

PROGRAM = asm.assemble_file(HERE / "usb_signalling.pio")[0]
LANE, DP, DM = 0, 0, 1                          # D+ is uio[0], D- is uio[1]
CLOCK_HZ = 12 * 1_500_000                       # 12 clock cycles a bit, 1.5 Mbit/s (7.1.11)
PACKETS = 64

# The packet types that exist on a low-speed wire (Table 8-1). The others are high speed only (DATA2, MDATA,
# NYET, ERR, SPLIT, PING), reserved (0), sent at full speed (PRE) or never sent to low speed (SOF, 8.6.5)
TOKENS = {0b0001: "OUT", 0b1001: "IN", 0b1101: "SETUP"}
DATA = {0b0011: "DATA0", 0b1011: "DATA1"}
HANDSHAKES = {0b0010: "ACK", 0b1010: "NAK", 0b1110: "STALL"}


class Fields:
    """The values of the fields: a field of n bits takes the next ceil(n / 8) bytes of the payload, big-endian,
    and keeps the lowest n bits; a value that is not allowed is skipped."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, bits, allowed=lambda value: True):
        while True:
            size = (bits + 7) // 8
            assert self.at + size <= len(self.data), "the payload is too short"
            value = int.from_bytes(self.data[self.at:self.at + size], "big") & ((1 << bits) - 1)
            self.at += size
            if allowed(value):
                return value


def bits_of(value, count):
    """A field as it goes on the wire: least significant bit first (8.1)."""
    return [value >> i & 1 for i in range(count)]


def crc(bits, polynomial, size):
    """The check field over `bits`, in the order it is sent (8.3.5)."""
    rest = (1 << size) - 1
    for bit in bits:
        feedback = (rest >> (size - 1)) ^ bit
        rest = (rest << 1) & ((1 << size) - 1)
        if feedback:
            rest ^= polynomial
    return [rest >> i & 1 ^ 1 for i in range(size - 1, -1, -1)]


def packet(fields):
    """The next packet: its bits after SYNC, before bit stuffing."""
    pid = fields.take(4, lambda value: value in {**TOKENS, **DATA, **HANDSHAKES})
    body, check = [], []
    if pid in TOKENS:                                                    # 8.4.1: ADDR, ENDP, CRC5
        body = bits_of(fields.take(7), 7) + bits_of(fields.take(4), 4)
        check = crc(body, 0b00101, 5)
    elif pid in DATA:                                                    # 8.4.4: 0 to 8 bytes, CRC16
        size = fields.take(4, lambda value: value <= 8)
        body = [bit for _ in range(size) for bit in bits_of(fields.take(8), 8)]
        check = crc(body, 0b1000000000000101, 16)
    return bits_of(pid, 4) + bits_of(~pid, 4) + body + check             # 8.3.1: PID, then PID inverted


def said(bits):
    """What the decoder must say about one packet, SYNC (7.1.10) and stuffed bits (7.1.9) included."""
    out, ones = [("sop", "SOP")], 0
    for bit in [0, 0, 0, 0, 0, 0, 0, 1] + bits:
        out.append(("bit", str(bit)))
        ones = ones + 1 if bit else 0
        if ones == 6:
            out.append(("stuffbit", "Stuff bit: 0"))
            ones = 0
    return out + [("sym-se0", "SE0"), ("eop", "EOP"), ("sym-se0", "SE0")]


async def idle(h):
    """Wait until the lane waits for the next packet."""
    while await h.read_reg(isa.reg_sm(LANE, isa.SM_ADDR)) != PROGRAM.symbol("idle"):
        pass


@cocotb.test()
async def usb_signalling(dut):
    fields = Fields(payload(RANDOMNESS, "usb_signalling", 1024))
    packets = [packet(fields) for _ in range(PACKETS)]

    h = await start(dut, pull=1 << DM)
    await h.load(PROGRAM, lane=LANE, clkdiv=1,
                 pinctrl=isa.pinctrl(set_count=2, set_base=DP, out_count=2, out_base=DP, in_base=DP))
    await h.start(1 << LANE)
    await idle(h)
    await h.record()
    for bits in packets:
        data = [sum(bit << i for i, bit in enumerate(bits[k:k + 8])) for k in range(0, len(bits), 8)]
        await h.xfer(host.push8(data, LANE))      # one byte in 96 clock cycles, as fast as they leave
        await idle(h)                             # the end of the bytes ends the packet: no queue of packets
    await h.stop_recording()
    assert await h.read_reg(isa.REG_FDEBUG) >> 16 & 15 == 0, "a byte was pushed into a full FIFO"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "usb_signalling", "wires": {"dp": DP, "dm": DM}, "options": {"signalling": "low-speed"},
        "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for bits in packets for c, t in said(bits)))
