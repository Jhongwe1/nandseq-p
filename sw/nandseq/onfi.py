# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""An ONFI NAND flash for tests: the asynchronous (SDR) interface, timing mode 0, with every timing the
host must meet checked on every edge.

Events in, levels out. Whoever drives the NAND reports each change of the host-driven pins with its
time in nanoseconds (`Nand.pins`), and asks what the NAND drives (`Nand.dq_out`, `Nand.rb_out`) and when
that changes next without new inputs (`Nand.next_change`). Nothing here knows about a simulator: the
cocotb tests connect it to the chip (test/nand_model.py), and sw/tests/test_onfi.py drives it directly,
a nanosecond at a time, to show that each violation is caught.

Timing values are ONFI 2.2 Table 22, timing mode 0, with tADL = 400 ns as ONFI 4.0 changed it (the
Linux kernel's drivers/mtd/nand/raw/nand_timings.c uses the same). ONFI 6.0 no longer has the SDR
interface. The busy times (tR, tPROG, tBERS, tRST) are parameters.

Commands: RESET (FFh), READ ID (90h), READ PARAMETER PAGE (ECh), READ STATUS (70h), READ PAGE
(00h-30h), PROGRAM PAGE (80h-10h), ERASE BLOCK (60h-D0h).

Power loss, an assumption until it is measured on a real chip: the power pin cuts the NAND's supply.
A program that loses power part way through leaves a torn page: each bit that should go from 1 to 0
has done so with probability equal to the elapsed fraction of tPROG (a fixed hash, so the result is
repeatable). Cutting the program of an odd page also flips a few bits of the even page it is paired
with (`paired_flips`), as on MLC flash. An erase that loses power has set each 0 bit back to 1 with the
same probability. Every cut is recorded with the time since the confirm command's WE# rising edge.
"""
from dataclasses import dataclass, field
import hashlib

# ONFI 2.2 Table 22, mode 0 (ns); tADL from ONFI 4.0
MODE0 = dict(tADL=400, tALH=20, tALS=50, tAR=25, tCEA=100, tCH=20, tCHZ=100, tCLH=20, tCLR=20, tCLS=50,
             tCOH=0, tCS=70, tDH=20, tDS=40, tIR=10, tRC=100, tREA=40, tREH=30, tRHOH=0, tRHW=200,
             tRHZ=200, tRLOH=0, tRP=50, tRR=40, tWB=200, tWC=100, tWH=30, tWHR=120, tWP=50, tWW=100)

CMD_RESET, CMD_READ_ID, CMD_PARAM, CMD_STATUS = 0xFF, 0x90, 0xEC, 0x70
CMD_READ, CMD_READ2, CMD_PROG, CMD_PROG2, CMD_ERASE, CMD_ERASE2 = 0x00, 0x30, 0x80, 0x10, 0x60, 0xD0

STATUS_FAIL, STATUS_ARDY, STATUS_RDY, STATUS_WP_N = 0x01, 0x20, 0x40, 0x80


def onfi_crc16(data, crc=0x4F4E):
    """The parameter page's Integrity CRC (ONFI 2.2 5.7.1.47 and Appendix A): polynomial 8005h, start
    4F4Eh, bits most significant first, no reflection, no final XOR."""
    for byte in data:
        for k in range(7, -1, -1):
            top = (crc >> 15) & 1
            crc = (crc << 1) & 0xFFFF
            if top ^ ((byte >> k) & 1):
                crc ^= 0x8005
    return crc


class TimingViolation(Exception):
    pass


@dataclass
class Geometry:
    page_size: int = 64            # data bytes per page
    spare_size: int = 8
    pages_per_block: int = 4
    blocks: int = 16


@dataclass
class Busy:
    """Busy times in ns. They go into the parameter page in microseconds."""
    tR: int = 10_000
    tPROG: int = 50_000
    tBERS: int = 100_000
    tRST: int = 5_000
    tPOR: int = 2_000              # power-on until ready
    tWB: int = 110                 # WE# high to busy; ONFI allows up to 200


@dataclass
class Cut:
    t: int                         # when the power went off
    since_confirm: int             # ns after the confirm command's WE# rising edge
    op: str                        # "program", "erase", or "idle"
    block: int = -1
    page: int = -1
    progress: float = 0.0          # elapsed fraction of the busy time


@dataclass
class Violation:
    t: int
    name: str
    detail: str


def _hash_fraction(*key):
    h = hashlib.blake2b(repr(key).encode(), digest_size=4).digest()
    return int.from_bytes(h, "little") / 2**32


class Nand:
    """One LUN, x8, SDR timing mode 0."""

    def __init__(self, timing=None, busy=None, geometry=None, ident=(0xEC, 0xD3, 0x51, 0x95),
                 paired_flips=4, strict=False, seed=0):
        self.tm = dict(MODE0, **(timing or {}))
        self.busy = busy or Busy()
        self.geo = geometry or Geometry()
        self.ident = bytes(ident)
        self.paired_flips = paired_flips
        self.strict = strict
        self.seed = seed
        self.violations = []
        self.cuts = []
        self.log = []                                   # (t, what) for test diagnostics
        self.mem = {}                                   # (block, page) -> bytearray; absent = erased
        self.param = self.parameter_page()
        # pins the host drives, and when each last changed
        self.lv = dict(cle=0, ale=0, we=1, re=1, ce=1, wp=1, dq=None, power=1)
        self.tc = {k: -10**12 for k in ("cle", "ale", "we_fall", "we_rise", "re_fall", "re_rise", "ce_fall",
                                         "ce_rise", "wp", "dq", "dq_off", "rb_rise", "latch", "latch_addr")}
        self.t = 0
        self.conflict = False
        self._power_on(0, first=True)

    # ---------------------------------------------------------------- state
    def _power_on(self, t, first=False):
        self.powered = True
        self.needs_reset = True
        self.phase = "idle"                             # idle, addr, din, dout, status
        self.cmd = None
        self.addr = []
        self.out = b""                                  # bytes for data output
        self.ptr = 0
        self.page_reg = bytearray(b"\xff" * self.geo.page_size)
        self.col = 0
        self.fail = 0
        self.confirm_t = None
        self.busy_op = None
        self.busy_from = self.busy_to = t
        self.target = None
        self.last_latch = None
        self.drive_from = self.drive_until = None       # NAND drives DQ in [from, until]
        self.valid_from = self.valid_until = None       # ...and the byte is valid in [from, until]
        self.byte = 0
        if not first:
            self._set_busy(t, t, t + self.busy.tPOR, "power-on")

    def _set_busy(self, t, start, end, op):
        self.busy_from, self.busy_to, self.busy_op = start, end, op
        self.log.append((t, f"busy {op} {start}..{end}"))

    def is_busy(self, t):
        return self.busy_from <= t < self.busy_to

    # ------------------------------------------------------------ checking
    def _violate(self, t, name, detail=""):
        v = Violation(t, name, detail)
        self.violations.append(v)
        self.log.append((t, f"VIOLATION {name} {detail}"))
        if self.strict:
            raise TimingViolation(f"{name} at {t} ns: {detail}")

    def _min(self, t, since, name, what=""):
        """At least t[name] ns must have passed since `since`."""
        need = self.tm[name]
        if t - since < need:
            self._violate(t, name, f"{t - since} ns < {need} ns {what}".rstrip())

    # ------------------------------------------------------------ inputs
    def pins(self, t, cle, ale, we, re, ce, wp, dq, power=1):
        """The host-driven pins at time t (ns), after a change. `dq` is the byte the host drives, or None
        when it drives nothing. `power` is 0 while the supply is cut."""
        assert t >= self.t, "time goes forward"
        self._settle(t)
        old = self.lv
        new = dict(cle=cle, ale=ale, we=we, re=re, ce=ce, wp=wp, dq=dq, power=power)
        self.lv = new
        self.t = t
        if power != old["power"]:
            if not power:
                self._cut(t)
            else:
                self._power_on(t)
                self.log.append((t, "power on"))
            return
        if not power:
            return
        # chip enable
        if ce != old["ce"]:
            if ce:
                self.tc["ce_rise"] = t
                self._min(t, self.tc["latch"], "tCH", "(CE# high after WE# high)")
            else:
                self.tc["ce_fall"] = t
        # edges of the strobes use the other pins as they were before this instant
        if we != old["we"]:
            if not we:
                self._we_fall(t)
            else:
                self._we_rise(t, old)
        if re != old["re"]:
            if not re:
                self._re_fall(t, old)
            else:
                self._re_rise(t)
        # changes of the latched pins: hold times after the last latch
        if cle != old["cle"]:
            self._min(t, self.tc["latch"], "tCLH", "(CLE changed after WE# high)")
            self.tc["cle"] = t
        if ale != old["ale"]:
            self._min(t, self.tc["latch"], "tALH", "(ALE changed after WE# high)")
            self.tc["ale"] = t
        if dq != old["dq"]:
            if old["dq"] is not None:
                self._min(t, self.tc["latch"], "tDH", "(DQ changed after WE# high)")
            if dq is None:
                self.tc["dq_off"] = t
            self.tc["dq"] = t
        if wp != old["wp"]:
            self.tc["wp"] = t
        self._conflict(t)

    def _settle(self, t):
        """Things that happened by themselves between the last event and t."""
        if self.busy_op and t >= self.busy_to:
            self._finish_busy(self.busy_to)

    def _finish_busy(self, t):
        op = self.busy_op
        self.busy_op = None
        self.tc["rb_rise"] = self.busy_to
        if op == "program":
            blk, pg = self.target
            cur = self.mem.get((blk, pg), bytearray(b"\xff" * self.geo.page_size))
            self.mem[(blk, pg)] = bytearray(a & b for a, b in zip(cur, self.page_reg))
        elif op == "erase":
            blk = self.target[0]
            for pg in range(self.geo.pages_per_block):
                self.mem.pop((blk, pg), None)
        elif op == "read":
            blk, pg = self.target
            self.out = bytes(self.mem.get((blk, pg), b"\xff" * self.geo.page_size))
            self.ptr = self.col
        elif op == "param":
            self.out = self.param
            self.ptr = 0
        self.log.append((t, f"ready after {op}"))

    def _we_fall(self, t):
        if self.lv["ce"]:
            self.tc["we_fall"] = t
            return
        self._min(t, self.tc["we_rise"], "tWH", "(WE# high)")
        self._min(t, self.tc["we_fall"], "tWC", "(WE# cycle)")
        self._min(t, self.tc["re_rise"], "tRHW", "(RE# high to WE# low)")
        self._min(t, self.tc["wp"], "tWW", "(WP# to WE# low)")
        self.tc["we_fall"] = t

    def _we_rise(self, t, old):
        if old["ce"]:
            self.tc["we_rise"] = t
            return
        cle, ale, dq = old["cle"], old["ale"], old["dq"]
        self._min(t, self.tc["we_fall"], "tWP", "(WE# low)")
        self._min(t, self.tc["ce_fall"], "tCS", "(CE# low to WE# high)")
        self._min(t, self.tc["cle"], "tCLS", "(CLE before WE# high)")
        self._min(t, self.tc["ale"], "tALS", "(ALE before WE# high)")
        self._min(t, self.tc["dq"], "tDS", "(DQ before WE# high)")
        if not old["re"]:
            self._violate(t, "protocol", "WE# rose while RE# was low")
        self.tc["we_rise"] = self.tc["latch"] = t
        if dq is None:
            self._violate(t, "protocol", "latch with DQ not driven")
            dq = 0
        if cle and ale:
            self._violate(t, "protocol", "CLE and ALE both high")
        elif cle:
            self._command(t, dq)
            self.last_latch = "cmd"
        elif ale:
            self._address(t, dq)
            self.last_latch = "addr"
            self.tc["latch_addr"] = t
        else:
            if self.last_latch == "addr":
                self._min(t, self.tc["latch_addr"], "tADL", "(last address to first data)")
            self._data_in(t, dq)
            self.last_latch = "data"

    def _re_fall(self, t, old):
        if old["ce"]:
            self.tc["re_fall"] = t
            return
        self._min(t, self.tc["re_rise"], "tREH", "(RE# high)")
        self._min(t, self.tc["re_fall"], "tRC", "(RE# cycle)")
        self._min(t, self.tc["we_rise"], "tWHR", "(WE# high to RE# low)")
        self._min(t, self.tc["cle"], "tCLR", "(CLE low to RE# low)")
        self._min(t, self.tc["ale"], "tAR", "(ALE low to RE# low)")
        self._min(t, self.tc["rb_rise"], "tRR", "(ready to RE# low)")
        if old["cle"] or old["ale"]:
            self._violate(t, "protocol", "RE# fell with CLE or ALE high")
        if old["dq"] is not None:
            self._violate(t, "protocol", "RE# fell while the host drives DQ")
        else:
            self._min(t, self.tc["dq_off"], "tIR", "(host stops driving DQ to RE# low)")
        self.tc["re_fall"] = t
        # what the NAND puts out for this cycle
        busy = self.is_busy(t)
        if self.phase == "status":
            self.byte = self.status(t)
        elif self.phase == "dout" and not busy:
            self.byte = self.out[self.ptr] if self.ptr < len(self.out) else 0xFF
        else:
            self._violate(t, "protocol", f"RE# with no data to give (phase {self.phase}, busy {busy})")
            self.byte = 0x00
        self.drive_from, self.drive_until = t, None
        self.valid_from = max(t + self.tm["tREA"], self.tc["ce_fall"] + self.tm["tCEA"])
        self.valid_until = None

    def _re_rise(self, t):
        if self.lv["ce"]:
            self.tc["re_rise"] = t
            return
        self._min(t, self.tc["re_fall"], "tRP", "(RE# low)")
        self.tc["re_rise"] = t
        if self.drive_from is not None:
            self.valid_until = t + self.tm["tRHOH"]
            self.drive_until = t + self.tm["tRHZ"]
            if self.phase == "dout":
                self.ptr += 1

    def _conflict(self, t):
        """Reported once, when the host and the NAND start to drive DQ at the same time."""
        both = self.lv["dq"] is not None and self.dq_out(t) is not None
        if both and not self.conflict:
            self._violate(t, "bus conflict", "the host and the NAND both drive DQ")
        self.conflict = both

    # ----------------------------------------------------------- commands
    def _command(self, t, c):
        self.log.append((t, f"command {c:02x}"))
        busy = self.is_busy(t)
        if c == CMD_RESET:
            if self.busy_op in ("program", "erase"):
                self._interrupt(t, "reset")
            self.needs_reset = False
            self.phase, self.cmd, self.addr = "idle", None, []
            self._set_busy(t, t + self.busy.tWB, t + self.busy.tWB + self.busy.tRST, "reset")
            return
        if self.needs_reset:
            self._violate(t, "protocol", f"command {c:02x} before RESET after power-on")
            return
        if c == CMD_STATUS:
            self.phase = "status"
            return
        if busy:
            self._violate(t, "protocol", f"command {c:02x} while busy")
            return
        if c in (CMD_READ, CMD_PROG, CMD_ERASE, CMD_READ_ID, CMD_PARAM):
            self.phase, self.cmd, self.addr = "addr", c, []
            if c == CMD_PROG:
                self.page_reg = bytearray(b"\xff" * self.geo.page_size)
            return
        need = {CMD_READ2: CMD_READ, CMD_PROG2: CMD_PROG, CMD_ERASE2: CMD_ERASE}.get(c)
        if need is None:
            self._violate(t, "protocol", f"unsupported command {c:02x}")
            return
        n_addr = 3 if need == CMD_ERASE else 5
        if self.cmd != need or len(self.addr) != n_addr:
            self._violate(t, "protocol", f"command {c:02x} without {need:02x} and {n_addr} address cycles")
            return
        if need != CMD_READ and not self.lv["wp"]:
            self.fail = 1                               # write protected: the operation fails at once
            self.phase = "idle"
            return
        row = self.addr[-3] | (self.addr[-2] << 8) | (self.addr[-1] << 16)
        blk, pg = row // self.geo.pages_per_block, row % self.geo.pages_per_block
        if blk >= self.geo.blocks:
            self._violate(t, "protocol", f"block {blk} does not exist")
            return
        self.target = (blk, pg)
        self.confirm_t = t
        start = t + self.busy.tWB
        if need == CMD_READ:
            self.col = self.addr[0] | (self.addr[1] << 8)
            self.phase = "dout"
            self._set_busy(t, start, start + self.busy.tR, "read")
        elif need == CMD_PROG:
            self.fail = 0
            self.phase = "idle"
            self._set_busy(t, start, start + self.busy.tPROG, "program")
        else:
            self.fail = 0
            self.phase = "idle"
            self._set_busy(t, start, start + self.busy.tBERS, "erase")

    def _address(self, t, a):
        if self.phase not in ("addr", "din") or self.cmd is None:
            self._violate(t, "protocol", f"address {a:02x} with no command")
            return
        self.addr.append(a)
        n = len(self.addr)
        if self.cmd == CMD_READ_ID and n == 1:
            if a == 0x20:
                self.out = b"ONFI"
            elif a == 0x00:
                self.out = self.ident
            else:
                self._violate(t, "protocol", f"READ ID address {a:02x} (00h or 20h)")
                self.out = b""
            self.phase, self.ptr = "dout", 0
        elif self.cmd == CMD_PARAM and n == 1:
            self.confirm_t = t
            self.phase = "dout"
            start = t + self.busy.tWB
            self._set_busy(t, start, start + self.busy.tR, "param")
        elif self.cmd == CMD_PROG and n == 5:
            self.col = self.addr[0] | (self.addr[1] << 8)
            self.phase = "din"
        elif n > 5:
            self._violate(t, "protocol", "more than 5 address cycles")

    def _data_in(self, t, d):
        if self.phase != "din":
            self._violate(t, "protocol", f"data {d:02x} outside a program's data phase")
            return
        if self.col < self.geo.page_size:
            self.page_reg[self.col] = d
        self.col += 1

    def status(self, t):
        busy = self.is_busy(t)
        return ((STATUS_WP_N if self.lv["wp"] else 0) | (0 if busy else STATUS_RDY | STATUS_ARDY)
                | (self.fail if not busy else 0))

    # -------------------------------------------------------------- power
    def _cut(self, t):
        op = self.busy_op if self.is_busy(t) else None
        since = t - self.confirm_t if self.confirm_t is not None else -1
        if op in ("program", "erase"):
            progress = (t - self.busy_from) / (self.busy_to - self.busy_from)
            self._interrupt(t, "power")
            blk, pg = self.target
            self.cuts.append(Cut(t, since, op, blk, pg, progress))
        else:
            self.cuts.append(Cut(t, since, op or "idle"))
            self.busy_op = None
        self.powered = False
        self.busy_from = self.busy_to = t
        self.phase = "off"
        self.drive_from = None
        self.log.append((t, f"power off ({op or 'idle'})"))

    def _interrupt(self, t, why):
        """A program or erase stopped part way: the torn result (see the module's docstring)."""
        op = self.busy_op
        blk, pg = self.target
        p = min(max((t - self.busy_from) / (self.busy_to - self.busy_from), 0.0), 1.0)
        if op == "program":
            cur = self.mem.get((blk, pg), bytearray(b"\xff" * self.geo.page_size))
            torn = bytearray(cur)
            for i, (a, b) in enumerate(zip(cur, self.page_reg)):
                for k in range(8):
                    if (a >> k) & 1 and not (b >> k) & 1 and _hash_fraction(self.seed, blk, pg, i, k) < p:
                        torn[i] &= ~(1 << k)
            self.mem[(blk, pg)] = torn
            if pg % 2 and 0 < p < 1 and self.paired_flips:
                low = self.mem.get((blk, pg - 1), bytearray(b"\xff" * self.geo.page_size))
                for n in range(self.paired_flips):
                    i = int(_hash_fraction(self.seed, "pair", blk, pg, n) * self.geo.page_size)
                    k = int(_hash_fraction(self.seed, "bit", blk, pg, n) * 8)
                    low[i] ^= 1 << k
                self.mem[(blk, pg - 1)] = low
        elif op == "erase":
            for page in range(self.geo.pages_per_block):
                cur = self.mem.get((blk, page))
                if cur is None:
                    continue
                for i in range(len(cur)):
                    for k in range(8):
                        if not (cur[i] >> k) & 1 and _hash_fraction(self.seed, "erase", blk, page, i, k) < p:
                            cur[i] |= 1 << k
        self.busy_op = None
        self.fail = 1
        self.log.append((t, f"{op} interrupted by {why} at {p:.3f}"))

    # ------------------------------------------------------------ outputs
    def rb_out(self, t):
        """R/B#: 0 while busy. An unpowered NAND lets the pull-up win."""
        if not self.powered:
            return 1
        return 0 if self.busy_from <= t < self.busy_to else 1

    def dq_out(self, t):
        """The byte the NAND drives at time t, or None when its outputs are off. Outside the valid window
        it drives a wrong byte, so a host that samples too early or too late reads garbage."""
        if not self.powered or self.drive_from is None or t < self.drive_from:
            return None
        if self.drive_until is not None and t > self.drive_until:
            return None
        if t >= self.valid_from and (self.valid_until is None or t <= self.valid_until):
            return self.byte
        return self.byte ^ 0xA5

    def next_change(self, t):
        """The next time after t at which an output changes by itself, or None."""
        cands = [self.busy_from, self.busy_to]
        if self.drive_from is not None:
            cands += [self.valid_from]
            if self.valid_until is not None:
                cands += [self.valid_until + 1, self.drive_until + 1]
        later = [c for c in cands if c is not None and c > t]
        return min(later) if later else None

    # -------------------------------------------------------- parameter page
    def parameter_page(self):
        g, b = self.geo, self.busy
        p = bytearray(256)
        p[0:4] = b"ONFI"
        p[4:6] = (0x1E).to_bytes(2, "little")            # supports ONFI 1.0, 2.0, 2.1, 2.2
        p[32:44] = b"NANDSEQ".ljust(12)
        p[44:64] = b"NANDSEQ-P TEST MODEL".ljust(20)
        p[64] = self.ident[0]
        p[80:84] = g.page_size.to_bytes(4, "little")
        p[84:86] = g.spare_size.to_bytes(2, "little")
        p[92:96] = g.pages_per_block.to_bytes(4, "little")
        p[96:100] = g.blocks.to_bytes(4, "little")
        p[100] = 1                                        # LUNs
        p[101] = 0x23                                     # 2 column and 3 row address cycles
        p[102] = 1                                        # bits per cell
        p[129:131] = (1).to_bytes(2, "little")            # timing mode 0
        p[133:135] = (b.tPROG // 1000).to_bytes(2, "little")
        p[135:137] = (b.tBERS // 1000).to_bytes(2, "little")
        p[137:139] = (b.tR // 1000).to_bytes(2, "little")
        p[139:141] = (500).to_bytes(2, "little")          # tCCS
        p[254:256] = onfi_crc16(p[:254]).to_bytes(2, "little")
        return bytes(p) * 3


class ProgramWords:
    """TX words for programs/onfi.pio, from the assembled program's public labels."""

    def __init__(self, program, offset=0):
        self.at = {n: (offset + program.symbol(n)) & 31 for n in ("cmd", "cmdb", "din", "dout", "busy")}

    def _cycle(self, step, byte, cle, ale):
        return self.at[step] | (((byte & 0xFF) | (cle << 8) | (ale << 9)) << 5)

    def cmd(self, c, busy=False):
        return self._cycle("cmdb" if busy else "cmd", c, 1, 0)

    def addr(self, a, busy=False):
        return self._cycle("cmdb" if busy else "cmd", a, 0, 1)

    def din(self, data):
        words = [self.at["din"] | ((len(data) - 1) << 5)]
        for i in range(0, len(data), 4):
            words.append(int.from_bytes(bytes(data[i:i + 4]).ljust(4, b"\0"), "little"))
        return words

    def dout(self, n):
        assert n % 4 == 0, "whole RX words"
        return self.at["dout"] | ((n - 1) << 5)

    def busy(self):
        return self.at["busy"]

    @staticmethod
    def row(geo, block, page):
        r = block * geo.pages_per_block + page
        return [r & 0xFF, (r >> 8) & 0xFF, (r >> 16) & 0xFF]
