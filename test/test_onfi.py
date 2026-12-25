# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""ONFI NAND flash through the whole chip: programs/onfi.pio on lane 0, the NAND model on the pins
(test/nand_model.py), every step sent through the SPI port the way the demo board's microcontroller
does. The NAND model checks every ONFI timing on every edge; each test ends with no violation.

The same flows run on the cycle-accurate model in sw/tests/test_onfi_program.py, and on the gate-level
netlist here (make GATES=yes).
"""
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw"))
from nandseq import asm, isa, onfi  # noqa: E402
from nand_model import ForeignController, NandOnChip, ns  # noqa: E402
from test import CLK_NS, program, start  # noqa: E402

ONFI = program("onfi.pio", "onfi")
W = onfi.ProgramWords(ONFI)
LANE = dict(clkdiv=1, shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1, autopush=1),
            pinctrl=isa.pinctrl(sideset_count=2, set_count=2, out_count=10, in_base=0, sideset_base=10,
                                set_base=12, out_base=0))
# Forced after loading: deselect while WE# and RE# are still low from reset, raise them, select with
# WP# high; then Y = the busy budget, from the word pushed first.
INIT = asm.assemble_one(".program f\n.pio_version 1\n.side_set 2\nset pins, 1 side 0\nnop side 3\n"
                        "set pins, 2 side 3\npull block side 3\nout y, 32 side 3\n").words
WE_PIN, CLE_PIN, PCUT = 10, 8, 6


class Onfi:
    """The host side: TX words in, RX words out, with the FIFO levels read before each frame."""

    def __init__(self, h, nand):
        self.h, self.n = h, nand

    @classmethod
    async def start(cls, dut, nand=None, budget=1 << 24):
        h = await start(dut)
        nand = nand or onfi.Nand()
        NandOnChip(dut, nand, h.set_ui).start()
        await h.load(ONFI, **LANE)
        await h.write_reg(isa.REG_NSCTRL, 1)
        await h.push32([budget])
        for word in INIT:
            await h.force(word)
        await h.start()
        return cls(h, nand)

    async def levels(self):
        v = await self.h.read_reg(isa.REG_FLEVEL)
        return v & 0xF, (v >> 4) & 0xF

    async def send(self, words):
        words = list(words)
        while words:
            tx, _ = await self.levels()
            room = isa.FIFO_DEPTH - tx
            if room:
                await self.h.push32(words[:room])
                del words[:room]

    async def receive(self, n):
        got = []
        while len(got) < n:
            _, rx = await self.levels()
            if rx:
                got += await self.h.pop(min(rx, n - len(got)))
        return got

    async def run(self, words, rx=0):
        await self.send(words)
        return await self.receive(rx)

    async def idle(self):
        """Wait until the lane has taken every word and waits at `dispatch` for the next."""
        while True:
            tx, _ = await self.levels()
            if tx == 0 and await self.h.read_reg(isa.reg_sm(0, isa.SM_ADDR)) == 0:
                return

    @staticmethod
    def as_bytes(words):
        return b"".join(w.to_bytes(4, "little") for w in words)

    async def busy_cycle(self, *words):
        t_low, x1, t_high, x2 = await self.run(words, rx=4)
        return (t_high - t_low) * CLK_NS, x1 != 0, x2 != 0

    async def reset(self):
        return await self.busy_cycle(W.cmd(onfi.CMD_RESET, busy=True))

    async def read_id(self, a):
        return self.as_bytes(await self.run([W.cmd(onfi.CMD_READ_ID), W.addr(a), W.dout(4)], rx=1))

    async def status(self):
        return self.as_bytes(await self.run([W.cmd(onfi.CMD_STATUS), W.dout(4)], rx=1))

    def address(self, block, page):
        return [W.addr(0), W.addr(0)] + [W.addr(a) for a in W.row(self.n.geo, block, page)]

    async def program(self, block, page, data, busy=True):
        words = [W.cmd(onfi.CMD_PROG)] + self.address(block, page) + W.din(data)
        if not busy:
            return await self.run(words + [W.cmd(onfi.CMD_PROG2)])
        return await self.busy_cycle(*words, W.cmd(onfi.CMD_PROG2, busy=True))

    async def read_page(self, block, page):
        await self.busy_cycle(W.cmd(onfi.CMD_READ), *self.address(block, page), W.cmd(onfi.CMD_READ2, busy=True))
        return self.as_bytes(await self.run([W.dout(self.n.geo.page_size)], rx=self.n.geo.page_size // 4))

    async def erase(self, block):
        rows = [W.addr(a) for a in W.row(self.n.geo, block, 0)]
        return await self.busy_cycle(W.cmd(onfi.CMD_ERASE), *rows, W.cmd(onfi.CMD_ERASE2, busy=True))

    async def arm_power_cut(self, delay, width, strobe=WE_PIN, qual=CLE_PIN):
        """Cut the NAND's power `delay` cycles after the match unit sees a 10h command cycle."""
        await self.h.write_reg(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=7, strobe=strobe, qual=qual,
                                                                  qual_level=1, pattern=onfi.CMD_PROG2))
        await self.h.write_reg(isa.REG_TRIG_DELAY, delay, width)
        await self.h.write_reg(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=7, pin=PCUT))

    async def power_back(self):
        """Wait for the trigger's pulse to end, then for the NAND's power-on time."""
        while (await self.h.read_reg(isa.REG_TRIG_CTRL)) >> 16 != isa.TRIG_DONE:
            pass
        await Timer(self.n.busy.tPOR + 1000, unit="ns")

    def check(self):
        assert self.n.violations == [], [(v.t, v.name, v.detail) for v in self.n.violations]


