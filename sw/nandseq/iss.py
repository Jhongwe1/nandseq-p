# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate model of the NANDseq-P core (ISA v1, one lane).

`Core` models src/nandseq_core.v edge by edge: configuration registers, instruction memory, one lane,
its TX and RX FIFOs, the pin registers, the input synchronizer and the IRQ flags. docs/isa.md is the
contract; section numbers in comments point there.

Use:
    core = Core()
    core.imem_write(0, word)         # host events take effect at the next edge
    core.bus_write(REG_CTRL, CTRL_EN)
    core.step(ui_in=0, uio_ext=0)    # one rising clock edge
Reads (`bus_read`, `rxf_head`, attributes) show the state between edges.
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


class Core:
    LANE_ID = 0

    def __init__(self, imem=None):
        self.reset()
        if imem:
            for a, w in enumerate(imem):
                self.imem[a] = w & 0xFFFF

    # ------------------------------------------------------------ reset
    def reset(self):
        """rst_n: everything to its reset value (section 10.2)."""
        self.imem = [0] * isa.IMEM_WORDS
        self.en = 0
        self.clkdiv = isa.RESET_CLKDIV
        self.execctrl = isa.RESET_EXECCTRL
        self.shiftctrl = isa.RESET_SHIFTCTRL
        self.pinctrl = isa.RESET_PINCTRL
        self.pins = 0
        self.dirs = 0
        self.irq = 0
        self.sync1 = 0
        self.sync2 = 0
        self._lane_reset()
        self._events = []

    def _lane_reset(self):
        """RESTART: the lane and its FIFOs, not configuration, memory, pins or IRQ flags."""
        self.pc = 0
        self.x = self.y = 0
        self.isr, self.isr_count = 0, 0
        self.osr, self.osr_count = 0, 32
        self.delay = 0
        self.stalled = 0
        self.exec_valid, self.exec_latch = 0, 0
        self.div = 0
        self.txf = deque()
        self.rxf = deque()
        self.fdebug = 0

    # ----------------------------------------------------- config fields
    def _cfg(self):
        e, s, p = self.execctrl, self.shiftctrl, self.pinctrl
        c = {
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
        return c

    # ------------------------------------------------------- host side
    def imem_write(self, addr, word):
        self._events.append(("imem", addr & 31, word & 0xFFFF))

    def bus_write(self, reg, value):
        self._events.append(("reg", reg, value & M32))

    def txf_push(self, value):
        self._events.append(("push", value & M32))

    def rxf_pop(self):
        """Pop at the next edge; returns the word the host reads (the head now, or 0 if empty)."""
        self._events.append(("pop",))
        return self.rxf[0] if self.rxf else 0

    def force(self, word):
        self._events.append(("force", word & 0xFFFF))

    def bus_read(self, reg):
        if reg == isa.REG_CTRL:
            return self.en
        if reg == isa.REG_CLKDIV:
            return self.clkdiv
        if reg == isa.REG_EXECCTRL:
            return self.execctrl | (self.stalled << 31)
        if reg == isa.REG_SHIFTCTRL:
            return self.shiftctrl
        if reg == isa.REG_PINCTRL:
            return self.pinctrl
        if reg in (isa.REG_IRQ, isa.REG_IRQ_FORCE):
            return self.irq
        if reg == isa.REG_FSTAT:
            return (self.pc | (len(self.txf) << 8) | (len(self.rxf) << 12) | (self.en << 16)
                    | (self.stalled << 17) | (self.exec_valid << 18) | (self.delay << 19))
        if reg == isa.REG_FDEBUG:
            return self.fdebug
        if reg == isa.REG_ID:
            return isa.ID_VALUE
        if reg == isa.REG_X:
            return self.x
        if reg == isa.REG_Y:
            return self.y
        if reg == isa.REG_ISR:
            return self.isr
        if reg == isa.REG_OSR:
            return self.osr
        if reg == isa.REG_SHIFTCNT:
            return self.isr_count | (self.osr_count << 8)
        return 0

    # --------------------------------------------------------- pins
    def raw_inputs(self, ui_in=0, uio_ext=0):
        """The 32-bit pin input vector before the synchronizer (section 4)."""
        uio_pad = ((self.dirs & self.pins) | (~self.dirs & uio_ext)) & 0xFF
        return (uio_pad | (((self.pins >> 8) & 0x7F) << 8) | ((ui_in & 0xFF) << 16)) & M32

    @property
    def uio_out(self):
        return self.pins & 0xFF

    @property
    def uio_oe(self):
        return self.dirs & 0xFF

    @property
    def uo_lane(self):
        """uo_out[6:0]."""
        return (self.pins >> 8) & 0x7F

    # --------------------------------------------------------- one edge
    def step(self, ui_in=0, uio_ext=0):
        """One rising clock edge. Every decision uses the state from before the edge (section 5.2)."""
        events, self._events = self._events, []
        c = self._cfg()
        raw = self.raw_inputs(ui_in, uio_ext)

        reg_writes = [(e[1], e[2]) for e in events if e[0] == "reg"]
        restart = any(r == isa.REG_CTRL and v & isa.CTRL_RESTART for r, v in reg_writes)
        div_restart = any(r == isa.REG_CTRL and v & isa.CTRL_CLKDIV_RESTART for r, v in reg_writes)
        host_push = [e[1] for e in events if e[0] == "push"]
        host_pop = any(e[0] == "pop" for e in events)
        force = next((e[1] for e in events if e[0] == "force"), None)

        # Lane outcome for this edge
        out = _Outcome(self)
        tick = False
        div_n = self.div
        if self.en:
            wrap = self.div == ((c["clkdiv_int"] - 1) & 0xFFFF)
            tick = wrap
            div_n = 0 if wrap else (self.div + 1) & 0xFFFF
        if not restart:
            if tick:
                self._tick(c, out)
            if force is not None:
                if self.en:
                    out.fdebug |= FDEBUG_FORCE_ERR       # section 10.3: dropped while the lane runs
                else:
                    self._run(c, out, force, forced=True)

        # ---------------- commit lane state
        if restart:
            irq_set = irq_clr = 0
            self._lane_reset()
            self.div = 0
        else:
            for k in ("pc", "x", "y", "isr", "isr_count", "osr", "osr_count", "delay", "stalled",
                      "exec_valid", "exec_latch"):
                setattr(self, k, getattr(out, k))
            self.pins, self.dirs = out.pins & PINS_MASK, out.dirs & DIRS_MASK
            self.div = 0 if div_restart else div_n
            irq_set, irq_clr = out.irq_set, out.irq_clr
            fdebug_set = out.fdebug

            # TX FIFO: lane pop, then host push (a full FIFO accepts a push only if the lane popped)
            if out.tx_pop:
                self.txf.popleft()
            for v in host_push:
                if len(self.txf) < FIFO_DEPTH:
                    self.txf.append(v)
                else:
                    fdebug_set |= FDEBUG_TXOVER
            # RX FIFO: host pop of the old head, then lane push
            if host_pop:
                if self.rxf:
                    self.rxf.popleft()
                else:
                    fdebug_set |= FDEBUG_RXUNDER
            if out.rx_push is not None:
                self.rxf.append(out.rx_push)
            self.fdebug |= fdebug_set

        # ---------------- host register writes and memory writes
        for kind, *args in events:
            if kind == "imem":
                self.imem[args[0]] = args[1]
            elif kind == "reg":
                r, v = args
                if r == isa.REG_CTRL:
                    self.en = v & 1
                elif r == isa.REG_CLKDIV:
                    self.clkdiv = v & isa.MASK_CLKDIV
                elif r == isa.REG_EXECCTRL:
                    self.execctrl = v & isa.MASK_EXECCTRL
                elif r == isa.REG_SHIFTCTRL:
                    self.shiftctrl = v & isa.MASK_SHIFTCTRL
                elif r == isa.REG_PINCTRL:
                    self.pinctrl = v & isa.MASK_PINCTRL
                elif r == isa.REG_IRQ:
                    irq_clr |= v & 0xFF
                elif r == isa.REG_IRQ_FORCE:
                    irq_set |= v & 0xFF
                elif r == isa.REG_FDEBUG and not restart:
                    self.fdebug &= ~v & 0x3F
        self.irq = ((self.irq & ~irq_clr) | irq_set) & 0xFF   # set wins (section 5.8)

        # ---------------- input synchronizer
        self.sync2, self.sync1 = self.sync1, raw

    # ------------------------------------------------------- lane tick
    def _tick(self, c, out):
        if self.delay:
            out.delay = self.delay - 1
            self._refill(c, out)
            return
        if self.exec_valid:
            self._run(c, out, self.exec_latch, from_exec=True)
        else:
            self._run(c, out, self.imem[self.pc])

    def _refill(self, c, out):
        """Section 5.6: end-of-tick autopull refill."""
        if c["autopull"] and out.osr_count >= c["pull_thresh"] and self.txf and not out.tx_pop:
            out.osr, out.osr_count, out.tx_pop = self.txf[0], 0, True

    def _in_pins(self, c):
        v = rotr32(self.sync2, c["in_base"])
        if c["in_count"] < 32:
            v &= (1 << c["in_count"]) - 1
        return v

    def _irq_index(self, idx5):
        mode, i = (idx5 >> 3) & 3, idx5 & 7
        if mode == 2:                                        # rel
            i = (i & 4) | ((i + self.LANE_ID) & 3)
        return i

    def _status(self, c):
        sel, n = c["status_sel"], c["status_n"]
        if sel == 0:
            hit = len(self.txf) < n
        elif sel == 1:
            hit = len(self.rxf) < n
        elif sel == 2:
            hit = (self.irq >> (n & 7)) & 1
        else:
            hit = False
        return M32 if hit else 0

    def _run(self, c, out, word, from_exec=False, forced=False):
        """Execute one instruction (section 5.2). Fills `out`; returns nothing."""
        first = forced or not self.stalled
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

        x, y, osr, isr = self.x, self.y, self.osr, self.isr
        stall = False
        illegal = False
        jump = None                       # new PC from JMP, OUT PC or MOV PC
        new_exec = None                   # value for the EXEC latch
        pins, dirs = self.pins, self.dirs
        fd = 0

        if op == isa.OP_JMP:
            cond = [True, x == 0, x != 0, y == 0, y != 0, x != y,
                    bool((self.sync2 >> c["jmp_pin"]) & 1), self.osr_count < c["pull_thresh"]][a]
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
                i = self._irq_index(b)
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

        elif op == isa.OP_IN:
            src = [self._in_pins(c), x, y, 0, None, self._status(c), isr, osr][a]
            if src is None:
                illegal = True
            else:
                data = src & ((1 << n) - 1)
                if c["in_right"]:
                    new_isr = data if n == 32 else ((isr >> n) | (data << (32 - n))) & M32
                else:
                    new_isr = data if n == 32 else ((isr << n) | data) & M32
                new_cnt = min(self.isr_count + n, 32)
                if c["autopush"] and new_cnt >= c["push_thresh"]:
                    if len(self.rxf) >= FIFO_DEPTH:
                        stall = True
                        fd |= FDEBUG_RXSTALL
                    else:
                        out.rx_push = new_isr
                        out.isr, out.isr_count = 0, 0
                else:
                    out.isr, out.isr_count = new_isr, new_cnt

        elif op == isa.OP_OUT:
            if c["autopull"] and self.osr_count >= c["pull_thresh"]:
                stall = True
                if not self.txf:
                    fd |= FDEBUG_TXSTALL
            else:
                if c["out_right"]:
                    data = osr & ((1 << n) - 1)
                    out.osr = 0 if n == 32 else osr >> n
                else:
                    data = osr >> (32 - n)
                    out.osr = 0 if n == 32 else (osr << n) & M32
                out.osr_count = min(self.osr_count + n, 32)
                if a == 0:
                    pins = write_range(pins, c["out_base"], c["out_count"], data)
                elif a == 1:
                    out.x = data
                elif a == 2:
                    out.y = data
                elif a == 4:
                    dirs = write_range(dirs, c["out_base"], c["out_count"], data)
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
                if iffull and self.isr_count < c["push_thresh"]:
                    pass
                elif len(self.rxf) >= FIFO_DEPTH:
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
                if ifempty and self.osr_count < c["pull_thresh"]:
                    pass
                elif c["autopull"] and self.osr_count == 0:
                    pass                                     # fence: the OSR is full
                elif not self.txf:
                    if block:
                        stall = True
                        fd |= FDEBUG_TXSTALL
                    else:
                        out.osr, out.osr_count = x, 0
                else:
                    out.osr, out.osr_count, out.tx_pop = self.txf[0], 0, True

        elif op == isa.OP_MOV:
            mop, srcsel = (word >> 3) & 3, word & 7
            if mop == 3 or srcsel == 4:
                illegal = True
            else:
                v = [self._in_pins(c), x, y, 0, None, self._status(c), isr, osr][srcsel]
                if mop == 1:
                    v = ~v & M32
                elif mop == 2:
                    v = bitrev32(v)
                if a == 0:
                    pins = write_range(pins, c["out_base"], c["out_count"], v)
                elif a == 1:
                    out.x = v
                elif a == 2:
                    out.y = v
                elif a == 3:
                    dirs = write_range(dirs, c["out_base"], c["out_count"], v)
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
                i = self._irq_index(b)
                if clr:
                    out.irq_clr |= 1 << i
                elif first:
                    out.irq_set |= 1 << i
                    stall = bool(wait)
                else:
                    stall = bool((self.irq >> i) & 1)

        else:                                                # SET
            if a == 0:
                pins = write_range(pins, c["set_base"], c["set_count"], b)
            elif a == 1:
                out.x = b
            elif a == 2:
                out.y = b
            elif a == 4:
                dirs = write_range(dirs, c["set_base"], c["set_count"], b)
            else:
                illegal = True

        if forced and stall:
            out.drop_all()
            out.fdebug |= FDEBUG_FORCE_ERR
            return

        # side-set: first tick only, wins over OUT/SET/MOV on the same pin (section 5.5)
        if first and ss_on and ss_n:
            if c["side_pindir"]:
                dirs = write_range(dirs, c["sideset_base"], ss_n, ss_val)
            else:
                pins = write_range(pins, c["sideset_base"], ss_n, ss_val)
        out.pins, out.dirs = pins, dirs
        out.fdebug |= fd | (FDEBUG_ILLEGAL if illegal else 0)

        if stall:
            out.stalled = 1
            # a stalled instruction changes nothing else (IRQ wait has set its flag above)
            for k in ("x", "y", "isr", "isr_count", "osr", "osr_count"):
                setattr(out, k, getattr(self, k))
            out.rx_push = None
            out.tx_pop = False
            out.irq_clr = 0
        else:
            out.stalled = 0
            if jump is not None:
                out.pc = jump
            elif from_exec or forced:
                out.pc = self.pc
            elif self.pc == c["wrap_top"]:
                out.pc = c["wrap_bottom"]
            else:
                out.pc = (self.pc + 1) & 31
            is_exec = new_exec is not None
            out.delay = 0 if (is_exec or forced) else delay_val
            if is_exec:
                out.exec_valid, out.exec_latch = 1, new_exec
            elif from_exec or forced:
                out.exec_valid = 0
        if not forced:
            self._refill(c, out)


class _Outcome:
    """Next-state values for one edge; starts as 'nothing changes'."""

    def __init__(self, s):
        self._s = s
        for k in ("pc", "x", "y", "isr", "isr_count", "osr", "osr_count", "delay", "stalled",
                  "exec_valid", "exec_latch", "pins", "dirs"):
            setattr(self, k, getattr(s, k))
        self.irq_set = self.irq_clr = 0
        self.fdebug = 0
        self.tx_pop = False
        self.rx_push = None

    def drop_all(self):
        self.__init__(self._s)


# ----------------------------------------------------------- helpers
def state(core):
    """All architectural state, as compared by the differential test."""
    return {
        "pc": core.pc, "delay": core.delay, "stalled": core.stalled,
        "xv": core.exec_valid, "xl": core.exec_latch if core.exec_valid else 0,
        "x": core.x, "y": core.y, "isr": core.isr, "ic": core.isr_count,
        "osr": core.osr, "oc": core.osr_count, "div": core.div,
        "pins": core.pins, "dirs": core.dirs, "irq": core.irq, "fdebug": core.fdebug, "en": core.en,
        "txf": list(core.txf), "rxf": list(core.rxf),
    }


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
