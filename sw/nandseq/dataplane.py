# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate model of the data plane (v2 draft, docs/isa.md 14.3 to 14.9), and of a chip that has it.

SCRIPT, FEED and DRAIN are coroutines in which one `yield` is one clock cycle. A unit yields what it wants on
the clock edge at the end of the cycle: a word of BUF, a register write, a pop. It gets back that edge: whether
it got what it wanted, and what the rest of the chip looked like just before. So each unit reads like its rules
in 14.4 to 14.6. The RTL says the same with state machines; test/dp compares the two on every cycle.

    chip = Chip()
    chip.load(image.build())                              # what a BUF_WRITE does, without the SPI port
    cycles = chip.run(pins=lambda chip: (ui_in, uio_in))   # GO, then edge after edge until the script ends
    chip.dp.mem[...], chip.dp.read(isa.REG_TRACE)
"""
from typing import NamedTuple

from . import isa, script
from .iss import M32, Core


# ------------------------------------------------- what a unit can want on an edge
class Read(NamedTuple):
    """A word of BUF. It is there two edges after this one."""
    addr: int


class Write(NamedTuple):
    addr: int
    value: int


class Keep(NamedTuple):
    """The oldest word of a lane's RX FIFO into BUF."""
    addr: int
    lane: int


class Bus(NamedTuple):
    """A register write; with `room`, only if that lane's TX FIFO has room."""
    reg: int
    value: int
    room: int | None = None


class Pop(NamedTuple):
    lane: int


class Crc(NamedTuple):
    """A word through SNIFF, 4 bits on every edge: `word`, or the oldest in the RX FIFO of `lane`."""
    word: int
    lane: int | None = None


class Look(NamedTuple):
    """A register of the data plane."""
    reg: int


class Edge(NamedTuple):
    """What a unit gets back: everything as it was just before the edge."""
    ok: bool                 # it got what it wanted
    word: int                # the word of BUF it asked for two edges ago
    value: int               # Look's register
    rx: list                 # the oldest word in each lane's RX FIFO, None if there is none
    irq: int
    errors: bool
    timeout: bool


class Transfer:
    """The registers of FEED or DRAIN."""

    def __init__(self):
        self.data = self.ptr = self.count = self.lane = 0
        self.gen = self.sniff = self.store = self.check = self.inv = False
        self.flag = None

    def start(self, ctrl):
        self.lane, self.flag = ctrl & 3, (ctrl >> 8) & 7 if ctrl >> 11 & 1 else None
        self.gen, self.sniff, self.store, self.check = (bool(ctrl >> k & 1) for k in (4, 5, 6, 7))
        self.inv = bool(ctrl >> 12 & 1)


