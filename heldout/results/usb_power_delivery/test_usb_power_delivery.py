# SPDX-License-Identifier: Apache-2.0
"""USB Power Delivery: the chip sends messages on the CC wire. The bench is the port at the other end of the cable:
it reads each message and answers it with a GoodCRC, as the specification demands.

Sections and tables are those of the USB Power Delivery Specification, Revision 3.0, Version 1.1.
"""
import json
import sys
import zlib
from itertools import product
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First, ReadOnly, RisingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

CC = 0                                                  # the wire: uio[0]
BIT = 128                                               # clock cycles
CYCLE = 25                                              # ns in the simulation: the clock of harness.start
CLOCK_HZ = 300_000 * BIT                                # 300 kbit/s, the nominal rate (table 5-17)
INTER_FRAME_GAP = 25 * CLOCK_HZ // 1_000_000            # tInterFrameGap, in cycles
MESSAGES = 20

# ---------------------------------------------------------------- what is sent
# Every Control and Data Message that a port sends of its own accord (tables 6-5, 6-6; a GoodCRC only answers):
# Message Types, Specification Revisions that have them (2 = 3.0), Port Power Roles of the sender (1 = source),
# Numbers of Data Objects (0 = a Control Message)
TYPES = [
    ([2, 5], [0, 1, 2], [1], [0]),                      # GotoMin, Ping
    ([3, 4, *range(6, 14)], [0, 1, 2], [0, 1], [0]),    # Accept, Reject, PS_RDY to Soft_Reset
    ([16, 17, 18, 21], [2], [0, 1], [0]),               # Not_Supported, Get_Source_Cap_Extended, Get_Status, Get_Country_Codes
    ([19, 20], [2], [0], [0]),                          # FR_Swap, Get_PPS_Status
    ([1, 4, 15], [0, 1, 2], [0, 1], range(1, 8)),       # Source_Capabilities, Sink_Capabilities, Vendor_Defined
    ([2], [0, 1, 2], [0], [1]),                         # Request
    ([3], [0, 1, 2], [0, 1], [1, 7]),                   # BIST
    ([5, 6, 7], [2], [0, 1], [1]),                      # Battery_Status, Alert, Get_Country_Info
]
ALLOWED = {m for row in TYPES for m in product(*row)}
GOOD_CRC, SOFT_RESET = 1, 13


