# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The NAND model (sw/nandseq/onfi.py): every command works when the host meets ONFI timing mode 0, and
every timing the host must meet is caught when it is missed by a few nanoseconds, alone."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import onfi  # noqa: E402
from nandseq.onfi import Nand  # noqa: E402

# The waveform NANDseq-P's ONFI program makes at 40 MHz (programs/onfi.pio): WE# low 75 ns with CLE,
# ALE and DQ set as it falls; RE# low 125 ns, high 50 ns; long gaps elsewhere. Each test changes one
# number to miss one timing by a little.
OK = dict(pre=0, we_low=75, we_high=75, re_low=125, re_high=50, re_sample=50, gap=300)


class Host:
    """Drives a Nand pin by pin with explicit times (ns)."""

    def __init__(self, nand, **tw):
        self.n = nand
        self.tw = dict(OK, **tw)
        self.t = 1000
        self.s = dict(cle=0, ale=0, we=1, re=1, ce=1, wp=1, dq=None)
        self.set(ce=0)
        self.wait(self.tw["gap"])

    def set(self, **pins):
        self.s.update(pins)
        self.n.pins(self.t, **self.s)

    def wait(self, dt):
        self.t += dt

    def write(self, byte, cle=0, ale=0, low=None, high=None, pre=None):
        """One WE# cycle. pre > 0: CLE, ALE and DQ are set that long before WE# falls; pre < 0: after."""
        tw = self.tw
        low = tw["we_low"] if low is None else low
        high = tw["we_high"] if high is None else high
        pre = tw["pre"] if pre is None else pre
        if pre >= 0:
            self.set(cle=cle, ale=ale, dq=byte)
            self.wait(pre)
            self.set(we=0)
            self.wait(low)
        else:
            self.set(we=0)
            self.wait(-pre)
            self.set(cle=cle, ale=ale, dq=byte)
            self.wait(low + pre)
        self.set(we=1)
        self.wait(high)

    def cmd(self, c, **kw):
        self.write(c, cle=1, **kw)

    def addr(self, *bytes_, **kw):
        for a in bytes_:
            self.write(a, ale=1, **kw)

    def data(self, data, **kw):
        for d in data:
            self.write(d, **kw)

    def release(self, gap=None):
        """Stop driving DQ, CLE and ALE (as the program does before reading), then wait."""
        self.set(cle=0, ale=0, dq=None)
        self.wait(self.tw["gap"] if gap is None else gap)

    def read(self, n, low=None, high=None, sample=None):
        """n RE# cycles; each byte is sampled `sample` ns after RE# falls."""
        tw = self.tw
        low = tw["re_low"] if low is None else low
        high = tw["re_high"] if high is None else high
        sample = tw["re_sample"] if sample is None else sample
        out = bytearray()
        for _ in range(n):
            self.set(re=0)
            v = self.n.dq_out(self.t + sample)
            out.append(-1 & 0xFF if v is None else v)
            self.wait(low)
            self.set(re=1)
            self.wait(high)
        self.wait(self.tw["gap"])
        return bytes(out)

    def until_ready(self, limit=10**7):
        while not self.n.rb_out(self.t):
            self.wait(25)
            limit -= 25
            assert limit > 0, "the NAND stays busy"
        self.wait(100)

    def reset(self):
        self.cmd(onfi.CMD_RESET)
        self.wait(300)
        self.until_ready()

    def status(self):
        self.cmd(onfi.CMD_STATUS)
        self.release(150)
        return self.read(1)[0]

    def program(self, block, page, data, col=0):
        row = block * self.n.geo.pages_per_block + page
        self.cmd(onfi.CMD_PROG)
        self.addr(col & 0xFF, col >> 8, row & 0xFF, (row >> 8) & 0xFF, row >> 16)
        self.wait(400)                                   # tADL
        self.data(data)
        self.cmd(onfi.CMD_PROG2)
        self.set(dq=None)

    def read_page(self, block, page, n=None, col=0):
        row = block * self.n.geo.pages_per_block + page
        self.cmd(onfi.CMD_READ)
        self.addr(col & 0xFF, col >> 8, row & 0xFF, (row >> 8) & 0xFF, row >> 16)
        self.cmd(onfi.CMD_READ2)
        self.release(300)
        self.until_ready()
        return self.read(n or self.n.geo.page_size)

    def erase(self, block):
        row = block * self.n.geo.pages_per_block
        self.cmd(onfi.CMD_ERASE)
        self.addr(row & 0xFF, (row >> 8) & 0xFF, row >> 16)
        self.cmd(onfi.CMD_ERASE2)
        self.set(dq=None)