# ------------------------------------------------------------- the six flows
@cocotb.test()
async def test_onfi_1_read_id(dut):
    """RESET, then READ ID: the ONFI signature at 20h and the JEDEC IDs at 00h."""
    o = await Onfi.start(dut)
    await o.reset()
    assert await o.read_id(0x20) == b"ONFI"
    assert await o.read_id(0x00) == o.n.ident
    o.check()


@cocotb.test()
async def test_onfi_2_parameter_page(dut):
    """READ PARAMETER PAGE: signature, the ONFI CRC-16, and the CRC-32C engine's CRC of the 256 bytes."""
    o = await Onfi.start(dut)
    await o.reset()
    await o.busy_cycle(W.cmd(onfi.CMD_PARAM), W.addr(0, busy=True))
    await o.idle()
    await o.h.write_reg(isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0))
    await o.h.write_reg(isa.REG_CRC, 0)
    page = o.as_bytes(await o.run([W.dout(256)], rx=64))
    assert page[:4] == b"ONFI"
    assert int.from_bytes(page[254:256], "little") == onfi.onfi_crc16(page[:254])
    assert page == o.n.param[:256]
    assert await o.h.read_reg(isa.REG_CRC) == isa.crc32c(page)
    o.check()


@cocotb.test()
async def test_onfi_3_program_with_power_cut(dut):
    """PROGRAM, with the power cut DELAY cycles after the 10h cycle, at three delays: the NAND records
    the cut (DELAY + 5) cycles after the 10h WE# rising edge, and the chip reads back the torn page."""
    o = await Onfi.start(dut)
    await o.reset()
    data = bytes(range(64))
    for page, delay in ((1, 40), (2, 1000), (3, 1990)):
        await o.arm_power_cut(delay, width=400)
        await o.program(2, page, data)
        cut = o.n.cuts[-1]
        assert cut.op == "program" and (cut.block, cut.page) == (2, page), cut
        assert cut.since_confirm == (delay + 5) * CLK_NS, (delay, cut)
        await o.power_back()
        await o.reset()
        got = await o.read_page(2, page)
        assert got == bytes(o.n.mem[(2, page)]) and got != data, (page, got.hex())
        dut._log.info(f"cut {cut.since_confirm} ns after 10h ({cut.progress:.3f} of tPROG): "
                      f"{sum(bin(b).count('1') for b in got)} of 512 bits still 1")
    o.check()


@cocotb.test()
async def test_onfi_4_erase(dut):
    """ERASE a programmed block: busy for tBERS, then every byte reads FFh."""
    o = await Onfi.start(dut)
    await o.reset()
    await o.program(5, 0, b"\x00" * 64)
    assert await o.read_page(5, 0) == b"\x00" * 64
    t, went_busy, ready = await o.erase(5)
    assert went_busy and ready and t == o.n.busy.tBERS
    assert await o.read_page(5, 0) == b"\xff" * 64
    o.check()


@cocotb.test()
async def test_onfi_5_read_status_polling(dut):
    """PROGRAM without waiting on R/B#, then READ STATUS until RDY: busy first, then ready and pass."""
    o = await Onfi.start(dut)
    await o.reset()
    await o.program(1, 0, b"\x5a" * 64, busy=False)
    polls = []
    while True:
        st = await o.status()
        polls.append(st[0])
        if st[0] & onfi.STATUS_RDY:
            break
    assert len(polls) > 1 and not polls[0] & onfi.STATUS_RDY
    assert polls[-1] == onfi.STATUS_WP_N | onfi.STATUS_RDY | onfi.STATUS_ARDY
    assert await o.read_page(1, 0) == b"\x5a" * 64
    dut._log.info(f"{len(polls)} status reads")
    o.check()


