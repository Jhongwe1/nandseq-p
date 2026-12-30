# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The branch trace of Renesas' Advanced User Debugger (AUD), sent by aud.pio on lane 0.

The chip plays the microcontroller, whose program jumps from place to place. The host tells it where to, one
32-bit address per branch. "The manual" is the SH7058 hardware manual, REJ09B0046-0300H.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
import test as chip  # noqa: E402  test/test.py
from nandseq import asm, isa  # noqa: E402

AUD = asm.assemble_file(HERE / "aud.pio")[0]
AUDATA, AUDCK, AUDSYNC = 8, 12, 13       # lane pins: AUDATA0-3 = uo_out[3:0], AUDCK = uo_out[4], AUDSYNC = uo_out[5]
BRANCHES = 32


def size_code(old, new):
    """xx of the command 10xx: the first of 4, 8, 16 and 32 bits that leaves no changed bit out."""
    return next(xx for xx in range(4) if old >> (4 << xx) == new >> (4 << xx))


def branches(randomness, count=BRANCHES):
    """[(xx, address)] from the payload. The fields, in the order of the wire: xx, then the low 4, 8, 16 or 32 bits
    of the address; the bits above them stay as they were. Two kinds of values are not allowed, and the next bytes
    are taken: an odd address, because an instruction fetch from one is an error (the manual, table 6.6), and an
    address for which a smaller xx would do, because then the AUD must take that one (20.2.1)."""
    data = iter(payload(randomness, "aud", 32 * count))

    def field(bits):
        return int.from_bytes([next(data) for _ in range((bits + 7) // 8)], "big") & ((1 << bits) - 1)

    said, last = [], 0                                         # the first address is compared with 0
    while len(said) < count:
        xx = field(2)
        bits = 4 << xx
        address = 1
        while address & 1 or size_code(last, address) != xx:
            address = last >> bits << bits | field(bits)
        said.append((xx, address))
        last = address
    return said


class Debugger:
    """The other end of the wires. In this mode it only listens: it takes AUDSYNC and AUDATA as AUDCK rises. It is
    written from the manual, and it also checks what no list of addresses can show: the clock, the idle level, and
    that no address is sent longer than it has to be."""

    def __init__(self, dut):
        self.dut, self.heard = dut, []

    async def wires(self):
        await FallingEdge(self.dut.clk)
        pins = int(self.dut.uo_out.value) << 8
        return pins >> AUDCK & 1, pins >> AUDSYNC & 1, pins >> AUDATA & 15

    async def rise(self):
        """AUDSYNC and AUDATA at the next rising edge of AUDCK. AUDCK is half a period low and half high, one cycle
        each, and the others change only as it falls."""
        low, high = await self.wires(), await self.wires()
        assert (low[0], high[0]) == (0, 1), "AUDCK does not run evenly"
        assert low[1:] == high[1:], "AUDSYNC or AUDATA changes as AUDCK rises"
        return high[1:]

    async def run(self):
        while not (await self.wires())[0]:                     # from here on, AUDCK falls next
            pass
        address = 0
        while True:
            command = await self.rise()
            if command == (1, 0b0011):                         # idle
                continue
            assert command[0] == 1 and command[1] >> 2 == 0b10, f"{command} is no command"
            xx = command[1] & 3
            for shift in range(0, 4 << xx, 4):
                sync, nibble = await self.rise()
                assert sync == 0, "AUDSYNC is high in an address"
                address = address & ~(15 << shift) | nibble << shift
            assert await self.rise() == (1, 0b0011), "no idle after an address"
            self.heard.append((xx, address))


@cocotb.test()
async def aud(dut):
    sent = branches(RANDOMNESS)
    h = await start(dut)
    await h.load(AUD, clkdiv=1, shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1), entry="idle",
                 pinctrl=isa.pinctrl(out_base=AUDATA, out_count=4, set_base=AUDATA, set_count=4, sideset_base=AUDCK))
    await h.start()                                            # AUDCK runs from here on
    debugger = Debugger(dut)
    listening = cocotb.start_soon(debugger.run())
    await h.record()
    for _, address in sent:
        await h.push32([address])                              # the address and nothing else: the chip finds xx
    await h.stop_recording()
    listening.cancel()
    assert debugger.heard == sent
    assert (await h.read_reg(isa.REG_FDEBUG), await h.read_reg(isa.REG_NSDEBUG)) == (0, 0)
    dut._log.info("branches with 4, 8, 16, 32 bits: %s", [sum(xx == k for xx, _ in sent) for k in range(4)])

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "aud", "options": {}, "clock_hz": chip.CLK_HZ,
        "wires": {"audck": AUDCK, "naudsync": AUDSYNC, **{f"audata{i}": AUDATA + i for i in range(4)}}}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"dest\t0x{address:08X}\n" for _, address in sent))
