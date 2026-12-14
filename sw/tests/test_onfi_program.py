# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""programs/onfi.pio on the cycle-accurate model (iss.Core) wired to the NAND model (onfi.Nand), every
25 ns: the six ONFI flows, with every ONFI timing checked on every edge. The cocotb tests run the same
flows on the RTL and the gate-level netlist through the SPI port (test/test_onfi.py)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, isa, onfi  # noqa: E402
from nandseq.iss import Core  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
PROGRAM = next(p for p in asm.assemble_file(os.path.join(ROOT, "programs", "onfi.pio")) if p.name == "onfi")
CLK_NS = 25
WE_PIN, CLE_PIN, PCUT = 10, 8, 6           # pin numbers; PCUT is TRIG_CTRL's PIN field (pin 14)


def forced(text):
    """Words of instructions assembled with the program's side-set, for forcing."""
    return asm.assemble_one(".program f\n.pio_version 1\n.side_set 2\n" + text).words


def lane_config():
    """The registers programs/onfi.pio expects (its header), as host writes."""
    regs = PROGRAM.default_registers()
    return [
        (isa.reg_sm(0, isa.SM_CLKDIV), isa.clkdiv(1)),
        (isa.reg_sm(0, isa.SM_EXECCTRL), regs["execctrl"]),
        (isa.reg_sm(0, isa.SM_SHIFTCTRL), isa.shiftctrl(out_shiftdir=1, in_shiftdir=1, autopush=1)),
        (isa.reg_sm(0, isa.SM_PINCTRL), isa.pinctrl(sideset_count=2, set_count=2, out_count=10, in_base=0,
                                                    sideset_base=10, set_base=12, out_base=0)),
        (isa.REG_NSCTRL, 1),
    ]


# Forced on the stopped lane after reset, when every pin is 0 (CE#, WE#, RE# low): deselect first,
# raise WE# and RE# while deselected, then select with WP# high. Then Y = the busy budget.
INIT = forced("set pins, 1 side 0\nnop side 3\nset pins, 2 side 3\npull block side 3\nout y, 32 side 3\n")


