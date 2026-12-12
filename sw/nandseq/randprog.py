# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Random scenarios for the differential test: a program, a configuration, and what the host and the
pins do on every cycle. Everything comes from one seed, so a failing seed replays exactly.

Programs are mostly legal instructions with in-range operands; a few are reserved encodings or raw
random words, which must behave the same way in the model and the RTL too. Programs may loop forever
and may stall: the comparison runs for a fixed number of cycles, and the stimulus keeps unblocking the
lane (FIFO traffic, pin changes, IRQ clears).
"""
import random

from . import isa


def pin_base(r):
    """Pin numbers where the pins are: bidirectional 0-7 most of the time, then outputs, then inputs."""
    return r.choices([r.randrange(8), r.randrange(8, 15), r.randrange(16, 24), r.randrange(32)],
                     weights=[50, 20, 20, 10])[0]


def random_instruction(r, length):
    """One 16-bit instruction word."""
    kind = r.choices(
        ["jmp", "wait", "in", "out", "pushpull", "mov", "irq", "set", "reserved", "raw"],
        weights=[14, 6, 12, 14, 12, 12, 6, 14, 3, 2])[0]
    dss = r.getrandbits(5) if r.random() < 0.5 else 0
    tgt = r.randrange(length)
    if kind == "jmp":
        return (isa.OP_JMP << 13) | (dss << 8) | (r.randrange(8) << 5) | tgt
    if kind == "wait":
        pol, src = r.getrandbits(1), r.randrange(4)
        if src == 2:
            idx = r.randrange(8) | (r.randrange(4) << 3)
        elif src == 3:
            idx = r.randrange(4)
        else:
            idx = r.choice([r.randrange(32), r.randrange(16, 24), r.randrange(8)])
        return (isa.OP_WAIT << 13) | (dss << 8) | (pol << 7) | (src << 5) | idx
    if kind == "in":
        src = r.choice([0, 0, 1, 2, 3, 5, 5, 6, 7])
        return (isa.OP_IN << 13) | (dss << 8) | (src << 5) | r.getrandbits(5)
    if kind == "out":
        return (isa.OP_OUT << 13) | (dss << 8) | (r.randrange(8) << 5) | r.getrandbits(5)
    if kind == "pushpull":
        return (isa.OP_PUSHPULL << 13) | (dss << 8) | (r.getrandbits(3) << 5)
    if kind == "mov":
        return (isa.OP_MOV << 13) | (dss << 8) | (r.choice([0, 1, 2, 3, 3, 4, 5, 6, 7]) << 5) | (
            r.randrange(3) << 3) | r.choice([0, 0, 1, 2, 3, 5, 5, 6, 7])
    if kind == "irq":
        return (isa.OP_IRQ << 13) | (dss << 8) | (r.getrandbits(2) << 5) | (r.randrange(4) << 3) | r.randrange(8)
    if kind == "set":
        return (isa.OP_SET << 13) | (dss << 8) | (r.choice([0, 1, 2, 4, 4]) << 5) | r.getrandbits(5)
    if kind == "reserved":
        return r.choice([
            (isa.OP_IN << 13) | (4 << 5) | r.getrandbits(5),                 # IN source 100
            (isa.OP_MOV << 13) | (r.randrange(8) << 5) | (3 << 3) | r.randrange(8),   # MOV op 11
            (isa.OP_MOV << 13) | (r.randrange(8) << 5) | 4,                  # MOV source 100
            (isa.OP_IRQ << 13) | 0x80 | r.getrandbits(7),                    # IRQ bit 7
            (isa.OP_SET << 13) | (r.choice([3, 5, 6, 7]) << 5) | r.getrandbits(5),
            (isa.OP_PUSHPULL << 13) | (r.getrandbits(3) << 5) | r.randrange(1, 32),
            (isa.OP_WAIT << 13) | (3 << 5) | r.randrange(4, 32),             # WAIT JMPPIN index > 3
        ]) | (dss << 8)
    return r.getrandbits(16)


class Scenario:
    """setup: list of host events; then per cycle: (events, ui_in, uio_ext)."""

    def __init__(self, seed, cycles=1500):
        r = self.r = random.Random(seed)
        self.seed, self.cycles = seed, cycles
        n = r.randint(2, 32)
        self.program = [random_instruction(r, n) for _ in range(n)]
        lo = r.randrange(n)
        hi = r.randrange(lo, n)
        self.regs = {
            isa.REG_CLKDIV: isa.clkdiv(r.choices([1, 2, 3, 5, 0], weights=[70, 12, 8, 6, 0])[0]),
            isa.REG_EXECCTRL: isa.execctrl(
                side_en=r.getrandbits(1), side_pindir=r.getrandbits(1) if r.random() < 0.3 else 0,
                jmp_pin=pin_base(r), wrap_top=hi, wrap_bottom=lo,
                status_sel=r.randrange(4), status_n=r.choice([r.randrange(6), r.randrange(6), r.randrange(32)])),
            isa.REG_SHIFTCTRL: isa.shiftctrl(
                pull_thresh=r.getrandbits(5), push_thresh=r.getrandbits(5),
                out_shiftdir=r.getrandbits(1), in_shiftdir=r.getrandbits(1),
                autopull=r.getrandbits(1), autopush=r.getrandbits(1),
                in_count=r.getrandbits(5) if r.random() < 0.3 else 0),
            isa.REG_PINCTRL: isa.pinctrl(
                sideset_count=r.randrange(8), set_count=r.randrange(8),
                out_count=r.choice([r.randrange(1, 9), r.randrange(40)]),
                in_base=pin_base(r), sideset_base=pin_base(r), set_base=pin_base(r), out_base=pin_base(r)),
        }
        self.p_push = r.choice([0.05, 0.2, 0.5])
        self.p_pop = r.choice([0.05, 0.2, 0.5])
        self.p_pin = r.choice([0.01, 0.05, 0.2])
        self.ui = r.getrandbits(8)
        self.uio = r.getrandbits(8)
        self.en = True

    def setup(self):
        ev = [("imem", a, w) for a, w in enumerate(self.program)]
        ev += [("reg", k, v) for k, v in self.regs.items()]
        if self.r.random() < 0.3:                             # a forced instruction before the start
            ev.append(("force", random_instruction(self.r, len(self.program))))
        ev.append(("reg", isa.REG_CTRL, isa.CTRL_EN))
        return ev

    def cycle(self, cyc):
        """Host events (at most one bus write, one push, one pop) and pin inputs for one cycle."""
        r = self.r
        ev = []
        if r.random() < self.p_push:
            ev.append(("push", r.choice([r.getrandbits(32), r.getrandbits(8), 0xFFFFFFFF, 0])))
        if r.random() < self.p_pop:
            ev.append(("pop",))
        x = r.random()
        if x < 0.02:
            ev.append(("reg", isa.REG_IRQ, r.getrandbits(8)))         # host clears flags
        elif x < 0.025:
            ev.append(("reg", isa.REG_IRQ_FORCE, 1 << r.randrange(8)))
        elif x < 0.027:
            ev.append(("reg", isa.REG_FDEBUG, r.getrandbits(6)))
        elif x < 0.029:
            k = r.choice([isa.REG_EXECCTRL, isa.REG_SHIFTCTRL, isa.REG_PINCTRL])
            ev.append(("reg", k, self.regs[k] ^ (1 << r.randrange(32))))
        elif x < 0.031:
            self.en = not self.en                                     # stop or start the lane
            ev.append(("reg", isa.REG_CTRL, int(self.en)))
        elif x < 0.032:
            ev.append(("reg", isa.REG_CTRL, isa.CTRL_RESTART | int(self.en)))
        elif x < 0.034:
            ev.append(("reg", isa.REG_CTRL, isa.CTRL_CLKDIV_RESTART | int(self.en)))
        elif x < 0.036:
            ev.append(("imem", r.randrange(32), random_instruction(r, len(self.program))))
        elif x < 0.05 and not self.en:
            ev.append(("force", random_instruction(r, len(self.program))))
        if r.random() < self.p_pin:
            self.ui ^= 1 << r.randrange(8)
        if r.random() < self.p_pin:
            self.uio ^= 1 << r.randrange(8)
        return ev, self.ui, self.uio


def apply_to_model(core, events):
    for e in events:
        if e[0] == "imem":
            core.imem_write(e[1], e[2])
        elif e[0] == "reg":
            core.bus_write(e[1], e[2])
        elif e[0] == "push":
            core.txf_push(e[1])
        elif e[0] == "pop":
            core.rxf_pop()
        elif e[0] == "force":
            core.force(e[1])