@cocotb.test()
async def test_onfi_6_busy_times_measured_with_ts(dut):
    """tRST, tPROG, tR and tBERS measured on the chip with the timestamp equal the NAND's, to the cycle."""
    o = await Onfi.start(dut)
    n = o.n
    assert (await o.reset())[0] == n.busy.tRST
    assert (await o.program(3, 2, b"\x0f" * 64))[0] == n.busy.tPROG
    t, _, _ = await o.busy_cycle(W.cmd(onfi.CMD_READ), *o.address(3, 2), W.cmd(onfi.CMD_READ2, busy=True))
    assert t == n.busy.tR
    assert (await o.erase(3))[0] == n.busy.tBERS
    o.check()


# ------------------------------------------------------------------ extras
@cocotb.test()
async def test_onfi_passive_power_cut_on_another_controller(dut):
    """The chip runs no program: its match unit watches another controller's bus on ui_in[4..7] and
    uio, and cuts the NAND's power DELAY cycles after that controller's 10h cycle. The other
    controller's clock has nothing to do with the chip's, so the cut lands within one cycle."""
    h = await start(dut)
    nand = onfi.Nand()
    fc = ForeignController(dut, nand, h.set_ui)
    o = Onfi(h, nand)
    delay = 100
    await o.arm_power_cut(delay, width=400, strobe=22, qual=20)        # ui_in[6] = WE#, ui_in[4] = CLE
    await RisingEdge(dut.clk)
    await Timer(7, unit="ns")                                           # off the chip's clock
    await fc.write(onfi.CMD_RESET, cle=1)
    await Timer(nand.busy.tWB + nand.busy.tRST + 100, unit="ns")
    await fc.write(onfi.CMD_PROG, cle=1)
    for a in [0, 0] + W.row(nand.geo, 6, 1):
        await fc.write(a, ale=1)
    await Timer(450, unit="ns")                                         # tADL
    for b in bytes(64):
        await fc.write(b)
    await Timer(3, unit="ns")
    await fc.write(onfi.CMD_PROG2, cle=1)
    fc.set(dq=None)
    await Timer((delay + 20) * CLK_NS, unit="ns")
    assert nand.cuts and nand.cuts[-1].op == "program", nand.cuts
    since = nand.cuts[-1].since_confirm
    assert (delay + 4) * CLK_NS < since <= (delay + 5) * CLK_NS, since
    assert nand.violations == [], nand.violations
    dut._log.info(f"cut {since} ns after the other controller's 10h, at {nand.cuts[-1].progress:.3f} of tPROG")


@cocotb.test()
async def test_onfi_match_looks_at_one_clock_edge(dut):
    """docs/isa.md 9.4: the strobe, the qualifier and the byte count as they were on one and the same clock edge. Here the byte, or
    the qualifier, is right for a single cycle, the one in which the strobe has risen, or wrong for that cycle alone."""
    h = await start(dut)
    we, cle, flag = 6, 4, 3                                              # ui_in[6] and ui_in[4] are pins 22 and 20
    await h.write_reg(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=flag, strobe=16 + we, qual=16 + cle, qual_level=1, pattern=0x10))
    for byte_at, cle_at, hit in (("only", "only", 1), ("always", "only", 1), ("only", "always", 1),
                                 ("not", "always", 0), ("always", "not", 0)):
        await h.write_reg(isa.REG_IRQ, 0xFF)
        for cycle in range(-4, 5):                                       # the strobe rises in cycle 0
            right = {"always": True, "only": cycle == 0, "not": cycle != 0}
            await FallingEdge(dut.clk)
            dut.uio_in.value = 0x10 if right[byte_at] else 0xEF
            h.set_ui(cle, int(right[cle_at]))
            h.set_ui(we, int(cycle >= 0))
        h.set_ui(we, 0)
        assert await h.read_reg(isa.REG_IRQ) == hit << flag, (byte_at, cle_at)


@cocotb.test()
async def test_onfi_wait_timeout(dut):
    """A NAND that never becomes ready: the busy step gives up after Y = 1000 ticks and says so."""
    nand = onfi.Nand()
    nand.busy.tPROG = 10**9
    o = await Onfi.start(dut, nand=nand, budget=1000)
    await o.reset()
    t, went_busy, ready = await o.program(0, 0, b"\x00" * 64)
    assert went_busy and not ready
    assert t == (1 + 1 + 1000 + 1 + 1) * CLK_NS
    o.check()
