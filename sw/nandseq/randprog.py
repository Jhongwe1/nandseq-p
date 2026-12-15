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
        src = r.choice([0, 0, 1, 2, 3, 4, 5, 5, 6, 7])
        return (isa.OP_IN << 13) | (dss << 8) | (src << 5) | r.getrandbits(5)
    if kind == "out":
        return (isa.OP_OUT << 13) | (dss << 8) | (r.randrange(8) << 5) | r.getrandbits(5)
    if kind == "pushpull":
        return (isa.OP_PUSHPULL << 13) | (dss << 8) | (r.getrandbits(3) << 5)
    if kind == "mov":
        return (isa.OP_MOV << 13) | (dss << 8) | (r.choice([0, 1, 2, 3, 3, 4, 5, 6, 7]) << 5) | (
            r.randrange(3) << 3) | r.choice([0, 0, 1, 2, 3, 4, 5, 5, 6, 7])
    if kind == "irq":
        return (isa.OP_IRQ << 13) | (dss << 8) | (r.getrandbits(2) << 5) | (r.randrange(4) << 3) | r.randrange(8)
    if kind == "set":
        return (isa.OP_SET << 13) | (dss << 8) | (r.choice([0, 1, 2, 4, 4]) << 5) | r.getrandbits(5)
    if kind == "reserved":
        return r.choice([
            (isa.OP_MOV << 13) | (r.randrange(8) << 5) | (3 << 3) | r.randrange(8),   # MOV op 11
            (isa.OP_IRQ << 13) | 0x80 | r.getrandbits(7),                    # IRQ bit 7
            (isa.OP_SET << 13) | (r.choice([3, 5, 6, 7]) << 5) | r.getrandbits(5),
            (isa.OP_PUSHPULL << 13) | (r.getrandbits(3) << 5) | r.randrange(1, 32),
            (isa.OP_WAIT << 13) | (3 << 5) | r.randrange(4, 32),             # WAIT JMPPIN index > 3
        ]) | (dss << 8)
    return r.getrandbits(16)