def ready_host(**kw):
    h = Host(Nand(), **kw)
    h.reset()
    return h


def names(nand):
    return [v.name for v in nand.violations]


# ----------------------------------------------------------- the commands
def test_reset_then_read_id_onfi_signature_and_ids():
    h = ready_host()
    h.cmd(onfi.CMD_READ_ID)
    h.addr(0x20)
    h.release(150)
    assert h.read(4) == b"ONFI"
    h.cmd(onfi.CMD_READ_ID)
    h.addr(0x00)
    h.release(150)
    assert h.read(4) == h.n.ident
    assert h.n.violations == []


def test_parameter_page_signature_crc_and_three_copies():
    h = ready_host()
    h.cmd(onfi.CMD_PARAM)
    h.addr(0x00)
    h.release(300)
    h.until_ready()
    page = h.read(768)
    assert page[:4] == b"ONFI"
    assert int.from_bytes(page[254:256], "little") == onfi.onfi_crc16(page[:254])
    assert page[:256] == page[256:512] == page[512:768]
    assert int.from_bytes(page[80:84], "little") == h.n.geo.page_size
    assert int.from_bytes(page[133:135], "little") * 1000 == h.n.busy.tPROG
    assert h.n.violations == []


def test_crc16_matches_onfi_sample_code_on_a_known_page():
    # the ONFI Appendix A algorithm, written out independently, bit by bit
    def appendix_a(data):
        crc = 0x4F4E
        for c in data:
            j = 0x80
            while j:
                bit = crc & 0x8000
                crc = (crc << 1) & 0xFFFF
                if c & j:
                    bit ^= 0x8000
                if bit:
                    crc ^= 0x8005
                j >>= 1
        return crc
    page = Nand().param[:254]
    assert onfi.onfi_crc16(page) == appendix_a(page)
    assert onfi.onfi_crc16(b"") == 0x4F4E


def test_program_then_read_back_and_erase():
    h = ready_host()
    data = bytes(range(64))
    h.program(3, 1, data)
    h.wait(300)
    h.until_ready()
    assert h.status() == onfi.STATUS_WP_N | onfi.STATUS_RDY | onfi.STATUS_ARDY
    assert h.read_page(3, 1) == data
    h.erase(3)
    h.wait(300)
    h.until_ready()
    assert h.read_page(3, 1) == b"\xff" * 64
    assert h.n.violations == []


def test_program_only_clears_bits():
    h = ready_host()
    h.program(0, 0, b"\x0f" * 64)
    h.wait(300)
    h.until_ready()
    h.program(0, 0, b"\xf3" * 64)
    h.wait(300)
    h.until_ready()
    assert h.read_page(0, 0) == b"\x03" * 64


def test_status_while_busy_and_write_protect():
    h = ready_host()
    h.program(1, 0, b"\x00" * 64)
    h.wait(300)
    assert h.status() & onfi.STATUS_RDY == 0
    h.until_ready()
    h.set(wp=0)
    h.wait(200)
    h.program(1, 1, b"\x00" * 64)
    h.wait(300)
    st = h.status()
    assert st & onfi.STATUS_FAIL and not st & onfi.STATUS_WP_N
    assert h.read_page(1, 1) == b"\xff" * 64


