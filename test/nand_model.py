# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The NAND model (sw/nandseq/onfi.py) on the chip's pins, in a cocotb test bench.

The NAND sees uio (DQ) and uo_out[5:0] (CLE, ALE, WE#, RE#, CE#, WP#), and loses power while uo_out[6]
(the trigger's pin) is high. It drives DQ into uio_in and R/B# into ui_in[3]. uio_in is the pad: a pin
the chip drives reads back the chip's own level. The model is told about every pin change with the
simulation time in ns, and its outputs change at the times it asks for, so ONFI timing is checked to
the nanosecond, not to the clock.
"""
import cocotb
from cocotb.triggers import Edge, First, Timer
from cocotb.utils import get_sim_time

RB_BIT = 3          # ui_in[3]
PCUT_BIT = 6        # uo_out[6]


def ns():
    return int(get_sim_time(unit="ns"))


class NandOnChip:
    """Connects a Nand to the chip (active use: the chip is the NAND controller)."""

    def __init__(self, dut, nand, set_ui):
        self.dut, self.nand, self.set_ui = dut, nand, set_ui
        self.task = None

    def start(self):
        self.task = cocotb.start_soon(self.run())
        return self

    def _sample(self):
        uo = int(self.dut.uo_out.value[6:0])        # not MISO: it may carry a word of BUF nobody wrote
        oe, out = int(self.dut.uio_oe.value), int(self.dut.uio_out.value)
        return dict(cle=uo & 1, ale=(uo >> 1) & 1, we=(uo >> 2) & 1, re=(uo >> 3) & 1, ce=(uo >> 4) & 1,
                    wp=(uo >> 5) & 1, dq=out if oe else None, power=0 if (uo >> PCUT_BIT) & 1 else 1)

    def _drive(self, t):
        n = self.nand
        self.set_ui(RB_BIT, n.rb_out(t))
        d = n.dq_out(t)
        oe, out = int(self.dut.uio_oe.value), int(self.dut.uio_out.value)
        self.dut.uio_in.value = ((oe & out) | (~oe & (0 if d is None else d))) & 0xFF

    async def run(self):
        d = self.dut
        while True:
            t = ns()
            self.nand.pins(t, **self._sample())
            self._drive(t)
            nxt = self.nand.next_change(t)
            edges = [Edge(d.uo_out), Edge(d.uio_out), Edge(d.uio_oe)]
            await (First(*edges, Timer(nxt - t, unit="ns")) if nxt else First(*edges))


class ForeignController:
    """Another NAND controller, on the same bus as the chip: it drives the NAND directly, with its own
    timing, and the chip only watches. CLE, ALE, WE# and RE# also reach the chip on ui_in[4..7] and DQ
    on uio_in (the chip's uio pins are inputs). The NAND loses power while the chip's uo_out[6] is high."""

    UI = dict(cle=4, ale=5, we=6, re=7)

    def __init__(self, dut, nand, set_ui):
        self.dut, self.nand, self.set_ui = dut, nand, set_ui
        self.s = dict(cle=0, ale=0, we=1, re=1, ce=0, wp=1, dq=None)
        self.power = 1
        for pin, bit in self.UI.items():
            set_ui(bit, self.s[pin])
        nand.pins(ns(), **self.s, power=self.power)          # CE# low from now on (tCS)
        cocotb.start_soon(self._watch_power())

    async def _watch_power(self):
        while True:
            p = 0 if self.dut.uo_out.value[PCUT_BIT] == 1 else 1
            if p != self.power:
                self.power = p
                self.nand.pins(ns(), **self.s, power=p)
            await Edge(self.dut.uo_out)

    def set(self, **pins):
        self.s.update(pins)
        for pin, bit in self.UI.items():
            if pin in pins:
                self.set_ui(bit, pins[pin])
        if "dq" in pins:
            self.dut.uio_in.value = 0 if pins["dq"] is None else pins["dq"]
        self.nand.pins(ns(), **self.s, power=self.power)

    async def write(self, byte, cle=0, ale=0, low=60, high=55):
        self.set(cle=cle, ale=ale, dq=byte, we=0)
        await Timer(low, unit="ns")
        self.set(we=1)
        await Timer(high, unit="ns")
