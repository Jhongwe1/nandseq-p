# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Serial Wire Debug (SWD). The chip is the debugger, the bench the debug port of the device under debug.

A message is one transfer: a request, the port's answer (ACK) and, after OK, 32 bits of data. The chip first
wakes the port up and reads its identification register DPIDR, as the specification demands. Then come
MESSAGES transfers with every open field drawn.

The port has no memory: it answers each message with drawn bits, whatever came before.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import cocotb
from cocotb.triggers import FallingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
import test as chip  # noqa: E402  test/test.py
from nandseq import asm, host, isa  # noqa: E402

SWDIO, SWCLK = 0, 8                     # lane pins: uio[0] and uo_out[0]
CLKDIV = 10                             # a bit lasts 8 ticks of 10 clock cycles: SWCLK is 500 kHz
MESSAGES = 64
OK, WAIT, FAULT = 1, 2, 4

# The fields of the registers, lowest bit first, each with its number of bits. "=" gives the value of a field that
# is not open: reserved bits, and the bits that would change the messages after this one. ORUNDETECT adds data to
# WAIT and FAULT, TRNMODE forbids AP reads, DPBANKSEL puts other registers in the place of CTRL/STAT.
ABORT = "DAPABORT 1, STKCMPCLR 1, STKERRCLR 1, WDERRCLR 1, ORUNERRCLR 1, reserved 27=0"
CTRL_STAT = ("ORUNDETECT 1=0, STICKYORUN 1, TRNMODE 2=0, STICKYCMP 1, STICKYERR 1, READOK 1, WDATAERR 1, MASKLANE 4, "
             "TRNCNT 12, reserved 2=0, CDBGRSTREQ 1, CDBGRSTACK 1, CDBGPWRUPREQ 1, CDBGPWRUPACK 1, CSYSPWRUPREQ 1, "
             "CSYSPWRUPACK 1")
SELECT = "DPBANKSEL 4=0, APBANKSEL 4, reserved 16=0, APSEL 8"
DPIDR = "one 1=1, DESIGNER 11, VERSION 4=1, MIN 1=0, reserved 3=0, PARTNO 8, REVISION 4"
WORD = "data 32"

REGISTERS = {       # (APnDP, RnW, A[3:2]): what the decoder calls it, its fields, whether WAIT and FAULT are allowed
    (0, 1, 0): ("IDCODE", DPIDR, False),
    (0, 1, 1): ("R CTRL/STAT", CTRL_STAT, False),
    (0, 1, 2): ("RESEND", WORD, True),
    (0, 1, 3): ("RDBUFF", WORD, True),
    (0, 0, 0): ("W ABORT", ABORT, False),
    (0, 0, 1): ("W CTRL/STAT", CTRL_STAT, True),
    (0, 0, 2): ("W SELECT", SELECT, True),          # (0, 0, 3) is reserved
    **{(1, read, a): (f"{'WR'[read]} AP{4 * a:x}", WORD, True) for read in (0, 1) for a in range(4)},
}


def parity(value):
    return bin(value).count("1") & 1