class Scenario:
    """setup: list of host events; then per cycle: (events, ui_in, uio_ext).

    Host events are ("w", register index, value), at most one per cycle, and ("pop", lane), at most one
    per cycle, as the SPI port can issue them. All lanes share one random program; each lane has its own
    random configuration, wrap range and start address, so lanes meet on pins and IRQ flags.
    """

    def __init__(self, seed, cycles=1500, lanes=isa.LANES):
        r = self.r = random.Random(seed)
        self.seed, self.cycles, self.lanes = seed, cycles, lanes
        n = r.randint(2, 32)
        self.program = [random_instruction(r, n) for _ in range(n)]
        self.regs = {}
        for k in range(lanes):
            lo = r.randrange(n)
            hi = r.randrange(lo, n)
            self.regs[isa.reg_sm(k, isa.SM_CLKDIV)] = isa.clkdiv(r.choices([1, 2, 3, 5], weights=[70, 12, 8, 6])[0])
            self.regs[isa.reg_sm(k, isa.SM_EXECCTRL)] = isa.execctrl(
                side_en=r.getrandbits(1), side_pindir=r.getrandbits(1) if r.random() < 0.3 else 0,
                jmp_pin=pin_base(r), wrap_top=hi, wrap_bottom=lo,
                status_sel=r.randrange(4), status_n=r.choice([r.randrange(6), r.randrange(6), r.randrange(32)]))
            self.regs[isa.reg_sm(k, isa.SM_SHIFTCTRL)] = isa.shiftctrl(
                pull_thresh=r.getrandbits(5), push_thresh=r.getrandbits(5),
                out_shiftdir=r.getrandbits(1), in_shiftdir=r.getrandbits(1),
                autopull=r.getrandbits(1), autopush=r.getrandbits(1),
                in_count=r.getrandbits(5) if r.random() < 0.3 else 0)
            self.regs[isa.reg_sm(k, isa.SM_PINCTRL)] = isa.pinctrl(
                sideset_count=r.randrange(8), set_count=r.randrange(8),
                out_count=r.choice([r.randrange(1, 9), r.randrange(40)]),
                in_base=pin_base(r), sideset_base=pin_base(r), set_base=pin_base(r), out_base=pin_base(r))
        self.start = [r.randrange(n) for _ in range(lanes)]
        self.en = r.randrange(1, 1 << lanes)                      # lanes running at the start
        self.p_push = r.choice([0.05, 0.2, 0.5])
        self.p_pop = r.choice([0.05, 0.2, 0.5])
        self.p_pin = r.choice([0.01, 0.05, 0.2])
        self.ui = r.getrandbits(8)
        self.uio = r.getrandbits(8)
        self.ext = {}                                             # storage extensions (isa.md 9)
        if r.random() < 0.6:
            self.ext[isa.REG_NSCTRL] = r.getrandbits(4)
        if r.random() < 0.6:
            self.ext[isa.REG_TRIG_DELAY] = self.trig_count(r)
            self.ext[isa.REG_TRIG_WIDTH] = self.trig_count(r)
            self.ext[isa.REG_TRIG_CTRL] = self.trig_ctrl(r)
        if r.random() < 0.6:
            self.ext[isa.REG_MATCH_CTRL] = self.match_ctrl(r)
        if r.random() < 0.7:                                      # mostly a lane that runs
            running = [k for k in range(lanes) if (self.en >> k) & 1]
            lane = r.choice(running) if r.random() < 0.8 else r.randrange(4)
            # the direction the program has more of: IN PINS or OUT PINS (opcode, then field 7:5 = 0)
            n_in = sum(1 for w in self.program if w >> 13 == isa.OP_IN and (w >> 5) & 7 == 0)
            n_out = sum(1 for w in self.program if w >> 13 == isa.OP_OUT and (w >> 5) & 7 == 0)
            out = int(r.random() < (n_out + 1) / (n_in + n_out + 2))
            self.ext[isa.REG_CRC_CTRL] = isa.crc_ctrl(en=1, lane=lane, out=out)
        self.follow = None                                        # a write planned for the next edge

    @staticmethod
    def trig_count(r):
        return r.choice([0, 1, 2, r.randrange(3, 40), r.randrange(40, 400), r.getrandbits(24)])

    @staticmethod
    def trig_ctrl(r):
        return isa.trig_ctrl(arm=int(r.random() < 0.85), flag=r.randrange(8), pin=r.randrange(8),
                             invert=r.getrandbits(1)) | (r.getrandbits(32) & ~isa.MASK_TRIG_CTRL
                                                         if r.random() < 0.1 else 0)

    @staticmethod
    def match_ctrl(r):
        return isa.match_ctrl(en=int(r.random() < 0.9), flag=r.randrange(8), strobe=pin_base(r),
                              fall=r.getrandbits(1), qual=pin_base(r), qual_level=r.getrandbits(1),
                              pattern=r.getrandbits(8),
                              mask=r.choice([0, 0x01, 0x80, r.getrandbits(8), r.getrandbits(8) & r.getrandbits(8)]))

    def setup(self):
        r = self.r
        ev = [("w", isa.REG_INSTR_MEM0 + a, w) for a, w in enumerate(self.program)]
        ev += [("w", k, v) for k, v in self.regs.items()]
        ev += [("w", k, v) for k, v in self.ext.items()]
        for k in range(self.lanes):
            if r.random() < 0.7:                                  # a forced JMP to the lane's start
                ev.append(("w", isa.reg_sm(k, isa.SM_INSTR), self.start[k]))
        if r.random() < 0.3:                                      # some other forced instruction
            ev.append(("w", isa.reg_sm(r.randrange(self.lanes), isa.SM_INSTR),
                       random_instruction(r, len(self.program))))
        sync = self.en if r.random() < 0.5 else 0
        ev.append(("w", isa.REG_CTRL, isa.ctrl(enable=self.en, clkdiv_restart=sync)))
        return ev

    def _ctrl(self, restart=0, clkdiv_restart=0):
        return ("w", isa.REG_CTRL, isa.ctrl(enable=self.en, restart=restart, clkdiv_restart=clkdiv_restart))

    def cycle(self, cyc):
        """Host events (at most one register write and one pop) and pin inputs for one cycle."""
        r = self.r
        ev = []
        lane = r.randrange(self.lanes)
        x = r.random()
        if self.follow is not None:                    # the edge after a forced instruction (isa.md 10.3)
            ev.append(self.follow)
            self.follow = None
        elif x < self.p_push:
            ev.append(("w", isa.reg_txf(lane), r.choice([r.getrandbits(32), r.getrandbits(8), 0xFFFFFFFF, 0])))
        else:
            x = r.random()
            if x < 0.02:
                ev.append(("w", isa.REG_IRQ, r.getrandbits(8)))               # host clears flags
            elif x < 0.025:
                ev.append(("w", isa.REG_IRQ_FORCE, 1 << r.randrange(8)))
            elif x < 0.027:
                ev.append(("w", isa.REG_FDEBUG, r.getrandbits(32)))
            elif x < 0.028:
                ev.append(("w", isa.REG_NSDEBUG, r.getrandbits(16)))
            elif x < 0.029:
                ev.append(("w", isa.REG_PAD_OEINV, r.getrandbits(8)))
            elif x < 0.032:
                k = isa.reg_sm(lane, r.choice([isa.SM_EXECCTRL, isa.SM_SHIFTCTRL, isa.SM_PINCTRL, isa.SM_CLKDIV]))
                ev.append(("w", k, self.regs[k] ^ (1 << r.randrange(32))))
            elif x < 0.035:
                self.en ^= 1 << lane                                          # stop or start one lane
                ev.append(self._ctrl())
            elif x < 0.036:
                ev.append(self._ctrl(restart=1 << lane))
            elif x < 0.038:
                ev.append(self._ctrl(clkdiv_restart=r.randrange(1 << self.lanes)))
            elif x < 0.040:
                ev.append(("w", isa.REG_INSTR_MEM0 + r.randrange(32), random_instruction(r, len(self.program))))
            elif x < 0.055 and not (self.en >> lane) & 1:
                ev.append(("w", isa.reg_sm(lane, isa.SM_INSTR), random_instruction(r, len(self.program))))
                y = r.random()                         # sometimes a write on the edge it runs on
                if y < 0.1:
                    self.follow = self._ctrl(restart=1 << lane)
                elif y < 0.2:
                    self.en |= 1 << lane
                    self.follow = self._ctrl()
                elif y < 0.3:
                    self.follow = ("w", isa.reg_sm(lane, isa.SM_INSTR), random_instruction(r, len(self.program)))
            elif x < 0.057:
                ev.append(("w", isa.reg_sm(lane, isa.SM_INSTR), random_instruction(r, len(self.program))))
            elif x < 0.060:
                ev.append(("w", r.randrange(256), r.getrandbits(32)))            # any register at all
            elif x < 0.064:                                                    # storage extensions (9)
                which = r.randrange(8)
                if which == 0:
                    ev.append(("w", isa.REG_NSCTRL, r.getrandbits(4)))
                elif which == 1:
                    ev.append(("w", isa.REG_TRIG_CTRL, self.trig_ctrl(r)))       # re-arm, or stop
                elif which == 2:
                    ev.append(("w", r.choice([isa.REG_TRIG_DELAY, isa.REG_TRIG_WIDTH]), self.trig_count(r)))
                elif which == 3:
                    ev.append(("w", isa.REG_MATCH_CTRL, self.match_ctrl(r)))
                elif which == 4:
                    ev.append(("w", isa.REG_CRC_CTRL, isa.crc_ctrl(en=r.getrandbits(1), lane=r.randrange(4),
                                                                   out=r.getrandbits(1))))
                elif which == 5:
                    ev.append(("w", isa.REG_CRC, r.getrandbits(32)))
                else:
                    ev.append(("w", isa.REG_IRQ_FORCE, 1 << r.randrange(8)))     # fire a trigger
        if r.random() < self.p_pop:
            ev.append(("pop", r.randrange(self.lanes)))
        if r.random() < self.p_pin:
            self.ui ^= 1 << r.randrange(8)
        if r.random() < self.p_pin:
            self.uio ^= 1 << r.randrange(8)
        return ev, self.ui, self.uio


def track_enables(sc, events):
    """Keep the scenario's idea of which lanes run in step with writes it did not plan (any register)."""
    for e in events:
        if e[0] == "w" and e[1] == isa.REG_CTRL:
            sc.en = e[2] & ((1 << sc.lanes) - 1)


def apply_to_model(core, events):
    for e in events:
        if e[0] == "w":
            core.bus_write(e[1], e[2])
        elif e[0] == "pop":
            core.rxf_pop(e[1])