def test_busy_times_are_the_parameters():
    h = ready_host()
    h.program(2, 0, b"\x55" * 64)
    t0 = h.t
    h.wait(10)
    falls = rises = None
    while rises is None:
        h.wait(5)
        rb = h.n.rb_out(h.t)
        if falls is None and rb == 0:
            falls = h.t
        if falls is not None and rb == 1:
            rises = h.t
    assert falls - t0 <= onfi.MODE0["tWB"]
    assert abs((rises - falls) - h.n.busy.tPROG) <= 5


# ------------------------------------------------------------ power loss
def cut_program_at(fraction, page=1, seed=0):
    n = Nand(seed=seed)
    h = Host(n)
    h.reset()
    h.program(4, page, b"\x00" * 64)
    confirm = h.t - OK["we_high"]
    h.wait(n.busy.tWB + int(fraction * n.busy.tPROG))
    h.set(we=1)
    n.pins(h.t, **dict(h.s, power=0))                    # cut
    cut_at = h.t
    h.wait(5000)
    n.pins(h.t, **dict(h.s, power=1))                    # back
    h.wait(n.busy.tPOR + 100)
    h.reset()
    return n, h, h.read_page(4, page), h.read_page(4, page - 1), cut_at - confirm


def test_power_cut_tears_the_page_in_proportion_and_records_the_time():
    torn = {}
    for f in (0.1, 0.5, 0.9):
        n, h, data, _, since = cut_program_at(f)
        zeros = sum(8 - bin(b).count("1") for b in data)
        torn[f] = zeros
        cut = n.cuts[-1]
        assert cut.op == "program" and (cut.block, cut.page) == (4, 1)
        assert cut.since_confirm == since
        assert abs(cut.progress - f) < 0.01
        assert n.violations == []
    assert 0 < torn[0.1] < torn[0.5] < torn[0.9] < 512
    assert abs(torn[0.5] - 256) < 64


def test_power_cut_is_repeatable_and_damages_the_paired_page():
    a = cut_program_at(0.5)
    b = cut_program_at(0.5)
    assert a[2] == b[2]                                  # the same torn data every time
    assert a[3] != b"\xff" * 64                          # page 0, paired with page 1, lost bits
    c = cut_program_at(0.5, page=2)
    assert c[3] == b"\xff" * 64                          # an even page's program leaves page 1 alone


def test_power_cut_while_idle_loses_nothing_and_reset_is_needed_after():
    n = Nand()
    h = Host(n)
    h.reset()
    h.program(5, 0, b"\xaa" * 64)
    h.wait(300)
    h.until_ready()
    n.pins(h.t, **dict(h.s, power=0))
    h.wait(1000)
    n.pins(h.t, **dict(h.s, power=1))
    h.wait(n.busy.tPOR + 100)
    h.cmd(onfi.CMD_READ_ID)
    assert names(n) == ["protocol"]                      # no RESET after power-on
    h.reset()
    assert h.read_page(5, 0) == b"\xaa" * 64
    assert n.cuts[-1].op == "idle"


# ------------------------------------------- every host timing, missed alone
def run_write_cycle(**kw):
    n = Nand()
    h = Host(n)
    h.reset()
    n.violations.clear()
    h.cmd(onfi.CMD_READ_ID, **kw)
    return n


def test_tWP():
    n = run_write_cycle(pre=25, low=49)                  # WE# low 49 ns; CLE and DQ set 74 ns before
    assert names(n) == ["tWP"]