class Payload:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, bits, allowed=None):
        """The next value of a field of `bits` bits that the specification allows."""
        while True:
            chunk = self.data[self.at:self.at + (bits + 7) // 8]
            assert chunk, "the payload is too short"
            self.at += len(chunk)
            value = int.from_bytes(chunk, "big") & ((1 << bits) - 1)
            if allowed is None or value in allowed:
                return value


def with_crc(body):
    return body + zlib.crc32(body).to_bytes(4, "little")


def packet(header, objects=()):
    """The bytes between SOP and EOP as they go on the wire: each field with its low byte first, then the CRC-32."""
    return with_crc(header.to_bytes(2, "little") + b"".join(v.to_bytes(4, "little") for v in objects))


def messages(data):
    """What the chip sends: every open field from the payload, in the order on the wire (table 6-1)."""
    out, ids = [], range(8)
    for _ in range(MESSAGES):
        kind = data.take(5, {m[0] for m in ALLOWED})
        data_role = data.take(1)
        revision = data.take(2, {m[1] for m in ALLOWED if m[0] == kind})
        power_role = data.take(1, {m[2] for m in ALLOWED if m[:2] == (kind, revision)})
        number = data.take(3, {0} if kind == SOFT_RESET else ids)           # MessageID: it counts (6.2.1.1.3)
        count = data.take(3, {m[3] for m in ALLOWED if m[:3] == (kind, revision, power_role)})
        # bit 15, Extended, is 0 in every Control and Data Message (6.2.1.1.1)
        out.append(packet(kind | data_role << 5 | revision << 6 | power_role << 8 | number << 9 | count << 12,
                          [data.take(32) for _ in range(count)]))
        ids = {(number + 1) % 8}
    return out


def good_crc(heard):
    """The answer to a message: its MessageID, from a port with the other roles (6.3.1); revision 0 (6.2.1.1.5)."""
    header = int.from_bytes(heard[:2], "little")
    return packet(GOOD_CRC | ~header & (1 << 5 | 1 << 8) | header & 7 << 9)


def said(sent):
    """What the decoder must say about a packet, in the order of judge.py: the first symbol of a field ends before
    the field does, so it comes first."""
    out = [("preamble", "Preamble"), ("sym", "SYNC-1"), ("sop", "SOP"), ("sym", "SYNC-1"), ("sym", "SYNC-1"), ("sym", "SYNC-2")]
    fields = [("header", "H:{:04x}", sent[:2])]
    fields += [("data", f"[{i}]{{:08x}}", sent[2 + 4 * i:6 + 4 * i]) for i in range(len(sent) // 4 - 1)]
    fields += [("crc", "CRC:{:08x}", sent[-4:])]
    for kind, text, raw in fields:
        symbols = [("sym", f"0x{n:X}") for b in raw for n in (b & 15, b >> 4)]
        out += [symbols[0], (kind, text.format(int.from_bytes(raw, "little"))), *symbols[1:]]
    return out + [("eop", "EOP"), ("sym", "EOP")]


# ---------------------------------------------------------------- the wire, as chapter 5 describes it
# 4b5b (table 5-1). The right-hand bit goes first
CODE = "11110 01001 10100 10101 01010 01011 01110 01111 10010 10011 10110 10111 11010 11011 11100 11101".split()
SOP = "".join(s[::-1] for s in ("11000", "11000", "11000", "10001"))        # Sync-1, Sync-1, Sync-1, Sync-2
EOP = "01101"[::-1]


def levels(sent):
    """CC while a port sends a packet, in half bits: the level changes at the start of each bit and in the middle of a 1
    (BMC). The edge that ends the last bit is held for one bit, then CC goes low (5.8.1)."""
    nibbles = "".join(CODE[n][::-1] for b in sent for n in (b & 15, b >> 4))
    out, level = [], 1                                  # the line idles high
    for bit in "01" * 32 + SOP + nibbles + EOP + "0":
        for change in (1, int(bit)):
            level ^= change
            out.append(level)
    return out + [0]


def changes(sent, begin, chip):
    """The same as a list of changes, [(clock cycle, the chip drives CC, level)], with the release at the end."""
    line = [1, *levels(sent)]
    return [(begin + BIT // 2 * k, chip, b) for k, (a, b) in enumerate(zip(line, line[1:])) if a != b] + [
        (begin + BIT // 2 * (len(line) - 1), 0, 1)]


def now():
    return round(get_sim_time("ns") / CYCLE)


def bit_times(n):
    """Wait as long as n bits take."""
    return Timer(round(n * BIT * CYCLE), "ns")


async def watch(dut, log):
    """Write down every change on CC, in the form of `changes`."""
    while True:
        await First(dut.uio.value_change, dut.uio_oe.value_change)
        await ReadOnly()
        seen = int(dut.uio_oe.value) >> CC & 1, int(dut.uio.value) >> CC & 1
        if not log or log[-1][1:] != seen:
            log.append((now(), *seen))


class Partner:
    """The other port: it knows only what it hears."""

    def __init__(self, dut):
        self.dut, self.answered = dut, Event()

    async def hear(self):
        """The next packet, from the times between the edges: a bit for a 0, twice half a bit for a 1."""
        bits, half, last = "", False, None
        while True:
            await self.dut.uio.value_change
            time, last = now() - (last or now()), now()
            if time > 0.75 * BIT:
                bits += "0"
            elif time:
                bits, half = bits + "1" * half, not half
            _, sop, body = bits.partition(SOP)
            if sop and len(body) % 5 == 0 and body.endswith(EOP):
                nibbles = [CODE.index(body[k:k + 5][::-1]) for k in range(0, len(body) - 5, 5)]
                return bytes(low | high << 4 for low, high in zip(nibbles[::2], nibbles[1::2]))

    async def run(self):
        while True:
            heard = await self.hear()
            assert heard == with_crc(heard[:-4]), "a wrong CRC"
            await bit_times(15)                         # 50 us: after tInterFrameGap, and within tTransmit (195 us)
            await RisingEdge(self.dut.clk)
            self.dut.dev_oe.value = 1 << CC
            answer = levels(good_crc(heard))
            for k, level in enumerate(answer):
                self.dut.dev_out.value = level << CC
                if k == len(answer) - 3:                # the last bit is out: a receiver has heard the whole answer
                    self.answered.set()
                await bit_times(1 / 2)
            self.dut.dev_oe.value = 0


# ---------------------------------------------------------------- the host
def jmp_pin(pin):
    return isa.execctrl(jmp_pin=pin, wrap_top=0)        # load_frames ORs the program's own wrap into this


LANES = [  # lane 0 to 3: the program and its settings, as the .pio file gives them
    ("pd_bmc", dict(entry="entry", clkdiv=8, execctrl=jmp_pin(8),
                    pinctrl=isa.pinctrl(in_base=CC, out_base=CC, out_count=1, sideset_base=13, set_count=0))),
    ("pd_shift", dict(clkdiv=32, pinctrl=isa.pinctrl(in_base=9, out_base=8, out_count=5, set_count=0))),
    ("pd_code", dict(entry="entry", clkdiv=1, shiftctrl=isa.shiftctrl(pull_thresh=8, autopull=1, in_count=4),
                     pinctrl=isa.pinctrl(in_base=8, out_base=8, out_count=4, sideset_base=14, set_count=0))),
    ("pd_frame", dict(entry="entry", clkdiv=64, execctrl=jmp_pin(14), shiftctrl=isa.shiftctrl(pull_thresh=26),
                      pinctrl=isa.pinctrl(out_base=8, out_count=6, set_base=CC, set_count=1, sideset_base=CC))),
]
CODER, FRAMER = 2, 3


async def load(h):
    programs = {p.name: p for p in asm.assemble_file(HERE / "usb_power_delivery.pio")}
    offset = 0
    for lane, (name, settings) in enumerate(LANES):
        await h.load(programs[name], lane, offset=offset, **settings)
        offset += len(programs[name].words)
    for lane, name in (CODER, "pd_table"), (FRAMER, "pd_marks"):
        for word in programs[name].words:
            await h.force(word, lane)
    await h.write_reg(isa.REG_NSCTRL, 1 << FRAMER)


async def send(h, message):
    """Push the bytes of a message as the TX FIFO takes them."""
    while message:
        free = 4 - (await h.read_reg(isa.REG_FLEVEL) >> 8 * CODER & 15)
        if free:
            await h.xfer(host.push8(message[:free], CODER))
            message = message[free:]
        else:
            await bit_times(10)                         # a byte leaves the full FIFO no sooner


@cocotb.test()
async def usb_power_delivery(dut):
    out = messages(Payload(payload(RANDOMNESS, "usb_power_delivery", 4096)))
    h = await start(dut)
    await load(h)
    await h.start(0b1111)
    partner, log = Partner(dut), []
    cocotb.start_soon(partner.run())
    await h.record(20 * BIT)
    cocotb.start_soon(watch(dut, log))
    for message in out:
        partner.answered.clear()
        await send(h, message)
        await with_timeout(partner.answered.wait(), 1000 * BIT * CYCLE, "ns")
    await bit_times(20)
    dut.pull.value = 0xFF & ~(1 << CC)                  # the cable is unplugged: nobody pulls CC up any more. The decoder
    await h.stop_recording(20 * BIT)                    # needs this edge: it reports a packet when the wire moves again

    # The bench's own verdict: nothing but these packets on CC, every edge on its cycle, the gaps long enough, and
    # nothing but the messages from the host
    both = [p for message in out for p in (message, good_crc(message))]
    end = -INTER_FRAME_GAP
    for n, p in enumerate(both):
        want = changes(p, log[0][0], chip=1 - n % 2)
        assert log[:len(want)] == want, f"packet {n}"
        assert log[0][0] - end >= INTER_FRAME_GAP, f"packet {n} comes too early"
        end = want[-1][0]
        del log[:len(want)]
    assert [(chip, level) for _, chip, level in log] == [(0, 0)]                # the cable
    assert h.fifo_bits == sum(8 * len(m) for m in out)

    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "usb_power_delivery", "wires": {"cc1": CC}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for p in both for c, t in said(p)))