class Drawn:
    """The open fields, from the payload, in the order of the wire."""

    def __init__(self):
        self.bytes = iter(payload(RANDOMNESS, "swd", 1 << 14))

    def field(self, bits, allowed=None):
        while True:
            value = int.from_bytes([next(self.bytes) for _ in range((bits + 7) // 8)], "big") & (1 << bits) - 1
            if allowed is None or value in allowed:
                return value

    def register(self, layout):
        value, at, seen = 0, 0, {}
        for entry in layout.split(", "):
            name, size = entry.split()
            bits, _, fixed = size.partition("=")
            # power for the system without power for the debug logic is forbidden
            allowed = (0,) if name == "CSYSPWRUPREQ" and not seen["CDBGPWRUPREQ"] else None
            seen[name] = int(fixed) if fixed else self.field(int(bits), allowed)
            value |= seen[name] << at
            at += int(bits)
        return value

    def message(self, register=None):
        if register is None:
            ap, read = self.field(1), self.field(1)
            register = ap, read, self.field(2, [a for a in range(4) if (ap, read, a) in REGISTERS])
        ap, read, address = register
        name, layout, may_refuse = REGISTERS[register]
        ack = self.field(3, (OK, WAIT, FAULT)) if may_refuse else OK
        # the host hands over the data of a write before it knows the answer
        data = self.register(layout) if ack == OK or not read else None
        return SimpleNamespace(ap=ap, read=read, address=address, name=name, ack=ack, data=data)


def port(messages):
    """The debug port, as chapter B4 describes it. One step for each rise of SWCLK: it is sent the level of SWDIO
    and yields what it drives until the next rise, None for nothing."""
    def hear(bits):
        value = 0
        for k in range(bits):
            value |= (yield None) << k
        return value

    def ones():                                     # how many, up to and without the next 0
        count = 0
        while (yield None):
            count += 1
        return count

    assert (yield from ones()) >= 50
    assert (yield from hear(15)) << 1 == 0xE79E     # JTAG to SWD, with the 0 that ended the ones
    assert (yield from ones()) >= 50                # line reset
    assert (yield from hear(1)) == 0                # and two idle bits or more
    for m in messages:
        while not (yield None):                     # idle, then Start
            pass
        fields = m.ap | m.read << 1 | m.address << 2
        assert (yield from hear(7)) == fields | parity(fields) << 4 | 1 << 6        # Stop is 0, Park is 1
        yield None                                  # turnaround
        for k in range(3):
            yield m.ack >> k & 1
        if m.read and m.ack == OK:
            for k in range(33):
                yield (m.data | parity(m.data) << 32) >> k & 1
        yield None                                  # turnaround
        if not m.read and m.ack == OK:
            assert (yield from hear(33)) == m.data | parity(m.data) << 32


async def play(dut, device):
    """Connect the port to the wires until it has heard all messages."""
    next(device)
    clock = 0
    while True:
        await dut.uo_out.value_change
        before, clock = clock, int(dut.uo_out.value) >> (SWCLK - 8) & 1
        if clock and not before:
            await FallingEdge(dut.clk)              # where the recorder takes its sample
            try:
                level = device.send(int(dut.uio.value) >> SWDIO & 1)
            except StopIteration:
                return
            for _ in range(3):                      # it needs some time to answer
                await FallingEdge(dut.clk)
            assert level is None or not int(dut.uio_oe.value) >> SWDIO & 1, "the chip should have let go"
            dut.dev_out.value = (level or 0) << SWDIO
            dut.dev_oe.value = (level is not None) << SWDIO


async def pop(h):
    """The next word from the chip, as soon as there is one."""
    while not (await h.status())["rx_not_empty"] & 1:
        pass
    return (await h.pop(1))[0]


async def transfer(h, m):
    """One message, as a debugger's software does it. Returns what the chip heard: ACK, RDATA, parity."""
    fields = m.ap | m.read << 1 | m.address << 2
    await h.xfer(host.push8([fields | parity(fields) << 4 | (0 if m.read else parity(m.data) << 5)]))
    if not m.read:
        await h.push32([m.data])
    word = await pop(h)
    if not word & 1:                                # no OK: only ACK, at the top
        return word >> 29, None, None
    word |= await pop(h) >> 28 << 32
    return word & 7, word >> 3 & 0xFFFFFFFF, word >> 35


@cocotb.test()
async def swd(dut):
    drawn = Drawn()
    messages = [drawn.message((0, 1, 0))] + [drawn.message() for _ in range(MESSAGES)]
    swclk, connect, transfers = asm.assemble_file(HERE / "swd.pio")
    h = await start(dut)
    device = cocotb.start_soon(play(dut, port(messages)))
    await h.load(swclk, lane=1, offset=31, clkdiv=CLKDIV,
                 pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=SWCLK, in_base=SWCLK))
    await h.load(connect, clkdiv=CLKDIV)
    await h.record()
    await h.start(0b11)                             # both lanes, in step
    await pop(h)
    await h.stop(0b01)                              # SWCLK goes on, and SWDIO stays low
    await h.load(transfers, clkdiv=CLKDIV)
    await h.start(0b11)
    for m in messages:
        ack, data, check = await transfer(h, m)
        assert ack == m.ack
        if m.read and ack == OK:
            assert (data, check) == (m.data, parity(m.data))
    await device
    await h.stop_recording(8 * 8 * CLKDIV)          # 8 idle bits, before a debugger may stop SWCLK

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "swd", "wires": {"swclk": SWCLK, "swdio": SWDIO}, "options": {}, "clock_hz": chip.CLK_HZ}) + "\n")
    said = [("reset", "LINERESET"), ("enable", "JTAG->SWD"), ("reset", "LINERESET")]
    for m in messages:
        said += [("read" if m.read else "write", m.name), ("ack", {OK: "OK", WAIT: "WAIT", FAULT: "FAULT"}[m.ack])]
        if m.ack == OK:
            said.append(("data", f"0x{m.data:08x}"))
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in said))