@pytest.mark.parametrize("pin, name, setup", [("cle", "tCLS", 49), ("ale", "tALS", 49), ("dq", "tDS", 39)])
def test_setup_times_alone(pin, name, setup):
    """Every pin set long before, except one, which arrives `setup` ns before WE# rises."""
    n = Nand()
    h = Host(n)
    h.reset()
    if pin == "ale":
        h.cmd(onfi.CMD_READ_ID)
        final = dict(cle=0, ale=1, dq=0x20)
    else:
        final = dict(cle=1, ale=0, dq=onfi.CMD_STATUS)
    early = dict(final, **{pin: 0})
    h.set(**early)
    h.wait(200)
    n.violations.clear()
    h.set(we=0)
    h.wait(76 - setup)
    h.set(**{pin: final[pin]})
    h.wait(setup)
    h.set(we=1)
    assert names(n) == [name]


def test_hold_times():
    for pin, name in (("cle", "tCLH"), ("ale", "tALH"), ("dq", "tDH")):
        n = Nand()
        h = Host(n)
        h.reset()
        if pin == "ale":
            h.cmd(onfi.CMD_READ_ID)
            h.write(0x20, ale=1, high=0)                 # address cycle; then change ALE at once...
        else:
            h.write(onfi.CMD_STATUS, cle=1, high=0)
        n.violations.clear()
        h.wait(19)                                       # ...19 ns after WE# rose
        h.set(**{pin: (0 if pin != "dq" else 0x55)})
        assert names(n) == [name], (pin, names(n))


def test_tWH_tWC():
    n = Nand()
    h = Host(n)
    h.reset()
    h.cmd(onfi.CMD_READ_ID, high=29)                     # WE# high 29 ns before the next fall
    n.violations.clear()
    h.addr(0x20)
    assert names(n) == ["tWH"]
    n = Nand()
    h = Host(n)
    h.reset()
    h.cmd(onfi.CMD_READ_ID, low=55, high=40)             # cycle 95 ns
    n.violations.clear()
    h.addr(0x20, low=55)
    assert names(n) == ["tWC"]


def test_tCS_and_tCH():
    n = Nand()
    h = Host(n)
    h.set(ce=1)
    h.wait(500)
    h.set(ce=0)
    h.wait(0)
    h.cmd(onfi.CMD_RESET, low=69)                        # CE# low 69 ns before WE# rises
    assert "tCS" in names(n)
    n = Nand()
    h = Host(n)
    h.cmd(onfi.CMD_RESET, high=0)
    h.wait(19)
    n.violations.clear()
    h.set(ce=1)
    assert names(n) == ["tCH"]


def test_tADL():
    n = Nand()
    h = Host(n)
    h.reset()
    h.cmd(onfi.CMD_PROG)
    h.addr(0, 0, 0, 0, 0)
    h.wait(399 - OK["we_low"] - OK["we_high"])           # first data latch 399 ns after the last address
    n.violations.clear()
    h.data(b"\x00")
    assert names(n) == ["tADL"]


def read_setup(**kw):
    n = Nand()
    h = Host(n)
    h.reset()
    h.cmd(onfi.CMD_READ_ID)
    h.addr(0x20)
    return n, h


def test_tWHR_tCLR_tAR_tIR():
    n, h = read_setup()
    h.release(119 - OK["we_high"])                       # RE# falls 119 ns after WE# rose
    n.violations.clear()
    h.read(1)
    assert names(n) == ["tWHR"]
    n, h = read_setup()
    h.set(dq=None)
    h.wait(150)
    h.set(ale=0)                                         # ALE low only 24 ns before RE# falls
    h.wait(24)
    n.violations.clear()
    h.read(1)
    assert names(n) == ["tAR"]
    n = Nand()
    h = Host(n)
    h.reset()
    h.cmd(onfi.CMD_STATUS)
    h.set(dq=None)
    h.wait(150)
    h.set(cle=0)
    h.wait(19)
    n.violations.clear()
    h.read(1)
    assert names(n) == ["tCLR"]
    n, h = read_setup()
    h.set(cle=0, ale=0)
    h.wait(150)
    h.set(dq=None)
    h.wait(9)
    n.violations.clear()
    h.read(1)
    assert names(n) == ["tIR"]