class Bench:
    def __init__(self, nand=None, budget=1 << 24):
        self.c = Core()
        self.n = nand or onfi.Nand()
        self.w = onfi.ProgramWords(PROGRAM)
        self.t = 0
        for a, word in enumerate(PROGRAM.words):
            self.write(isa.REG_INSTR_MEM0 + a, word)
        for index, value in lane_config():
            self.write(index, value)
        self.write(isa.reg_txf(0), budget)
        for word in INIT:
            self.write(isa.reg_sm(0, isa.SM_INSTR), word)
        self.write(isa.REG_CTRL, isa.ctrl(enable=1))

    # one clock edge every 25 ns; the NAND sees the chip's pins as they are after each edge
    def edge(self):
        before = self.t - 1
        d = self.n.dq_out(before)
        self.c.step(ui_in=self.n.rb_out(before) << 3, uio_ext=0 if d is None else d)
        uo, oe = self.c.uo_lane, self.c.uio_oe
        self.n.pins(self.t, cle=uo & 1, ale=(uo >> 1) & 1, we=(uo >> 2) & 1, re=(uo >> 3) & 1,
                    ce=(uo >> 4) & 1, wp=(uo >> 5) & 1, dq=self.c.uio_out if oe else None,
                    power=0 if (uo >> PCUT) & 1 else 1)
        self.t += CLK_NS

    def write(self, index, value):
        self.c.bus_write(index, value)
        self.edge()

    def idle(self):
        lane = self.c.lanes[0]
        return lane.pc == 0 and lane.stalled and not lane.txf

    def run(self, words, rx=0, limit=2_000_000):
        """Push the words as the TX FIFO has room; pop `rx` words; return them when the lane is idle."""
        words, got = list(words), []
        lane = self.c.lanes[0]
        for _ in range(limit):
            if words and len(lane.txf) < isa.FIFO_DEPTH:
                self.c.bus_write(isa.reg_txf(0), words.pop(0))
            if len(got) < rx and lane.rxf:
                got.append(self.c.rxf_pop(0))
            self.edge()
            if not words and len(got) >= rx and self.idle():
                return got
        raise TimeoutError("the lane did not finish")

    @staticmethod
    def as_bytes(words):
        return b"".join(w.to_bytes(4, "little") for w in words)

    # the flows
    def busy_cycle(self, *words):
        """Run words that end in a busy step; return (busy ns, went busy, became ready)."""
        t_low, x1, t_high, x2 = self.run(words, rx=4)
        return (t_high - t_low) * CLK_NS, x1 != 0, x2 != 0

    def reset(self):
        return self.busy_cycle(self.w.cmd(onfi.CMD_RESET, busy=True))

    def read_id(self, a):
        return self.as_bytes(self.run([self.w.cmd(onfi.CMD_READ_ID), self.w.addr(a), self.w.dout(4)], rx=1))

    def param_page(self):
        self.busy_cycle(self.w.cmd(onfi.CMD_PARAM), self.w.addr(0, busy=True))
        return self.as_bytes(self.run([self.w.dout(256)], rx=64))

    def status(self):
        return self.as_bytes(self.run([self.w.cmd(onfi.CMD_STATUS), self.w.dout(4)], rx=1))

    def address(self, block, page, col=0):
        return [self.w.addr(col & 0xFF), self.w.addr(col >> 8)] + [
            self.w.addr(a) for a in self.w.row(self.n.geo, block, page)]

    def program(self, block, page, data, busy=True):
        words = [self.w.cmd(onfi.CMD_PROG)] + self.address(block, page) + self.w.din(data)
        if not busy:
            return self.run(words + [self.w.cmd(onfi.CMD_PROG2)])
        return self.busy_cycle(*words, self.w.cmd(onfi.CMD_PROG2, busy=True))

    def read_page(self, block, page):
        self.busy_cycle(self.w.cmd(onfi.CMD_READ), *self.address(block, page), self.w.cmd(onfi.CMD_READ2, busy=True))
        return self.as_bytes(self.run([self.w.dout(self.n.geo.page_size)], rx=self.n.geo.page_size // 4))

    def erase(self, block):
        rows = [self.w.addr(a) for a in self.w.row(self.n.geo, block, 0)]
        return self.busy_cycle(self.w.cmd(onfi.CMD_ERASE), *rows, self.w.cmd(onfi.CMD_ERASE2, busy=True))

    def arm_power_cut(self, delay, width):
        """Cut power `delay` cycles after the match unit sees a 10h command on our own bus."""
        self.write(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=7, strobe=WE_PIN, qual=CLE_PIN, qual_level=1,
                                                      pattern=onfi.CMD_PROG2))
        self.write(isa.REG_TRIG_DELAY, delay)
        self.write(isa.REG_TRIG_WIDTH, width)
        self.write(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=7, pin=PCUT))


def ready_bench(**kw):
    b = Bench(**kw)
    b.reset()
    return b


# ------------------------------------------------------------------- flows
def test_1_read_id():
    b = ready_bench()
    assert b.read_id(0x20) == b"ONFI"
    assert b.read_id(0x00) == b.n.ident
    assert b.n.violations == []


def test_2_parameter_page_crc16():
    b = ready_bench()
    page = b.param_page()
    assert page[:4] == b"ONFI"
    assert int.from_bytes(page[254:256], "little") == onfi.onfi_crc16(page[:254])
    assert page == b.n.param[:256]
    assert b.n.violations == []