class DataPlane:
    ORDER = ("drain", "feed", "script")                    # H1: who goes first; then the host

    def __init__(self, words=1024):
        self.words = words
        self.reset()

    def reset(self):
        self.mem = [None] * self.words                     # B8: nobody knows
        self.feed, self.drain = Transfer(), Transfer()
        self.pc = self.rp = self.trace = 0
        self.commands, self.command = 0, None              # how many the script has fetched, and the last one
        self.up = self.down = self.dq = self.left = self.byte = 0
        self.poly = self.crc = self.nibble = 0
        self.lsb_first = self.high_first = False
        self.crc_owner = None
        self.timeout = self.bad = self.lost = False
        self.units = dict.fromkeys(self.ORDER)             # the coroutine of each unit at work
        self.wants = dict.fromkeys(self.ORDER)
        self.access = None                                 # the host's access to BUF, waiting for its turn
        self.on_the_way = [None, None]                     # (who, word): read on the last edge, on the one before
        self.port = None                                   # what the last edge did to BUF: (addr,) or (addr, value)
        self.host_word = 0                                 # the last word of BUF that the host asked for

    def start(self, name, *args):
        self.units[name] = getattr(self, "_" + name)(*args)
        self.wants[name] = next(self.units[name])

    def stop(self, *names):
        for name in names:
            self.units[name] = self.wants[name] = None

    # ------------------------------------------------------- the units
    @staticmethod
    def _take(want):
        """Ask until it is granted; returns that edge."""
        while not (edge := (yield want)).ok:
            pass
        return edge

    def _get(self, addr):
        yield from self._take(Read(addr))
        yield
        return (yield).word

    def _next_word(self):
        """The next word of the script. PC moves on when BUF takes the request."""
        yield from self._take(Read(self.pc))
        self.pc = self.pc + 1 & 0x3FF
        yield
        return (yield).word

    def _script(self, start):
        self.pc = start
        while True:
            c = yield from self._next_word()
            self.commands, self.command = self.commands + 1, c
            op, var, reg, n = c >> 28, c & 0x3FF, c >> 10 & 0xFF, c >> 18 & 0xFF or 256
            target = c >> 10 & 0x3FF
            if op == script.END:
                yield from self._take(Bus(isa.REG_IRQ_FORCE, reg))
                return
            edge = yield                                               # finds out what the command is
            if op == script.WRITE:
                pack, same = c >> 26 & 1, c >> 27 & 1
                for k in range(n):
                    if not pack or k % 2 == 0:
                        word = yield from self._next_word()
                    value = word if not pack else word >> 16 if k % 2 else word & 0xFFFF
                    yield from self._take(Bus(reg if same else reg + k & 0xFF, value))
            elif op == script.STORE:
                for k in range(n):
                    if k:
                        yield                                          # H4: leaves BUF to the host
                    value = (yield Look(reg + k & 0xFF)).value
                    yield from self._take(Write(self.rp, value))
                    self.rp = self.rp + 1 & 0x3FF
            elif op == script.WAIT:
                flag, clear, none = c >> 10 & 7, c >> 13 & 1, c >> 14 & 1
                left = yield from self._next_word()
                while True:
                    edge = yield
                    if not none and edge.irq >> flag & 1:
                        if clear:
                            yield from self._take(Bus(isa.REG_IRQ, 1 << flag))
                        break
                    if left == 1 or (none and left == 0):
                        self.timeout |= not none                       # S4
                        break
                    left -= left > 0
            elif op == script.LOAD:
                value = yield from self._get(var)
                yield from self._take(Bus(reg, value))
            elif op == script.ADD:
                imm = (c >> 10 & 0x3FFFF) - (c >> 27 & 1) * (1 << 18)
                value = yield from self._get(var)
                yield from self._take(Write(var, value + imm & M32))
            elif op == script.DJNZ:
                value = yield from self._get(var)
                yield from self._take(Write(var, value - 1 & M32))
                if value != 1:
                    self.pc = target
            elif op == script.JUMP:
                if [True, edge.errors, not edge.errors, edge.timeout][c & 7] if c & 7 < 4 else not edge.timeout:
                    self.pc = target
            else:
                self.bad = True                                        # S5
                return

    def _feed(self):
        t = self.feed
        while t.count:
            if t.gen:
                yield
            else:
                t.data = yield from self._get(t.ptr)
            yield from self._take(Bus(isa.reg_txf(t.lane), t.data, room=t.lane))
            t.ptr, t.count = t.ptr + 1 & 0x3FF, t.count - 1
            if t.sniff:
                yield from self._take(Crc(t.data))
            if t.gen:
                t.data = isa.xorshift32(t.data)
        yield                                                          # finds that nothing is left
        if t.flag is not None:
            yield from self._take(Bus(isa.REG_IRQ_FORCE, 1 << t.flag))

    def _drain(self):
        t = self.drain
        while t.count:
            if t.check and not t.gen:
                t.data = yield from self._get(t.ptr)
            else:
                yield
            for k in range(4) if t.check else (None,):
                while (got := (yield).rx[t.lane]) is None:
                    pass
                if t.check:
                    self._compare(got >> 8 * k & 0xFF, (t.data ^ (M32 if t.inv else 0)) >> 8 * k & 0xFF, k)
            if t.sniff:
                yield from self._take(Crc(0, lane=t.lane))
            if t.store:
                yield from self._take(Keep(t.ptr, t.lane))
            yield from self._take(Pop(t.lane))
            t.ptr, t.count = t.ptr + 1 & 0x3FF, t.count - 1
            if t.gen:
                t.data = isa.xorshift32(t.data)
        yield
        if t.flag is not None:
            yield from self._take(Bus(isa.REG_IRQ_FORCE, 1 << t.flag))

    def _compare(self, got, want, k):
        wrong = got ^ want
        if wrong and not self.dq:
            self.left, self.byte = self.drain.count, k                 # C3
        self.up = min(self.up + (wrong & got).bit_count(), 0xFFFF)     # C2
        self.down = min(self.down + (wrong & want).bit_count(), 0xFFFF)
        self.dq |= wrong

    def _clear_check(self):
        self.up = self.down = self.dq = self.left = self.byte = 0

    def _crc(self, rx):
        """SNIFF's 4 bits for this edge. Returns the unit that has all of its word through now."""
        asking = [n for n in self.ORDER if isinstance(self.wants[n], Crc)]
        owner = self.crc_owner if self.nibble else asking[0] if asking else None
        if owner not in asking:
            self.nibble, self.crc_owner = 0, None                      # nobody, or stopped in the middle
            return None
        want = self.wants[owner]
        word = want.word if want.lane is None else rx[want.lane] or 0
        data = word.to_bytes(4, "big" if self.high_first else "little")            # N2
        bits = "".join(f"{b:08b}"[::-1 if self.lsb_first else 1] for b in data)
        for bit in bits[4 * self.nibble:4 * self.nibble + 4]:                       # N1
            falls_out = self.crc >> 31
            self.crc = self.crc << 1 & M32
            if falls_out != int(bit):
                self.crc ^= self.poly
        self.nibble, self.crc_owner = (self.nibble + 1) % 8, owner
        return owner if self.nibble == 0 else None

    # ------------------------------------------------------- registers
    def running(self):
        return self.units["script"] is not None

    def read(self, reg, by_script=False):
        if reg == isa.REG_DP_INFO:
            return self.words
        if reg == isa.REG_SCRIPT_CTRL:
            return self.pc | (isa.SCRIPT_RUN if self.running() else 0)
        if reg == isa.REG_SCRIPT_RP:
            return self.rp
        if reg == isa.REG_FEED_AREA:
            return isa.area(self.feed.ptr, self.feed.count)
        if reg == isa.REG_DRAIN_AREA:
            return isa.area(self.drain.ptr, self.drain.count)
        if reg == isa.REG_SNIFF_DATA:
            return self.crc
        if reg == isa.REG_CHECK_COUNT:
            return self.down << 16 | self.up
        if reg == isa.REG_CHECK_FIRST:
            return self.left << 16 | self.byte << 8 | self.dq
        if reg == isa.REG_TRACE:
            return self.trace
        if reg == isa.REG_DP_STATUS:
            return ((isa.DP_SCRIPT if self.running() else 0) | (isa.DP_FEED if self.units["feed"] else 0)
                    | (isa.DP_DRAIN if self.units["drain"] else 0) | (isa.DP_ERRORS if self.dq else 0)
                    | (isa.DP_TIMEOUT if self.timeout else 0) | (isa.DP_BAD if self.bad else 0)
                    | (isa.DP_LOST if self.lost and not by_script else 0))          # S2
        return 0

    def _write(self, reg, value):
        """A register write that reaches the data plane on this edge. It wins over what a unit does on the edge."""
        if reg in (isa.REG_FEED_DATA, isa.REG_FEED_AREA, isa.REG_DRAIN_DATA, isa.REG_DRAIN_AREA):
            name = "feed" if reg < isa.REG_DRAIN_DATA else "drain"
            t = getattr(self, name)
            if reg in (isa.REG_FEED_DATA, isa.REG_DRAIN_DATA):
                t.data = value
            else:
                t.ptr, t.count = value & 0x3FF, value >> 16
            self.stop(name)                                            # F4
        elif reg == isa.REG_FEED_CTRL:
            self.feed.start(value)
            self.start("feed")
        elif reg == isa.REG_DRAIN_CTRL:
            if value >> 13 & 1:
                self._clear_check()
            self.drain.start(value)
            self.start("drain")
        elif reg == isa.REG_SCRIPT_RP:
            self.rp = value & 0x3FF
        elif reg == isa.REG_SNIFF_CTRL:
            self.lsb_first, self.high_first = bool(value & 1), bool(value & 2)
        elif reg == isa.REG_SNIFF_POLY:
            self.poly = value
        elif reg == isa.REG_SNIFF_DATA:
            self.crc = value
        elif reg == isa.REG_CHECK_COUNT:
            self._clear_check()
        elif reg == isa.REG_TRACE:
            self.trace = 1

    # -------------------------------------------------------- one edge
    def step(self, rx, tx_full, irq, pins, bus=None, access=None, stop=False, host_writes=False, host_pops=None):
        """One rising clock edge, from what the chip was just before it: `rx`, the oldest word in each RX FIFO or
        None; `tx_full` for each lane; the IRQ flags; the output pins as TRACE has them (T1); and what reaches
        the chip on this edge: `bus`, a register write (reg, value); `access`, one of the host to BUF, (addr,) or
        (addr, value); `stop`, the host's STOP. `host_writes` and `host_pops` (a lane) are what the host sends
        at this moment, to reach the chip on the next edge.

        Returns the units' register write and pop, or None for each, which reach the chip on the next edge, and
        whether the host's have to be dropped."""
        # every unit sees the chip as it was before the edge
        run, errors, timeout = self.running(), self.dq != 0, self.timeout
        looks = {n: self.read(w.reg, by_script=True) for n, w in self.wants.items() if isinstance(w, Look)}
        go = bus is not None and bus[0] == isa.REG_SCRIPT_CTRL and bus[1] & isa.SCRIPT_GO and not run
        begins = {isa.REG_FEED_CTRL: "feed", isa.REG_DRAIN_CTRL: "drain"}.get(bus[0]) if bus else None
        got = {}

        # BUF. A unit that begins on this edge does not read for its last transfer any more
        dropped = access is not None and len(access) == 2 and run      # H2
        if access is not None and not dropped:
            self.access = access
        asking = [n for n in self.ORDER if isinstance(self.wants[n], (Read, Write, Keep))
                  and not (n == begins and isinstance(self.wants[n], Read))]
        arriving, who, want = self.on_the_way[1], None, None
        if asking:
            who, want = asking[0], self.wants[asking[0]]
            got[who] = True
        elif self.access is not None:
            who, want = "host", Read(*self.access) if len(self.access) == 1 else Write(*self.access)
            self.access = None
        reading = self.port = None
        if want is not None:
            addr = want.addr % self.words
            if isinstance(want, Read):
                reading, self.port = (who, self.mem[addr]), (addr,)
            else:
                self.mem[addr] = want.value if isinstance(want, Write) else rx[want.lane] or 0
                self.port = addr, self.mem[addr]
        self.on_the_way = [reading, self.on_the_way[0]]

        # the bus and the pop: while a script runs the host is locked out, else it goes first
        to_bus = to_pop = None
        for n in self.ORDER:
            w = self.wants[n]
            if to_bus is None and isinstance(w, Bus) and (w.room is None or not tx_full[w.room]):
                to_bus, first = w, n
        host_writes = host_writes and not run
        if to_bus is not None and not host_writes:
            got[first] = True
        else:
            to_bus = None
        pops_from_drain = run or (self.units["drain"] is not None and host_pops == self.drain.lane)
        if isinstance(self.wants["drain"], Pop) and (host_pops is None or pops_from_drain):
            to_pop, got["drain"] = self.wants["drain"].lane, True

        done = self._crc(rx)
        if done:
            got[done] = True

        # TRACE and the sticky bits
        if go or (bus and bus[0] == isa.REG_TRACE):
            self.trace = 1
        elif run:
            self.trace = isa.xorshift32(self.trace) ^ pins
        if go:
            self.timeout = self.bad = False
        if bus and bus[0] == isa.REG_DP_STATUS:                        # an event on the same edge wins
            self.timeout &= not bus[1] & isa.DP_TIMEOUT
            self.bad &= not bus[1] & isa.DP_BAD
            self.lost &= not bus[1] & isa.DP_LOST
        self.lost |= dropped

        for n in self.ORDER:
            if self.units[n] is not None:
                word = arriving[1] if arriving and arriving[0] == n else None
                try:
                    self.wants[n] = self.units[n].send(Edge(n in got, word, looks.get(n), rx, irq, errors, timeout))
                except StopIteration:
                    self.stop(n)
        if arriving and arriving[0] == "host":
            self.host_word = arriving[1]

        if bus:
            self._write(*bus)
        if go:                                                         # S1
            self.stop("feed", "drain")
            self._clear_check()
            self.start("script", bus[1] & 0x3FF)
        if stop:                                                       # S6
            self.stop("feed", "drain", "script")
        return to_bus and (to_bus.reg, to_bus.value), to_pop, run, pops_from_drain


