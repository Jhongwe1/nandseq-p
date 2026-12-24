# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate model of the NANDseq-P core (ISA v1.2: four lanes and the storage extensions).

`Core` models src/nandseq_core.v edge by edge: the shared instruction memory, pins, input synchronizer
and IRQ flags, the storage extensions (timestamp, WAIT timeout, trigger, match, CRC; section 9), and
the lanes. Each `Lane` is one PIO-style state machine: its configuration registers,
clock divider, execution state and its TX and RX FIFOs. docs/isa.md is the contract; section numbers in
comments point there.

Use:
    core = Core()
    core.imem_write(0, word)              # host events take effect at the next edge
    core.bus_write(isa.REG_CTRL, isa.ctrl(enable=0b0001))
    core.step(ui_in=0, uio_ext=0)         # one rising clock edge
Reads (`bus_read`, attributes) show the state between edges. The host can do one register write and one
RX pop per edge, as the SPI port does.

The attributes of lane 0 (pc, x, clkdiv, txf, ...) can also be read and written on the core itself; the
model tests use that shortcut.
"""
from collections import deque

from . import isa
from .isa import (DIRS_MASK, FDEBUG_FORCE_ERR, FDEBUG_ILLEGAL, FDEBUG_RXSTALL, FDEBUG_RXUNDER,
                  FDEBUG_TXOVER, FDEBUG_TXSTALL, FIFO_DEPTH, PINS_MASK)

M32 = 0xFFFFFFFF


def bitrev32(v):
    return int(f"{v & M32:032b}"[::-1], 2)


def rotr32(v, n):
    n &= 31
    return ((v >> n) | (v << (32 - n))) & M32 if n else v & M32


def write_range(old, base, count, value):
    """Write `count` bits of `value` to bits base, base+1, ... of a 32-bit pin vector, wrapping at 32."""
    for i in range(min(count, 32)):
        p = (base + i) & 31
        old = (old & ~(1 << p)) | (((value >> i) & 1) << p)
    return old & M32


def range_mask(base, count):
    return write_range(0, base, count, M32)


LANE_STATE = ("pc", "x", "y", "isr", "isr_count", "osr", "osr_count", "delay", "stalled",
              "exec_valid", "exec_latch", "force_valid", "force_word")
LANE_ATTRS = LANE_STATE + ("div", "txf", "rxf", "fdebug", "en", "clkdiv", "execctrl", "shiftctrl", "pinctrl")


class Lane:
    """One lane: configuration, divider, execution state and FIFOs (a PIO state machine)."""

    def __init__(self, index):
        self.index = index
        self.en = 0
        self.clkdiv = isa.RESET_CLKDIV
        self.execctrl = isa.RESET_EXECCTRL
        self.shiftctrl = isa.RESET_SHIFTCTRL
        self.pinctrl = isa.RESET_PINCTRL
        self.restart()

    def restart(self):
        """RESTART (section 10.2): the lane and its FIFOs; not configuration, memory, pins or IRQ flags."""
        self.pc = 0
        self.x = self.y = 0
        self.isr, self.isr_count = 0, 0
        self.osr, self.osr_count = 0, 32
        self.delay = 0
        self.stalled = 0
        self.exec_valid, self.exec_latch = 0, 0
        self.force_valid, self.force_word = 0, 0     # a forced instruction waiting for its edge (10.3)
        self.div = 0
        self.txf = deque()
        self.rxf = deque()
        self.fdebug = 0

    def cfg(self):
        e, s, p = self.execctrl, self.shiftctrl, self.pinctrl
        return {
            "clkdiv_int": (self.clkdiv >> 16) & 0xFFFF,
            "side_en": (e >> 30) & 1, "side_pindir": (e >> 29) & 1, "jmp_pin": (e >> 24) & 31,
            "wrap_top": (e >> 12) & 31, "wrap_bottom": (e >> 7) & 31,
            "status_sel": (e >> 5) & 3, "status_n": e & 31,
            "pull_thresh": ((s >> 25) & 31) or 32, "push_thresh": ((s >> 20) & 31) or 32,
            "out_right": (s >> 19) & 1, "in_right": (s >> 18) & 1,
            "autopull": (s >> 17) & 1, "autopush": (s >> 16) & 1, "in_count": (s & 31) or 32,
            "sideset_count": min((p >> 29) & 7, 5), "set_count": min((p >> 26) & 7, 5),
            "out_count": min((p >> 20) & 63, 32), "in_base": (p >> 15) & 31,
            "sideset_base": (p >> 10) & 31, "set_base": (p >> 5) & 31, "out_base": p & 31,
        }


class Core:
    def __init__(self, imem=None, lanes=isa.LANES):
        self.nlanes = lanes
        self.reset()
        if imem:
            for a, w in enumerate(imem):
                self.imem[a] = w & 0xFFFF

    # ------------------------------------------------------------ reset
    def reset(self):
        """rst_n: everything to its reset value (section 10.2)."""
        self.imem = [0] * isa.IMEM_WORDS
        self.pins = 0
        self.dirs = 0
        self.oeinv = 0
        self.irq = 0
        self.sync1 = 0
        self.sync2 = 0
        self.lanes = [Lane(k) for k in range(self.nlanes)]
        self._events = []
        # storage extensions (section 9)
        self.ts = 0
        self.nsctrl = 0
        self.trig_ctrl = isa.RESET_TRIG_CTRL
        self.trig_delay = self.trig_width = 0
        self.trig_state, self.trig_cnt = isa.TRIG_OFF, 0
        self.match_ctrl, self.match_last = 0, 0
        self.crc_ctrl = 0
        self.crc_state = M32              # the CRC register; CRC reads its inverse, so 0 at reset
        self.crc_valid, self.crc_byte = 0, 0

    # ------------------------------------------------------- host side
    def bus_write(self, index, value):
        """One register write, at the next edge."""
        self._events.append(("w", index & 0xFF, value & M32))

    def rxf_pop(self, lane):
        """Pop at the next edge; returns the word the host reads (the head now, or 0 if empty)."""
        self._events.append(("pop", lane))
        q = self.lanes[lane].rxf if lane < self.nlanes else None
        return q[0] if q else 0

    def rxf_under(self, lane):
        """The host has read this lane's RX FIFO while it was empty: RXUNDER at the next edge, and no pop."""
        self._events.append(("under", lane))

    def imem_write(self, addr, word):
        self.bus_write(isa.REG_INSTR_MEM0 + (addr & 31), word & 0xFFFF)

    def txf_push(self, value, lane=0):
        self.bus_write(isa.reg_txf(lane), value)

    def force(self, word, lane=0):
        self.bus_write(isa.reg_sm(lane, isa.SM_INSTR), word & 0xFFFF)

    def bus_read(self, index):
        L = self.lanes
        if index == isa.REG_CTRL:
            return sum(l.en << k for k, l in enumerate(L))
        if index == isa.REG_FSTAT:
            v = sum(0x01010100 << k for k in range(self.nlanes, isa.LANES))   # not there: empty, and TX full (14.2)
            for k, l in enumerate(L):
                v |= ((len(l.rxf) == FIFO_DEPTH) << k) | ((not l.rxf) << (8 + k))
                v |= ((len(l.txf) == FIFO_DEPTH) << (16 + k)) | ((not l.txf) << (24 + k))
            return v
        if index == isa.REG_FDEBUG:
            return sum(((l.fdebug & f) != 0) << (b + k) for k, l in enumerate(L)
                       for f, b in isa.FDEBUG_REG_BIT.items())
        if index == isa.REG_FLEVEL:
            return sum((len(l.txf) << (8 * k)) | (len(l.rxf) << (8 * k + 4)) for k, l in enumerate(L))
        if isa.REG_RXF0 <= index < isa.REG_RXF0 + isa.LANES:
            k = index - isa.REG_RXF0
            return L[k].rxf[0] if k < self.nlanes and L[k].rxf else 0
        if index == isa.REG_IRQ:
            return self.irq
        if index == isa.REG_DBG_PADOUT:
            return self.pins
        if index == isa.REG_DBG_PADOE:
            return self.dirs | isa.PADOE_FIXED
        if index == isa.REG_DBG_CFGINFO:
            return isa.cfginfo(self.nlanes)
        if isa.REG_SM0 <= index < isa.REG_SM0 + isa.SM_STRIDE * self.nlanes:
            l = L[(index - isa.REG_SM0) // isa.SM_STRIDE]
            r = (index - isa.REG_SM0) % isa.SM_STRIDE
            if r == isa.SM_CLKDIV:
                return l.clkdiv
            if r == isa.SM_EXECCTRL:
                return l.execctrl | (l.stalled << 31)
            if r == isa.SM_SHIFTCTRL:
                return l.shiftctrl
            if r == isa.SM_ADDR:
                return l.pc
            if r == isa.SM_INSTR:
                if l.force_valid:
                    return l.force_word
                return l.exec_latch if l.exec_valid else self.imem[l.pc]
            return l.pinctrl
        if index == isa.REG_ID:
            return isa.ID_VALUE
        if index == isa.REG_NSDEBUG:
            return sum(((l.fdebug & f) != 0) << (b + k) for k, l in enumerate(L)
                       for f, b in isa.NSDEBUG_REG_BIT.items())
        if index == isa.REG_PAD_OEINV:
            return self.oeinv
        if index == isa.REG_TS:
            return self.ts
        if index == isa.REG_NSCTRL:
            return self.nsctrl
        if index == isa.REG_TRIG_CTRL:
            return self.trig_ctrl | (self.trig_state << 16)
        if index == isa.REG_TRIG_DELAY:
            return self.trig_delay
        if index == isa.REG_TRIG_WIDTH:
            return self.trig_width
        if index == isa.REG_MATCH_CTRL:
            return self.match_ctrl
        if index == isa.REG_CRC_CTRL:
            return self.crc_ctrl
        if index == isa.REG_CRC:
            return ~self.crc_state & M32
        if isa.REG_LANE_DBG0 <= index < isa.REG_LANE_DBG0 + isa.LANE_DBG_STRIDE * self.nlanes:
            l = L[(index - isa.REG_LANE_DBG0) // isa.LANE_DBG_STRIDE]
            r = (index - isa.REG_LANE_DBG0) % isa.LANE_DBG_STRIDE
            if r == isa.DBG_X:
                return l.x
            if r == isa.DBG_Y:
                return l.y
            if r == isa.DBG_ISR:
                return l.isr
            if r == isa.DBG_OSR:
                return l.osr
            if r == isa.DBG_SHIFTCNT:
                return l.isr_count | (l.osr_count << 8)
            if r == isa.DBG_STATE:
                return (l.delay | (l.stalled << 8) | (l.exec_valid << 9)
                        | ((l.exec_latch if l.exec_valid else 0) << 16))
            if r == isa.DBG_DIV:
                return l.div
        return 0

    def status_byte(self):
        """MISO status byte: RX not empty for lanes 3..0, then TX full for lanes 3..0. A lane that is not
        there is full (14.2)."""
        rx = tx = 0
        for k in range(isa.LANES):
            if k < self.nlanes:
                rx |= bool(self.lanes[k].rxf) << k
                tx |= (len(self.lanes[k].txf) == FIFO_DEPTH) << k
            else:
                tx |= 1 << k
        return (rx << 4) | tx

    # --------------------------------------------------------- pins
    def raw_inputs(self, ui_in=0, uio_ext=0):
        """The 32-bit pin input vector before the synchronizer (section 4)."""
        oe = self.uio_oe
        uio_pad = ((oe & self.pins) | (~oe & uio_ext)) & 0xFF
        return (uio_pad | (self.uo_lane << 8) | ((ui_in & 0xFF) << 16)) & M32

    @property
    def uio_out(self):
        return self.pins & 0xFF

    @property
    def uio_oe(self):
        return (self.dirs ^ self.oeinv) & 0xFF

    @property
    def uo_lane(self):
        """uo_out[6:0]: the lanes' levels of pins 8-14, with the trigger's pin over them (9.3)."""
        v = (self.pins >> 8) & 0x7F
        pin = (self.trig_ctrl >> 8) & 7
        if pin != 7:
            level = int(self.trig_state == isa.TRIG_PULSE) ^ ((self.trig_ctrl >> 11) & 1)
            v = (v & ~(1 << pin)) | (level << pin)
        return v

    # --------------------------------------------------------- one edge
    def step(self, ui_in=0, uio_ext=0):
        """One rising clock edge. Every decision uses the state from before the edge (section 5.2)."""
        events, self._events = self._events, []
        writes = [e for e in events if e[0] == "w"]
        pops = [e[1] for e in events if e[0] == "pop"]
        under = [e[1] for e in events if e[0] == "under"]
        assert len(writes) <= 1 and len(pops) + len(under) <= 1, "one register write and one pop per edge"
        windex, wvalue = writes[0][1:] if writes else (None, 0)
        pop_lane = pops[0] if pops else None
        raw = self.raw_inputs(ui_in, uio_ext)

        ctrl = windex == isa.REG_CTRL
        restart_mask = (wvalue >> 4) & 15 if ctrl else 0
        divrst_mask = (wvalue >> 8) & 15 if ctrl else 0

        # Lane outcomes, all from the state before the edge
        outs = []
        for k, lane in enumerate(self.lanes):
            c = lane.cfg()
            out = _Outcome(lane)
            tick, div_n = False, lane.div
            if lane.en:
                tick = lane.div == ((c["clkdiv_int"] - 1) & 0xFFFF)
                div_n = 0 if tick else (lane.div + 1) & 0xFFFF
            if not (restart_mask >> k) & 1:
                if tick:
                    self._tick(lane, c, out)
                if lane.force_valid:
                    # section 10.3: written on the edge before, runs now. The lane is still stopped:
                    # enabling it would have been a second write on that edge.
                    assert not tick, "a forced instruction runs on a stopped lane"
                    self._run(lane, c, out, lane.force_word, forced=True)
                    out.force_valid = 0
                if windex == isa.reg_sm(k, isa.SM_INSTR):
                    if lane.en:
                        out.fdebug |= FDEBUG_FORCE_ERR       # section 10.3: dropped while the lane runs
                    else:
                        out.force_valid, out.force_word = 1, wvalue & 0xFFFF
            outs.append((out, div_n))

        # ---------------- commit: lanes in order, so a higher lane wins a pin (section 5.8)
        pins, dirs = self.pins, self.dirs
        irq_set = irq_clr = 0
        for k, lane in enumerate(self.lanes):
            out, div_n = outs[k]
            if (restart_mask >> k) & 1:
                lane.restart()
                continue
            for a in LANE_STATE:
                setattr(lane, a, getattr(out, a))
            pins = (pins & ~out.pin_mask) | (out.pin_data & out.pin_mask)
            dirs = (dirs & ~out.dir_mask) | (out.dir_data & out.dir_mask)
            lane.div = 0 if (divrst_mask >> k) & 1 else div_n
            irq_set |= out.irq_set
            irq_clr |= out.irq_clr
            fdebug_set = out.fdebug
            # TX FIFO: lane pop, then host push (a full FIFO accepts a push only if the lane popped)
            if out.tx_pop:
                lane.txf.popleft()
            if windex == isa.reg_txf(k):
                if len(lane.txf) < FIFO_DEPTH:
                    lane.txf.append(wvalue)
                else:
                    fdebug_set |= FDEBUG_TXOVER
            # RX FIFO: host pop of the old head, then lane push
            if pop_lane == k:
                if lane.rxf:
                    lane.rxf.popleft()
                else:
                    fdebug_set |= FDEBUG_RXUNDER
            if k in under:
                fdebug_set |= FDEBUG_RXUNDER
            if out.rx_push is not None:
                lane.rxf.append(out.rx_push)
            lane.fdebug |= fdebug_set
        self.pins, self.dirs = pins & PINS_MASK, dirs & DIRS_MASK

        # ---------------- storage extensions, from the state before the edge (section 9)
        ext_set, ext_clr = self._extensions(outs, restart_mask, windex, wvalue)
        irq_set |= ext_set
        irq_clr |= ext_clr

        # ---------------- the host register write (pushes and forces were handled above)
        if windex is not None:
            self._host_write(windex, wvalue, restart_mask)
            if windex == isa.REG_IRQ:
                irq_clr |= wvalue & 0xFF
            elif windex == isa.REG_IRQ_FORCE:
                irq_set |= wvalue & 0xFF
        self.irq = ((self.irq & ~irq_clr) | irq_set) & 0xFF   # set wins (section 5.8)
        self.ts = (self.ts + 1) & M32

        # ---------------- input synchronizer
        self.sync2, self.sync1 = self.sync1, raw

    def _extensions(self, outs, restart_mask, windex, wvalue):
        """Trigger (9.3), match (9.4) and CRC engine (9.5) for one edge. Every decision uses the state
        from before the edge; a host write to a unit's control register wins. Returns the IRQ flags the
        units set and clear."""
        irq_set = irq_clr = 0

        # trigger
        st, cnt = self.trig_state, self.trig_cnt
        flag = (self.trig_ctrl >> 4) & 7
        if st == isa.TRIG_ARMED:
            if (self.irq >> flag) & 1:
                st, cnt = isa.TRIG_DELAY, self.trig_delay
        elif st == isa.TRIG_DELAY:
            if cnt == 0:
                st, cnt = isa.TRIG_PULSE, self.trig_width
                irq_clr |= 1 << flag
            else:
                cnt = (cnt - 1) & isa.MASK_COUNT24
        elif st == isa.TRIG_PULSE and self.trig_width:
            if cnt == 1:
                st = isa.TRIG_DONE
            cnt = (cnt - 1) & isa.MASK_COUNT24
        if windex == isa.REG_TRIG_CTRL:
            st, cnt, irq_clr = (isa.TRIG_ARMED if wvalue & 1 else isa.TRIG_OFF), 0, 0
        self.trig_state, self.trig_cnt = st, cnt

        # match
        m = self.match_ctrl
        strobe = (self.sync2 >> ((m >> 4) & 31)) & 1
        edge = strobe != self.match_last and strobe == (0 if (m >> 9) & 1 else 1)
        qual = ((self.sync2 >> ((m >> 10) & 31)) & 1) == (m >> 15) & 1
        data = (((self.sync2 ^ (m >> 16)) & (m >> 24)) & 0xFF) == 0
        if m & 1 and edge and qual and data:
            irq_set |= 1 << ((m >> 1) & 7)
        self.match_last = strobe

        # CRC engine: fold the byte taken on the edge before; take the selected lane's byte of this edge
        crc = isa.crc32c_byte(self.crc_state, self.crc_byte) if self.crc_valid else self.crc_state
        c = self.crc_ctrl
        lane = (c >> 1) & 3
        tap = None
        if c & 1 and lane < self.nlanes and not (restart_mask >> lane) & 1:
            o = outs[lane][0]
            tap = o.tap_out if (c >> 3) & 1 else o.tap_in
        self.crc_state = (~wvalue & M32) if windex == isa.REG_CRC else crc
        self.crc_valid = int(tap is not None)
        if tap is not None:
            self.crc_byte = tap
        return irq_set, irq_clr

    def _host_write(self, index, v, restart_mask):
        L = self.lanes
        if index == isa.REG_CTRL:
            for k, l in enumerate(L):
                l.en = (v >> k) & 1
        elif index == isa.REG_FDEBUG:
            for k, l in enumerate(L):
                if not (restart_mask >> k) & 1:
                    for f, b in isa.FDEBUG_REG_BIT.items():
                        if (v >> (b + k)) & 1:
                            l.fdebug &= ~f
        elif index == isa.REG_NSDEBUG:
            for k, l in enumerate(L):
                for f, b in isa.NSDEBUG_REG_BIT.items():
                    if (v >> (b + k)) & 1:
                        l.fdebug &= ~f
        elif index == isa.REG_PAD_OEINV:
            self.oeinv = v & 0xFF
        elif index == isa.REG_NSCTRL:
            self.nsctrl = v & isa.MASK_NSCTRL
        elif index == isa.REG_TRIG_CTRL:
            self.trig_ctrl = v & isa.MASK_TRIG_CTRL          # the state was set in _extensions
        elif index == isa.REG_TRIG_DELAY:
            self.trig_delay = v & isa.MASK_COUNT24
        elif index == isa.REG_TRIG_WIDTH:
            self.trig_width = v & isa.MASK_COUNT24
        elif index == isa.REG_MATCH_CTRL:
            self.match_ctrl = v
        elif index == isa.REG_CRC_CTRL:
            self.crc_ctrl = v & isa.MASK_CRC_CTRL
        elif isa.REG_INSTR_MEM0 <= index < isa.REG_INSTR_MEM0 + isa.IMEM_WORDS:
            self.imem[index - isa.REG_INSTR_MEM0] = v & 0xFFFF
        elif isa.REG_SM0 <= index < isa.REG_SM0 + isa.SM_STRIDE * self.nlanes:
            l = L[(index - isa.REG_SM0) // isa.SM_STRIDE]
            r = (index - isa.REG_SM0) % isa.SM_STRIDE
            if r == isa.SM_CLKDIV:
                l.clkdiv = v & isa.MASK_CLKDIV
            elif r == isa.SM_EXECCTRL:
                l.execctrl = v & isa.MASK_EXECCTRL
            elif r == isa.SM_SHIFTCTRL:
                l.shiftctrl = v & isa.MASK_SHIFTCTRL
            elif r == isa.SM_PINCTRL:
                l.pinctrl = v & isa.MASK_PINCTRL

    # ------------------------------------------------------- lane tick
    def _tick(self, lane, c, out):
        if lane.delay:
            out.delay = lane.delay - 1
            self._refill(lane, c, out)
            return
        if lane.exec_valid:
            self._run(lane, c, out, lane.exec_latch, from_exec=True)
        else:
            self._run(lane, c, out, self.imem[lane.pc])

    def _refill(self, lane, c, out):
        """Section 5.6: end-of-tick autopull refill."""
        if c["autopull"] and out.osr_count >= c["pull_thresh"] and lane.txf and not out.tx_pop:
            out.osr, out.osr_count, out.tx_pop = lane.txf[0], 0, True

    def _in_pins(self, c):
        v = rotr32(self.sync2, c["in_base"])
        if c["in_count"] < 32:
            v &= (1 << c["in_count"]) - 1
        return v

    @staticmethod
    def _irq_index(lane, idx5):
        mode, i = (idx5 >> 3) & 3, idx5 & 7
        if mode == 2:                                        # rel
            i = (i & 4) | ((i + lane.index) & 3)
        return i

    def _status(self, lane, c):
        sel, n = c["status_sel"], c["status_n"]
        if sel == 0:
            hit = len(lane.txf) < n
        elif sel == 1:
            hit = len(lane.rxf) < n
        elif sel == 2:
            hit = (self.irq >> (n & 7)) & 1
        else:
            hit = False
        return M32 if hit else 0

    def _run(self, lane, c, out, word, from_exec=False, forced=False):
        """Execute one instruction (section 5.2). Fills `out`; returns nothing."""
        first = forced or not lane.stalled
        op, a, b = word >> 13, (word >> 5) & 7, word & 31
        n = b or 32

        # delay and side-set split (section 6)
        ssc = c["sideset_count"]
        dss = (word >> 8) & 31
        delay_val = dss & ((1 << (5 - ssc)) - 1)
        ss_on, ss_val, ss_n = False, 0, 0
        if ssc:
            ss = dss >> (5 - ssc)
            if c["side_en"]:
                ss_on, ss_val, ss_n = bool((ss >> (ssc - 1)) & 1), ss & ((1 << (ssc - 1)) - 1), ssc - 1
            else:
                ss_on, ss_val, ss_n = True, ss, ssc

        x, y, osr, isr = lane.x, lane.y, lane.osr, lane.isr
        stall = False
        keep_x = False                    # a WAIT with a timeout spends X while it stalls (9.2)
        tap = None                        # the byte an IN PINS or OUT PINS moves, for the CRC (9.5)
        illegal = False
        jump = None                       # new PC from JMP, OUT PC or MOV PC
        new_exec = None                   # value for the EXEC latch
        pmask = pdata = dmask = ddata = 0
        fd = 0

        if op == isa.OP_JMP:
            cond = [True, x == 0, x != 0, y == 0, y != 0, x != y,
                    bool((self.sync2 >> c["jmp_pin"]) & 1), lane.osr_count < c["pull_thresh"]][a]
            if a == 2:
                out.x = (x - 1) & M32
            if a == 4:
                out.y = (y - 1) & M32
            if cond:
                jump = b

        elif op == isa.OP_WAIT:
            pol, src = (word >> 7) & 1, (word >> 5) & 3
            if src == 0:
                bit = (self.sync2 >> b) & 1
            elif src == 1:
                bit = (self._in_pins(c) >> b) & 1
            elif src == 2:
                i = self._irq_index(lane, b)
                bit = (self.irq >> i) & 1
                if bit == pol and pol == 1:
                    out.irq_clr |= 1 << i
            else:
                if b >= 4:
                    illegal = True
                    bit = pol
                else:
                    bit = (self.sync2 >> ((c["jmp_pin"] + b) & 31)) & 1
            stall = bit != pol
            if stall and (self.nsctrl >> lane.index) & 1:     # timeout on: X is the budget (9.2)
                if x == 0:
                    stall = False                              # timed out
                else:
                    out.x = (x - 1) & M32
                    keep_x = True

        elif op == isa.OP_IN:
            src = [self._in_pins(c), x, y, 0, self.ts, self._status(lane, c), isr, osr][a]
            data = src & ((1 << n) - 1)
            if a == 0:
                tap = ("in", data & 0xFF)
            if c["in_right"]:
                new_isr = data if n == 32 else ((isr >> n) | (data << (32 - n))) & M32
            else:
                new_isr = data if n == 32 else ((isr << n) | data) & M32
            new_cnt = min(lane.isr_count + n, 32)
            if c["autopush"] and new_cnt >= c["push_thresh"]:
                if len(lane.rxf) >= FIFO_DEPTH:
                    stall = True
                    fd |= FDEBUG_RXSTALL
                else:
                    out.rx_push = new_isr
                    out.isr, out.isr_count = 0, 0
            else:
                out.isr, out.isr_count = new_isr, new_cnt

        elif op == isa.OP_OUT:
            if c["autopull"] and lane.osr_count >= c["pull_thresh"]:
                stall = True
                if not lane.txf:
                    fd |= FDEBUG_TXSTALL
            else:
                if c["out_right"]:
                    data = osr & ((1 << n) - 1)
                    out.osr = 0 if n == 32 else osr >> n
                else:
                    data = osr >> (32 - n)
                    out.osr = 0 if n == 32 else (osr << n) & M32
                out.osr_count = min(lane.osr_count + n, 32)
                if a == 0:
                    pmask = range_mask(c["out_base"], c["out_count"])
                    pdata = write_range(0, c["out_base"], c["out_count"], data)
                    tap = ("out", data & 0xFF)
                elif a == 1:
                    out.x = data
                elif a == 2:
                    out.y = data
                elif a == 4:
                    dmask = range_mask(c["out_base"], c["out_count"])
                    ddata = write_range(0, c["out_base"], c["out_count"], data)
                elif a == 5:
                    jump = data & 31
                elif a == 6:
                    out.isr, out.isr_count = data, n
                elif a == 7:
                    new_exec = data & 0xFFFF

        elif op == isa.OP_PUSHPULL:
            if b != 0:
                illegal = True
            elif not (word >> 7) & 1:                        # PUSH
                iffull, block = (word >> 6) & 1, (word >> 5) & 1
                if iffull and lane.isr_count < c["push_thresh"]:
                    pass
                elif len(lane.rxf) >= FIFO_DEPTH:
                    fd |= FDEBUG_RXSTALL
                    if block:
                        stall = True
                    else:
                        out.isr, out.isr_count = 0, 0        # word lost
                else:
                    out.rx_push = isr
                    out.isr, out.isr_count = 0, 0
            else:                                            # PULL
                ifempty, block = (word >> 6) & 1, (word >> 5) & 1
                if ifempty and lane.osr_count < c["pull_thresh"]:
                    pass
                elif c["autopull"] and lane.osr_count == 0:
                    pass                                     # fence: the OSR is full
                elif not lane.txf:
                    if block:
                        stall = True
                        fd |= FDEBUG_TXSTALL
                    else:
                        out.osr, out.osr_count = x, 0
                else:
                    out.osr, out.osr_count, out.tx_pop = lane.txf[0], 0, True

        elif op == isa.OP_MOV:
            mop, srcsel = (word >> 3) & 3, word & 7
            if mop == 3:
                illegal = True
            else:
                v = [self._in_pins(c), x, y, 0, self.ts, self._status(lane, c), isr, osr][srcsel]
                if mop == 1:
                    v = ~v & M32
                elif mop == 2:
                    v = bitrev32(v)
                if a == 0:
                    pmask = range_mask(c["out_base"], c["out_count"])
                    pdata = write_range(0, c["out_base"], c["out_count"], v)
                elif a == 1:
                    out.x = v
                elif a == 2:
                    out.y = v
                elif a == 3:
                    dmask = range_mask(c["out_base"], c["out_count"])
                    ddata = write_range(0, c["out_base"], c["out_count"], v)
                elif a == 4:
                    new_exec = v & 0xFFFF
                elif a == 5:
                    jump = v & 31
                elif a == 6:
                    out.isr, out.isr_count = v, 0
                else:
                    out.osr, out.osr_count = v, 0

        elif op == isa.OP_IRQ:
            if (word >> 7) & 1:
                illegal = True
            else:
                clr, wait = (word >> 6) & 1, (word >> 5) & 1
                i = self._irq_index(lane, b)
                if clr:
                    out.irq_clr |= 1 << i
                elif first:
                    out.irq_set |= 1 << i
                    stall = bool(wait)
                else:
                    stall = bool((self.irq >> i) & 1)

        else:                                                # SET
            if a == 0:
                pmask = range_mask(c["set_base"], c["set_count"])
                pdata = write_range(0, c["set_base"], c["set_count"], b)
            elif a == 1:
                out.x = b
            elif a == 2:
                out.y = b
            elif a == 4:
                dmask = range_mask(c["set_base"], c["set_count"])
                ddata = write_range(0, c["set_base"], c["set_count"], b)
            else:
                illegal = True

        if forced and stall:
            out.drop_all()
            out.fdebug |= FDEBUG_FORCE_ERR
            return

        # side-set: first tick only, wins over OUT/SET/MOV on the same pin (section 5.5)
        if first and ss_on and ss_n:
            m = range_mask(c["sideset_base"], ss_n)
            d = write_range(0, c["sideset_base"], ss_n, ss_val)
            if c["side_pindir"]:
                dmask, ddata = dmask | m, (ddata & ~m) | d
            else:
                pmask, pdata = pmask | m, (pdata & ~m) | d
        out.pin_mask, out.pin_data, out.dir_mask, out.dir_data = pmask, pdata, dmask, ddata
        out.fdebug |= fd | (FDEBUG_ILLEGAL if illegal else 0)

        if stall:
            out.stalled = 1
            # a stalled instruction changes nothing else (IRQ wait has set its flag above)
            for k in ("y", "isr", "isr_count", "osr", "osr_count") + (() if keep_x else ("x",)):
                setattr(out, k, getattr(lane, k))
            out.rx_push = None
            out.tx_pop = False
            out.irq_clr = 0
        else:
            out.stalled = 0
            if tap is not None:
                if tap[0] == "in":
                    out.tap_in = tap[1]
                else:
                    out.tap_out = tap[1]
            if jump is not None:
                out.pc = jump
            elif from_exec or forced:
                out.pc = lane.pc
            elif lane.pc == c["wrap_top"]:
                out.pc = c["wrap_bottom"]
            else:
                out.pc = (lane.pc + 1) & 31
            is_exec = new_exec is not None
            out.delay = 0 if (is_exec or forced) else delay_val
            if is_exec:
                out.exec_valid, out.exec_latch = 1, new_exec
            elif from_exec or forced:
                out.exec_valid = 0
        if not forced:
            self._refill(lane, c, out)


class _Outcome:
    """Next-state values of one lane for one edge; starts as 'nothing changes'."""

    def __init__(self, lane):
        self._lane = lane
        for k in LANE_STATE:
            setattr(self, k, getattr(lane, k))
        self.pin_mask = self.pin_data = self.dir_mask = self.dir_data = 0
        self.irq_set = self.irq_clr = 0
        self.fdebug = 0
        self.tx_pop = False
        self.rx_push = None
        self.tap_in = self.tap_out = None     # byte for the CRC engine (9.5)

    def drop_all(self):
        self.__init__(self._lane)


def _lane0_property(name):
    return property(lambda core: getattr(core.lanes[0], name),
                    lambda core, v: setattr(core.lanes[0], name, v))


for _name in LANE_ATTRS:
    setattr(Core, _name, _lane0_property(_name))


# ----------------------------------------------------------- helpers
def lane_state(lane):
    return {
        "en": lane.en, "pc": lane.pc, "delay": lane.delay, "stalled": lane.stalled,
        "xv": lane.exec_valid, "xl": lane.exec_latch if lane.exec_valid else 0,
        "fv": lane.force_valid, "fi": lane.force_word if lane.force_valid else 0,
        "x": lane.x, "y": lane.y, "isr": lane.isr, "ic": lane.isr_count,
        "osr": lane.osr, "oc": lane.osr_count, "div": lane.div, "fdebug": lane.fdebug,
        "clkdiv": lane.clkdiv >> 16, "execctrl": lane.execctrl, "shiftctrl": lane.shiftctrl,
        "pinctrl": lane.pinctrl, "txf": list(lane.txf), "rxf": list(lane.rxf),
    }


def ext_state(core):
    """The storage extensions' state (section 9), as compared by the differential test."""
    return {"ts": core.ts, "nsctrl": core.nsctrl, "tctrl": core.trig_ctrl, "tdelay": core.trig_delay,
            "twidth": core.trig_width, "tstate": core.trig_state, "tcnt": core.trig_cnt,
            "mctrl": core.match_ctrl, "mlast": core.match_last, "cctrl": core.crc_ctrl,
            "crc": core.crc_state, "cvalid": core.crc_valid, "cbyte": core.crc_byte}


def state(core):
    """All architectural state, as compared by the differential test."""
    return {"pins": core.pins, "dirs": core.dirs, "oeinv": core.oeinv, "irq": core.irq, "imem": list(core.imem),
            "uo": core.uo_lane, "ext": ext_state(core), "lanes": [lane_state(lane) for lane in core.lanes]}


def uart_decode(samples, bit_cycles, pin=0):
    """Decode 8N1 bytes from a per-cycle list of pin levels; returns (bytes, framing_errors)."""
    out, errors, i, n = bytearray(), 0, 1, len(samples)
    bit = lambda k: (samples[k] >> pin) & 1  # noqa: E731
    while i < n:
        if bit(i - 1) == 1 and bit(i) == 0:                  # falling edge: start bit
            mid = i + bit_cycles // 2
            if mid + 9 * bit_cycles >= n:
                break
            if bit(mid) != 0:
                i += 1
                continue
            value = sum(bit(mid + (k + 1) * bit_cycles) << k for k in range(8))
            if bit(mid + 9 * bit_cycles) != 1:
                errors += 1
            out.append(value)
            i = mid + 9 * bit_cycles
        else:
            i += 1
    return bytes(out), errors