def test_3_program_with_a_power_cut_at_three_delays():
    data = bytes(range(64))
    for delay in (40, 1000, 1990):
        b = ready_bench()
        b.arm_power_cut(delay, width=400)
        b.program(2, 1, data)
        cut = b.n.cuts[-1]
        # the 10h latch on WE# rising; 2 cycles of synchronizer; the match sets the flag; the trigger
        # sees it on the next edge, counts DELAY, and drives the pin on the edge after
        assert cut.since_confirm == (delay + 5) * CLK_NS, (delay, cut)
        assert cut.op == "program" and (cut.block, cut.page) == (2, 1)
        while b.c.trig_state != isa.TRIG_DONE:          # the power comes back when the pulse ends...
            b.edge()
        for _ in range(int(b.n.busy.tPOR / CLK_NS) + 20):   # ...and the NAND needs tPOR
            b.edge()
        b.reset()
        got = b.read_page(2, 1)
        assert got == bytes(b.n.mem[(2, 1)])            # the chip reads what the NAND holds
        lost = sum(bin(a & ~d & 0xFF).count("1") for a, d in zip(got, data))
        assert got != data and lost > 0                  # torn
        assert b.n.violations == []


def test_4_erase():
    b = ready_bench()
    b.program(5, 0, b"\x00" * 64)
    assert b.read_page(5, 0) == b"\x00" * 64
    ns, went_busy, ready = b.erase(5)
    assert went_busy and ready and ns == b.n.busy.tBERS
    assert b.read_page(5, 0) == b"\xff" * 64
    assert b.n.violations == []


def test_5_read_status_polling():
    b = ready_bench()
    b.program(1, 0, b"\x5a" * 64, busy=False)
    polls = []
    while True:
        st = b.status()
        assert len(set(st)) == 1                         # the status repeats on every RE#
        polls.append(st[0])
        if st[0] & onfi.STATUS_RDY:
            break
    assert len(polls) > 1 and not polls[0] & onfi.STATUS_RDY
    assert polls[-1] == onfi.STATUS_WP_N | onfi.STATUS_RDY | onfi.STATUS_ARDY
    assert b.read_page(1, 0) == b"\x5a" * 64
    assert b.n.violations == []


def test_6_busy_times_measured_with_ts():
    b = Bench()
    ns, _, _ = b.reset()
    assert ns == b.n.busy.tRST
    ns, _, _ = b.program(3, 2, b"\x0f" * 64)
    assert ns == b.n.busy.tPROG
    ns, went_busy, ready = b.busy_cycle(b.w.cmd(onfi.CMD_READ), *b.address(3, 2),
                                        b.w.cmd(onfi.CMD_READ2, busy=True))
    assert ns == b.n.busy.tR and went_busy and ready
    assert b.n.violations == []


# ----------------------------------------------------------------- extras
def test_crc_engine_checks_a_page_read():
    b = ready_bench()
    data = bytes((i * 37) & 0xFF for i in range(64))
    b.program(7, 3, data)
    b.write(isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0))
    b.write(isa.REG_CRC, 0)
    assert b.read_page(7, 3) == data
    b.edge()
    assert b.c.bus_read(isa.REG_CRC) == isa.crc32c(data)


def test_wait_timeout_when_the_nand_never_answers():
    b = ready_bench(budget=1000)
    b.n.busy.tPROG = 10**9                              # a NAND that hangs
    ns, went_busy, ready = b.program(0, 0, b"\x00" * 64)
    assert went_busy and not ready                       # the second wait gave up after 1000 ticks
    # from the first TS to the second: in x, mov x y, 1000 stalled ticks, the tick that times out,
    # in ts (docs/isa.md 9.2: a WAIT stalls for at most X ticks)
    assert ns == (1 + 1 + 1000 + 1 + 1) * CLK_NS


@pytest.mark.parametrize("words", [4, 64])
def test_program_timing_margins_are_what_the_header_says(words):
    """The program's cycles against mode 0, from the model's own record of every edge."""
    b = ready_bench()
    b.program(0, 1, bytes(words))
    b.read_page(0, 1)
    assert b.n.violations == []