def test_read_cycle_timings():
    for kw, name in ((dict(low=49, high=60), "tRP"), (dict(high=29), "tREH"), (dict(low=55, high=44), "tRC")):
        n, h = read_setup()
        h.release(150)
        n.violations.clear()
        h.read(3, **kw)
        assert set(names(n)) == {name}, (name, names(n))


def test_tRHW_and_tRR():
    n, h = read_setup()
    h.release(150)
    h.read(1)
    h.t -= OK["gap"] - 199 + OK["re_high"]              # WE# falls 199 ns after RE# rose
    n.violations.clear()
    h.cmd(onfi.CMD_STATUS)
    # the NAND may drive DQ for tRHZ = 200 ns after RE# rose, so driving at 199 ns also collides
    assert sorted(names(n)) == ["bus conflict", "tRHW"]
    n = Nand()
    h = Host(n)
    h.reset()
    h.cmd(onfi.CMD_PARAM)
    h.addr(0)
    h.release(300)
    while not n.rb_out(h.t):
        h.wait(1)
    h.wait(39)
    n.violations.clear()
    h.read(1)
    assert names(n) == ["tRR"]


def test_tWW():
    n = Nand()
    h = Host(n)
    h.reset()
    h.set(wp=0)
    h.wait(99 - 0)
    n.violations.clear()
    h.cmd(onfi.CMD_STATUS)
    assert names(n) == ["tWW"]


# -------------------------------------------- what the NAND drives, and when
def test_tREA_sampling_early_reads_garbage():
    n, h = read_setup()
    h.release(150)
    assert h.read(4, sample=39) != b"ONFI"
    n, h = read_setup()
    h.release(150)
    assert h.read(4, sample=40) == b"ONFI"


def test_tWB_busy_starts_within_tWB():
    h = ready_host()
    h.program(0, 2, b"\x00" * 64)
    confirm = h.t - OK["we_high"]
    assert h.n.rb_out(confirm + 1) == 1                  # not busy yet: a host must wait tWB
    assert h.n.rb_out(confirm + onfi.MODE0["tWB"]) == 0


# ----------------------------------------------------------- protocol errors
@pytest.mark.parametrize("script, why", [
    ("cmd_while_busy", "while busy"),
    ("re_while_busy", "no data"),
    ("data_outside", "outside"),
    ("cle_and_ale", "both high"),
    ("we_while_re_low", "RE# was low"),
    ("bus_conflict", "both drive"),
    ("unsupported", "unsupported"),
])
def test_protocol_errors(script, why):
    n = Nand()
    h = Host(n)
    h.reset()
    n.violations.clear()
    if script == "cmd_while_busy":
        h.program(0, 0, b"\x00" * 4)
        h.wait(300)
        h.cmd(onfi.CMD_READ_ID)
    elif script == "re_while_busy":
        h.cmd(onfi.CMD_PARAM)
        h.addr(0)
        h.release(300)
        h.read(1)
    elif script == "data_outside":
        h.data(b"\x12")
    elif script == "cle_and_ale":
        h.write(0x00, cle=1, ale=1)
    elif script == "we_while_re_low":
        h.cmd(onfi.CMD_STATUS)
        h.release(150)
        h.set(re=0)
        h.wait(100)
        h.set(dq=0x70, cle=1)
        h.wait(300)
        h.set(we=0)
        h.wait(100)
        h.set(we=1)
    elif script == "bus_conflict":
        h.cmd(onfi.CMD_STATUS)
        h.release(150)
        h.set(re=0)
        h.wait(60)
        h.set(dq=0x00)
    elif script == "unsupported":
        h.cmd(0x42)
    assert any(why in v.detail for v in n.violations), [(v.name, v.detail) for v in n.violations]


def test_strict_mode_raises():
    n = Nand(strict=True)
    h = Host(n)
    h.reset()
    with pytest.raises(onfi.TimingViolation, match="tWP"):
        h.cmd(onfi.CMD_STATUS, pre=25, low=40)