class Chip:
    """The core and the data plane, wired as in src/project.v. Only the SPI pins are missing: what the host port
    does is an argument of step()."""

    def __init__(self, lanes=isa.LANES, words=1024):
        self.core, self.dp = Core(lanes=lanes), DataPlane(words)
        self.bus = self.pop = self.under = self.access = None       # the host port's flip-flops
        self.stop = False

    def pins(self):
        """The output pins, as TRACE takes them (T1)."""
        return self.core.uo_lane << 16 | self.core.uio_oe << 8 | self.core.uio_out

    def step(self, ui_in=0, uio_ext=0, write=None, pop=None, under=None, access=None, stop=False):
        """One rising clock edge. The host sends one register write (reg, value), pops the RX FIFO of the lane
        `pop` or has found that of the lane `under` empty, starts an `access` to BUF, (addr,) or (addr, value),
        or says STOP. That reaches the chip on the next edge."""
        core, status = self.core, self.core.status_byte()
        rx = [l.rxf[0] if l.rxf else None for l in core.lanes] + [None] * (isa.LANES - core.nlanes)
        reads = pop if pop is not None else under
        to_bus, to_pop, locked, pop_locked = self.dp.step(
            rx, [status >> k & 1 for k in range(isa.LANES)], core.irq, self.pins(), self.bus, self.access, self.stop,
            host_writes=write is not None, host_pops=reads)
        if self.bus is not None:
            core.bus_write(*self.bus)
        if self.pop is not None:
            core.rxf_pop(self.pop)
        if self.under is not None:
            core.rxf_under(self.under)
        core.step(ui_in, uio_ext)
        if reads is not None and pop_locked:
            self.dp.lost, pop, under, reads = True, None, None, None
        if write is not None and locked:                               # STOP is a write too, and not lost
            self.dp.lost, write = self.dp.lost or not stop, None
        self.bus = to_bus if write is None else write
        self.pop, self.under, self.access, self.stop = to_pop if reads is None else pop, under, access, stop

    # --------------------------------------------- without a host port
    def load(self, words, addr=0):
        for k, w in enumerate(words):
            self.dp.mem[(addr + k) % self.dp.words] = w

    def run(self, start=0, pins=lambda chip: (0, 0), limit=10_000_000):
        """GO, then one edge after the other until the script ends. `pins` gives ui_in and uio_in for each edge.
        Returns the number of clock cycles on which the script ran, which is what TRACE has counted."""
        self.step(*pins(self), write=(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO | start))
        self.step(*pins(self))
        for cycles in range(limit):
            running = self.dp.running()
            self.step(*pins(self))                                     # one edge more: END's flags are on their way
            if not running:
                return cycles
        raise TimeoutError(f"the script still runs after {limit} cycles")
