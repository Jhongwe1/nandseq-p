# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The model of the data plane (nandseq/dataplane.py) keeps the rules of docs/isa.md 14.4 to 14.9; the name of
each test begins with its rule. test/dp shows that the RTL is this model on every clock cycle, and test/test_dp.py
tests the rules once more through the chip's pins."""
import itertools
import os
import random
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, host, isa, onfi, powercut, randimage, script  # noqa: E402
from nandseq.dataplane import Chip, Read  # noqa: E402
from nandseq.script import Image  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
ONFI = next(p for p in asm.assemble_file(os.path.join(ROOT, "programs", "onfi.pio")) if p.name == "onfi")
ECHO = asm.assemble_one(".program echo\n.wrap_target\n pull block\n mov isr, osr\n push block\n.wrap\n")
CLK_NS = 25


def echo(img):
    """Lane 0 sends every word back."""
    img.frames(host.load_frames(ECHO))
    img.write(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))


def run(build, chip=None, words=1024, end=True, **kw):
    """The chip after a run of the image that `build` makes, and the image."""
    chip, img = chip or Chip(words=words), Image(words)
    build(img)
    if end:
        img.end()
    img.data("zero", 1)
    chip.load(img.build())
    chip.cycles = chip.run(**kw)
    return chip, img


def at(chip, img, name, count=1):
    a = img.address(name)
    return chip.dp.mem[a:a + count]


def generated(seed, count):
    out = [seed]
    while len(out) < count:
        out.append(isa.xorshift32(out[-1]))
    return out


# ------------------------------------------------------------------ SCRIPT
def test_s1_go_starts_clean():
    def messy(img):
        echo(img)
        img.wait(3, limit=5)                                           # TIMEOUT
        img.drain(0, 1, seed=1, check=1, flag=0)                       # ERRORS: 0 is not 1
        img.write(isa.reg_txf(0), 0)
        img.wait(0, limit=100)
        img.drain(1, 9)                                                # both wait for ever
        img.feed(1, 0, 9)
        img.code.append(0x80000000)                                    # BAD

    chip, _ = run(messy)
    left = isa.DP_TIMEOUT | isa.DP_BAD | isa.DP_ERRORS | isa.DP_FEED | isa.DP_DRAIN
    assert chip.dp.read(isa.REG_DP_STATUS) == left
    before = chip.dp.trace
    chip, img = run(lambda img: img.pause(1), chip=chip)
    assert chip.dp.read(isa.REG_DP_STATUS) == 0 and chip.dp.read(isa.REG_CHECK_FIRST) == 0
    assert chip.dp.trace != before
    chip.load([0x80000000], addr=77)                                   # ADDR: this run finds only a bad word
    chip.run(start=77)
    assert chip.dp.read(isa.REG_DP_STATUS) == isa.DP_BAD


def test_s2_every_command_does_what_the_table_says():
    def build(img):
        img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
        img.write(isa.REG_TRIG_DELAY, 0x11, 0x22)
        img.write_packed(isa.REG_TRIG_CTRL + 3, [0x5550, 3])           # MATCH_CTRL, CRC_CTRL
        img.write_same(isa.reg_txf(1), [7, 8, 9])
        img.label("again")
        img.add("sum", -100)
        img.store(isa.REG_SCRIPT_RP)
        img.djnz("rounds", "again")
        img.load("sum", isa.REG_FEED_DATA)
        img.write(isa.REG_IRQ_FORCE, 0b1100)
        img.wait(2, limit=9)
        img.wait(3, limit=9, clear=False)
        for cond, target in (("errors", "bad"), ("no errors", "one")):
            img.jump(target, cond)
        img.label("bad")
        img.end(flags=0x80)
        img.label("one")
        img.jump("bad", "timed out")
        img.jump("two", "not timed out")
        img.end(flags=0x80)
        img.label("two")
        img.jump("three")
        img.end(flags=0x80)
        img.label("three")
        img.end(flags=0x21)
        img.data("rounds", [3])
        img.data("sum", [1000])
        img.data("out", 4)

    chip, img = run(build, end=False)
    out = img.address("out")
    assert at(chip, img, "out", 4) == [out, out + 1, out + 2, 0]
    assert at(chip, img, "rounds", 2) == [0, 700] and chip.dp.feed.data == 700
    core = chip.core
    assert (core.trig_delay, core.trig_width, core.match_ctrl, core.crc_ctrl) == (0x11, 0x22, 0x5550, 3)
    assert list(core.lanes[1].txf) == [7, 8, 9] and core.irq == 0b1000 | 0x21


def test_s2_store_reaches_the_data_plane_only_and_not_lost():
    chip = Chip()
    chip.dp.lost = True
    chip, img = run(lambda img: (img.write(isa.REG_SCRIPT_RP, lambda: img.address("zero")), img.store(isa.REG_DP_STATUS, 2),
                                 img.data("x", [9, 9])), chip=chip)
    # DP_STATUS (a script runs; LOST is hidden), then index 0xC0, which is not there
    a = img.address("zero")
    assert chip.dp.mem[a:a + 2] == [isa.DP_SCRIPT, 0]
    chip.dp.rp = a
    chip, _ = run(lambda img: (img.write(isa.REG_SCRIPT_RP, 900), img.store(isa.REG_ID)), chip=chip)
    assert chip.dp.mem[900] == 0 and chip.dp.read(isa.REG_DP_STATUS) == isa.DP_LOST


@pytest.mark.parametrize("words", [1024, 512])
def test_s3_numbers_wrap(words):
    def build(img):
        img.code.append(script.ADD << 28 | 2 << 10 | (words + 100) % 1024)     # the word 100, if BUF has 512
        img.write(255, 5, isa.ctrl(enable=2))                                  # 255, then CTRL at 0
        img.write(isa.REG_SCRIPT_RP, 0x3FF)
        img.store(isa.REG_DP_INFO, 2)                                          # the last word, then word 0

    chip = Chip(words=words)
    chip.load([0xFFFFFFFF] * words)
    chip, _ = run(build, chip=chip, words=words)
    assert chip.dp.mem[100] == 1                                               # modulo 2^32
    assert [l.en for l in chip.core.lanes] == [0, 1, 0, 0]
    assert chip.dp.mem[words - 1] == words and chip.dp.mem[0] == isa.SCRIPT_RUN | chip.dp.pc - 1    # END came after it
    # N = 0 is 256
    chip, _ = run(lambda img: (img.write(isa.REG_SCRIPT_RP, 200), img.code.append(script.STORE << 28)), words=words)
    assert chip.dp.rp == 200 + 256


@pytest.mark.parametrize("limit", [1, 2, 7, 40])
def test_s4_a_flag_counts_until_the_last_cycle(limit):
    """The wait's own cycles are the script's cycles 8 to 7 + limit. A flag that is there before the last one ends
    counts, whenever it came; one that comes a cycle later does not."""
    for cycle in (1, 8, 7 + limit, 8 + limit, 9 + limit):
        edges = iter(range(-1, 1000))                                  # GO takes two edges, then cycle 1 begins

        def pins(chip):
            if next(edges) == cycle:
                chip.core.irq |= 1 << 5                                # as a lane would, during this cycle
            return 0, 0

        chip, _ = run(lambda img: img.wait(5, limit=limit, clear=False), pins=pins)
        assert bool(chip.dp.read(isa.REG_DP_STATUS) & isa.DP_TIMEOUT) == (cycle > 7 + limit), cycle
        assert chip.cycles == max(8, min(cycle, 7 + limit)) + 4


def test_s4_none_never_times_out():
    chip, _ = run(lambda img: img.pause(30))
    assert chip.dp.read(isa.REG_DP_STATUS) == 0 and chip.cycles == 7 + 30 + 4


@pytest.mark.parametrize("op", range(8, 16))
def test_s5_no_command(op):
    chip, _ = run(lambda img: (img.code.append(op << 28 | 0x0ABCDEF), img.write(isa.REG_TRIG_DELAY, 1)))
    assert chip.dp.read(isa.REG_DP_STATUS) == isa.DP_BAD and chip.core.trig_delay == 0 and chip.cycles == 4


def test_s6_stop_works_on_every_cycle():
    def build(img):
        echo(img)
        img.drain(0, 60, seed=5, check=1, flag=1, sniff=1)
        img.feed(0, 5, 60, gen=1, flag=0)
        img.write(isa.REG_SCRIPT_RP, 900)
        img.label("on")
        img.store(isa.REG_TRACE)
        img.add("n", 1)
        img.jump("on")
        img.data("n", [0])

    img = Image()
    build(img)
    words = img.build()
    for cycle in range(120, 170):
        chip = Chip()
        chip.load(words)
        chip.step(write=(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO))
        for _ in range(cycle):
            chip.step()
        assert chip.dp.read(isa.REG_DP_STATUS) & 7 == 7
        both = isa.SCRIPT_STOP | (isa.SCRIPT_GO if cycle % 2 else 0)
        chip.step(write=(isa.REG_SCRIPT_CTRL, both), stop=True)
        chip.step()
        after = (chip.dp.read(isa.REG_DP_STATUS), chip.dp.trace, chip.dp.crc, chip.dp.up, chip.dp.feed.count)
        assert after[0] & 7 == 0 and not after[0] & isa.DP_LOST
        for _ in range(20):
            chip.step()
        assert after == (chip.dp.read(isa.REG_DP_STATUS), chip.dp.trace, chip.dp.crc, chip.dp.up, chip.dp.feed.count)
        assert chip.core.irq == 0, "no flag"


def test_s7_a_script_changes_itself():
    def build(img):
        img.label("write")
        img.write(isa.REG_TRIG_DELAY, 5)
        img.add(("write", 1), 100)                                     # its operand,
        img.add("write", 1 << 10)                                      # its register,
        img.djnz("rounds", "write")
        img.add("next", script.END << 28 | 0x55 << 10)                 # and the command that comes now
        img.label("next")
        img.code.append(0)
        img.data("rounds", [2])

    chip, _ = run(build)
    assert (chip.core.trig_delay, chip.core.trig_width, chip.core.irq) == (5, 105, 0x55)


@pytest.mark.parametrize("name, cycles, build", [
    ("END", 0, lambda i: None),
    ("JUMP", 4, lambda i: (i.jump("l"), i.label("l"))),
    ("JUMP that does not", 4, lambda i: i.jump("zero", "errors")),
    ("LOAD", 8, lambda i: i.load("zero", isa.REG_TRIG_DELAY)),
    ("ADD", 8, lambda i: i.add("zero", 1)),
    ("DJNZ", 8, lambda i: (i.djnz("zero", "l"), i.label("l"))),
    *[(f"WRITE {n}", 4 + 4 * n, lambda i, n=n: i.write(isa.REG_TRIG_DELAY, *[1] * n)) for n in (1, 2, 5)],
    *[(f"WRITE {n} packed", 4 + n + 3 * ((n + 1) // 2), lambda i, n=n: i.write_packed(isa.REG_TRIG_DELAY, [1] * n)) for n in (1, 2, 5, 6)],
    *[(f"STORE {n}", 3 + 3 * n, lambda i, n=n: i.store(isa.REG_TRACE, n)) for n in (1, 2, 5)],
    *[(f"WAIT that ends after {n}", 7 + n, lambda i, n=n: i.wait(1, limit=n)) for n in (1, 2, 9)],
    *[(f"WAIT NONE {n}", 7 + max(n, 1), lambda i, n=n: i.pause(n)) for n in (0, 1, 9)],
    ("WAIT for a flag that is there", 8 + 8, lambda i: (i.write(isa.REG_IRQ_FORCE, 2), i.wait(1, limit=9, clear=False))),
    ("WAIT that clears it", 8 + 9, lambda i: (i.write(isa.REG_IRQ_FORCE, 2), i.wait(1, limit=9))),
])
def test_s8_cycles(name, cycles, build):
    chip = Chip()
    chip.dp.rp = 900
    chip, _ = run(build, chip=chip)
    assert chip.cycles == cycles + 4, name                             # END takes 4
    trace = 1
    for _ in range(chip.cycles):
        trace = isa.xorshift32(trace)
    assert chip.dp.trace == trace, "with idle pins TRACE counts the same cycles"


# -------------------------------------------------------- FEED, DRAIN, CHECK
def feed_only(count, **ctrl):
    """FEED `count` words to lane 0, which takes them all and says nothing."""
    sink = asm.assemble_one(".program s\n.wrap_target\n out null, 32\n.wrap\n")

    def build(img):
        img.frames(host.load_frames(sink, shiftctrl=isa.shiftctrl(autopull=1)))
        img.write(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))
        img.write(isa.REG_IRQ, 0xFF)
        img.label("feed")
        img.feed(0, 7 if ctrl.get("gen") else "words", count, flag=0, **ctrl)
        img.wait(0, limit=10_000)
        img.data("words", generated(3, max(count, 1)))
    return build


def test_f1_words_from_buf_in_order_and_the_flag():
    def build(img):
        echo(img)
        img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
        for n, flag in ((0, 6), (9, 5)):
            img.drain(0, n, "back", store=1, flag=4)
            img.feed(0, "words", n, flag=flag)
            img.wait(flag, limit=500, clear=False)
            img.wait(4, limit=500)
            img.store(isa.REG_FEED_AREA)
        img.data("words", generated(77, 9))
        img.data("back", 10)
        img.data("out", 2)

    chip, img = run(build)
    assert at(chip, img, "back", 10) == generated(77, 9) + [0]
    a = img.address("words")
    assert at(chip, img, "out", 2) == [isa.area(a, 0), isa.area(a + 9, 0)]
    assert chip.core.irq == 1 << 6 | 1 << 5 and chip.dp.read(isa.REG_DP_STATUS) == 0


def test_f2_the_generator():
    def build(img):
        echo(img)
        for k, seed in enumerate((1, 0)):
            img.drain(0, 8, ("back", 8 * k), store=1, flag=4)
            img.write(isa.REG_FEED_DATA, seed)
            for _ in range(2):                                         # two transfers, one sequence
                img.write(isa.REG_FEED_AREA, isa.area(0, 4), isa.feed_ctrl(gen=1, flag=5))
                img.wait(5, limit=500)
            img.wait(4, limit=500)
        img.data("back", 16)

    chip, img = run(build)
    back = at(chip, img, "back", 16)
    assert back[:4] == [1, 270369, 67634689, 2647435461], "xorshift32 of Marsaglia's paper (13, 17, 5), from 1"
    assert back == generated(1, 8) + [0] * 8


def test_f2_the_generators_period():
    """T is invertible and T^(2^32 - 1) = 1, but no smaller power that divides it: the period is full."""
    def times(a, b):                                                   # matrices over GF(2), as the images of 32 bits
        return [_xor(b, column) for column in a]

    def _xor(m, v):
        out = 0
        for k in range(32):
            if v >> k & 1:
                out ^= m[k]
        return out

    def power(m, n):
        out = [1 << k for k in range(32)]
        while n:
            if n & 1:
                out = times(out, m)
            m, n = times(m, m), n >> 1
        return out

    step, one = [isa.xorshift32(1 << k) for k in range(32)], [1 << k for k in range(32)]
    assert power(step, 2**32 - 1) == one
    for prime in (3, 5, 17, 257, 65537):                               # the factors of 2^32 - 1
        assert power(step, (2**32 - 1) // prime) != one


def test_f3_never_too_much():
    """A lane that takes a word every 300 cycles, and one that is not there: FEED waits, and nothing is lost."""
    slow = asm.assemble_one(".program s\n.wrap_target\n out null, 32 [29]\n nop [31]\n nop [31]\n.wrap\n")

    def build(img):
        img.frames(host.load_frames(slow, clkdiv=3, shiftctrl=isa.shiftctrl(autopull=1)))
        img.write(isa.REG_CTRL, isa.ctrl(enable=1))
        img.feed(0, 1, 12, gen=1, flag=0)
        img.wait(0, limit=5000)
        img.feed(3, 1, 1, gen=1, flag=1)
        img.wait(1, limit=1000)

    chip = Chip(lanes=3)
    chip, _ = run(build, chip=chip)
    assert chip.core.bus_read(isa.REG_FDEBUG) & 0x000F0000 == 0, "TXOVER"
    assert chip.dp.read(isa.REG_DP_STATUS) == isa.DP_TIMEOUT | isa.DP_FEED and chip.dp.feed.count == 1


@pytest.mark.parametrize("reg", [isa.REG_FEED_DATA, isa.REG_FEED_AREA, isa.REG_DRAIN_DATA, isa.REG_DRAIN_AREA])
def test_f4_r1_a_write_to_data_or_area_stops_the_transfer(reg):
    name = "feed" if reg < isa.REG_DRAIN_DATA else "drain"

    def build(img):
        img.feed(1, 0, 9, flag=1)                                      # nobody reads the lane's FIFO: it stays full
        img.drain(1, 9, flag=2)                                        # and nothing comes
        img.pause(60)
        img.write(reg, 0)                                              # COUNT 0 does not count as done
        img.pause(60)

    chip, _ = run(build)
    assert chip.core.irq == 0
    status = chip.dp.read(isa.REG_DP_STATUS)
    assert status == (isa.DP_DRAIN if name == "feed" else isa.DP_FEED)


@pytest.mark.parametrize("gen, sniff, each", [(0, 0, 4), (1, 0, 2), (0, 1, 12), (1, 1, 10)])
def test_f5_cycles(gen, sniff, each):
    """The difference between two counts is what the words take, as long as the script does nothing meanwhile."""
    a, b = (run(feed_only(n, gen=gen, sniff=sniff))[0].cycles for n in (40, 140))
    assert b - a == 100 * each


@pytest.mark.parametrize("ctrl, each", [(dict(), 3), (dict(store=1), 4), (dict(check=1, seed=1), 6), (dict(check=1), 8),
                                        (dict(check=1, store=1), 9), (dict(sniff=1), 11), (dict(check=1, store=1, sniff=1), 17)])
def test_r4_cycles(ctrl, each):
    """A lane that pushes on every cycle keeps the FIFO full, so only DRAIN's own time counts."""
    source = asm.assemble_one(".program s\n.wrap_target\n push noblock\n.wrap\n")

    def cycles(n):
        def build(img):
            img.frames(host.load_frames(source))
            img.write(isa.REG_CTRL, isa.ctrl(enable=1))
            img.pause(20)
            img.drain(0, n, 500, flag=0, **ctrl)
            img.wait(0, limit=10_000)
        chip = Chip()
        chip.load([0] * 1024)
        return run(build, chip=chip)[0].cycles
    assert cycles(140) - cycles(40) == 100 * each


def test_r2_what_happens_to_a_word():
    data, old = generated(9, 6), generated(8, 6)

    def build(img):
        echo(img)
        img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
        for k, ctrl in enumerate((dict(), dict(store=1), dict(check=1), dict(store=1, check=1))):
            img.drain(0, 6, ("here", 6 * k), clear=1, flag=0, **ctrl)
            img.feed(0, "data", 6)
            img.wait(0, limit=500)
            img.store(isa.REG_CHECK_COUNT)
        img.data("data", data)
        img.data("here", old * 4)
        img.data("out", 4)

    chip, img = run(build)
    wrong = powercut.expected_counts(b"".join(w.to_bytes(4, "little") for w in data), b"".join(w.to_bytes(4, "little") for w in old))
    assert at(chip, img, "here", 24) == old + data + old + data
    assert at(chip, img, "out", 4) == [0, 0, wrong, wrong]


def test_r3_the_words_are_drains():
    chip = Chip()
    chip.core.lanes[0].rxf.extend([1, 2, 3])
    chip.core.lanes[1].rxf.extend([4, 5])
    chip.step(write=(isa.REG_DRAIN_AREA, isa.area(0, 9)))
    chip.step(write=(isa.REG_DRAIN_CTRL, isa.drain_ctrl(lane=0, store=1, sniff=1)))
    chip.step()
    chip.step(pop=0)                                                   # DRAIN's lane: nothing, and LOST
    chip.step(pop=1)                                                   # another: as always
    for _ in range(60):
        chip.step()
    assert chip.dp.mem[:3] == [1, 2, 3] and list(chip.core.lanes[1].rxf) == [5] and chip.dp.lost
    assert chip.core.bus_read(isa.REG_FDEBUG) & 0xF00 == 0


def check(got, want, inv=False, gen=None, chip=None, clear=True):
    """The chip after DRAIN has compared the words `got`, from the lane, with `want`."""
    def build(img):
        echo(img)
        img.drain(0, len(got), "want" if gen is None else 0, seed=gen, check=1, inv=inv, clear=clear, flag=0)
        img.feed(0, "got", len(got))
        img.wait(0, limit=5000)
        img.data("got", got)
        img.data("want", want)

    chip, img = Chip(), Image()
    build(img)
    img.end()
    chip.load(img.build())
    chip.run()
    return chip.dp


def test_c1_what_is_right():
    words = generated(123, 10)
    assert check(words, words).read(isa.REG_CHECK_COUNT) == 0
    assert check(words, [], gen=123).read(isa.REG_CHECK_COUNT) == 0
    assert check([w ^ 0xFFFFFFFF for w in words], words, inv=True).read(isa.REG_CHECK_COUNT) == 0
    assert check([0xFFFFFFFF] * 4, [], gen=0, inv=True).read(isa.REG_CHECK_COUNT) == 0, "an erased page"
    assert check(words, [], gen=124).read(isa.REG_CHECK_COUNT) != 0


@pytest.mark.parametrize("seed", range(20))
def test_c2_c3_the_counts_and_the_first_wrong_byte(seed):
    r = random.Random(seed)
    want = [r.getrandbits(32) for _ in range(r.randint(1, 12))]
    got = [w ^ (r.getrandbits(32) & r.getrandbits(32) & r.getrandbits(32) if r.random() < 0.5 else 0) for w in want]
    dp = check(got, want)
    a, b = (b"".join(w.to_bytes(4, "little") for w in x) for x in (got, want))
    assert dp.read(isa.REG_CHECK_COUNT) == powercut.expected_counts(a, b)
    wrong = [k for k in range(len(a)) if a[k] != b[k]]
    dq = 0
    for k in wrong:
        dq |= a[k] ^ b[k]
    first = wrong[0] if wrong else None
    assert dp.read(isa.REG_CHECK_FIRST) == (0 if first is None else (len(want) - first // 4) << 16 | first % 4 << 8 | dq)


@pytest.mark.parametrize("op, inv, count", [("", 1, 0xFFFF0000), ("!", 0, 0x0000FFFF)])
def test_c2_a_sum_stays_at_its_end(op, inv, count):
    """2,100 words of which every bit is wrong, 67,200 bits: zeros that should be ones, and the other way round."""
    prog = asm.assemble_one(f".program e\n.wrap_target\n pull block\n mov isr, {op}osr\n push block\n.wrap\n")

    def build(img):
        img.frames(host.load_frames(prog))
        img.write(isa.REG_CTRL, isa.ctrl(enable=1))
        img.drain(0, 2100, seed=0, check=1, inv=inv, flag=0)
        img.feed(0, 0, 2100, gen=1)
        img.wait(0, limit=40_000)

    assert run(build)[0].dp.read(isa.REG_CHECK_COUNT) == count


def test_c4_it_adds_up_until_it_is_cleared():
    def build(img):
        echo(img)
        img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
        for clear in (0, 0, 1, 0):
            img.drain(0, 1, seed=0, check=1, clear=clear, flag=0)
            img.write(isa.reg_txf(0), 7)
            img.wait(0, limit=100)
            img.store(isa.REG_CHECK_COUNT)
        img.write(isa.REG_CHECK_COUNT, 0xFFFFFFFF)
        img.store(isa.REG_CHECK_COUNT, 2)
        img.data("out", 6)

    chip, img = run(build)
    assert at(chip, img, "out", 6) == [3, 6, 3, 6, 0, 0]


# ------------------------------------------------------------------ SNIFF
def crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return crc


def reverse(v):
    return int(f"{v:032b}"[::-1], 2)


@pytest.mark.parametrize("ctrl, poly, start, result, right", [
    (0, 0x80050000, 0x4F4E0000, lambda v: v >> 16, onfi.onfi_crc16),
    (1, 0x04C11DB7, 0xFFFFFFFF, lambda v: reverse(v) ^ 0xFFFFFFFF, zlib.crc32),
    (1, 0x1EDC6F41, 0xFFFFFFFF, lambda v: reverse(v) ^ 0xFFFFFFFF, isa.crc32c),
    (0, 0x07000000, 0, lambda v: v >> 24, crc8),
])
@pytest.mark.parametrize("unit", ["feed", "drain"])
@pytest.mark.parametrize("high_first", [0, 1])
def test_n1_n2_the_crcs_of_the_table(ctrl, poly, start, result, right, unit, high_first):
    data = random.Random(4).randbytes(48)

    def build(img):
        echo(img)
        img.write(isa.REG_SNIFF_CTRL, ctrl | high_first << 1, poly, start)
        img.drain(0, 12, flag=0, sniff=unit == "drain")
        img.feed(0, "data", 12, sniff=unit == "feed")
        img.wait(0, limit=1000)
        img.data("data", [int.from_bytes(data[i:i + 4], "big" if high_first else "little") for i in range(0, 48, 4)])

    chip, _ = run(build)
    v = chip.dp.read(isa.REG_SNIFF_DATA)
    assert result(v) == right(data)
    text = open(os.path.join(ROOT, "docs", "isa.md"), encoding="utf-8").read()
    assert f"| {ctrl} | {poly:#010X} | ".replace("0X", "0x") in text, "the table in 14.7"


def test_n3_two_users_take_turns_word_by_word():
    """FEED and DRAIN both use the CRC for the same three words: the result is that of six whole words, each unit's
    in their order."""
    words = [0x01020304, 0xAABBCCDD, 0x55667788]

    def build(img):
        echo(img)
        img.write(isa.REG_SNIFF_CTRL, 0, 0x04C11DB7, 0)
        img.drain(0, 3, flag=0, sniff=1)
        img.feed(0, "data", 3, sniff=1)
        img.wait(0, limit=1000)
        img.data("data", words)

    def crc(order):
        v, queues = 0, [iter(words), iter(words)]
        for unit in order:
            v ^= int.from_bytes(next(queues[unit]).to_bytes(4, "little"), "big")
            for _ in range(32):
                v = (v << 1 ^ (0x04C11DB7 if v >> 31 else 0)) & 0xFFFFFFFF
        return v

    chip, _ = run(build)
    orders = [[k in drains for k in range(6)] for drains in itertools.combinations(range(6), 3)]
    assert chip.dp.crc in [crc(o) for o in orders]


# ------------------------------------------------------- TRACE and the host
def test_t1_every_pin_on_every_cycle():
    """A program that moves all pins, and TRACE worked out from the pins."""
    prog = asm.assemble_one(".program p\n.pio_version 1\n mov pindirs, ~null\n.wrap_target\n mov pins, ts\n mov pindirs, ts\n.wrap\n")

    def build(img):
        img.frames(host.load_frames(prog, pinctrl=isa.pinctrl(out_count=15, out_base=0, set_count=0)))
        img.write(isa.REG_CTRL, isa.ctrl(enable=1))
        img.pause(100)

    seen = []

    def pins(chip):
        if chip.dp.running():
            seen.append(chip.core.uo_lane << 16 | chip.core.uio_oe << 8 | chip.core.uio_out)
        return 0, 0

    chip, _ = run(build, pins=pins)
    trace = 1
    for p in seen:
        trace = isa.xorshift32(trace) ^ p
    assert len(seen) == chip.cycles and chip.dp.trace == trace and len(set(seen)) > 90


def test_t2_one_pulse_one_cycle_later_is_another_number():
    def build(delay):
        def image(img):
            img.write(isa.REG_TRIG_DELAY, delay, 3)
            img.write(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=1, pin=2))
            img.write(isa.REG_IRQ_FORCE, 2)
            img.pause(80)
        return image
    numbers = [run(build(d))[0].dp.trace for d in range(5, 60)]
    assert len(set(numbers)) == len(numbers) and run(build(5))[0].dp.trace == numbers[0]


def test_h1_drain_then_feed_then_script_then_the_host():
    """All four want BUF on one edge. They get it one after the other, in this order."""
    chip = Chip()
    chip.load([script.JUMP << 28] * 1024)                              # a script that reads BUF and does no more
    dp = chip.dp
    for name, reg, ctrl in (("drain", isa.REG_DRAIN_AREA, isa.drain_ctrl(check=1)), ("feed", isa.REG_FEED_AREA, isa.feed_ctrl())):
        dp._write(reg, isa.area(100, 5))
        dp._write(reg + 1, ctrl)
    dp.start("script", 0)
    order = []
    for _ in range(6):
        order.append(tuple(n for n, w in dp.wants.items() if isinstance(w, Read)) + (("host",) if dp.access or not order else ()))
        chip.access = (7,) if len(order) == 1 else None
        chip.step()
    assert order[:4] == [("drain", "feed", "script", "host"), ("feed", "script", "host"), ("script", "host"), ("host",)], order
    assert dp.host_word == script.JUMP << 28


def test_h4_the_host_waits_twelve_cycles_at_most():
    """At random; for every possible case it is proven (formal/host_waits.sv)."""
    longest = 0
    for seed in range(12):
        r, chip = random.Random(seed), Chip()
        chip.load(randimage.random_image(r, 1024, 4))
        chip.step(write=(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO))
        waited = 0
        for _ in range(3000):
            chip.step(ui_in=r.getrandbits(8), access=(r.randrange(1024),) if chip.access is None and chip.dp.access is None else None)
            waited = waited + 1 if chip.dp.access else 0
            longest = max(longest, waited)
    assert 2 <= longest <= 12, longest


def test_h2_a_script_and_a_host_that_never_stops():
    """What P8 proves for the RTL: the same results, the same signature; and LOST."""
    def go(noise):
        r, chip, nand = random.Random(3), Chip(), onfi.Nand()
        data = r.randbytes(64)
        img = powercut.image(ONFI, nand.geo, data, (8, 10), (40, 900), power_up=120)
        chip.load(img.build())
        bench = NandBench(chip, nand)
        chip.step(*bench.pins(chip), write=(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO))
        chip.step(*bench.pins(chip))
        while chip.dp.running():
            what = {}
            if noise and r.random() < 0.3:
                what = r.choice([dict(write=(r.randrange(256), r.getrandbits(32))), dict(pop=0), dict(under=r.randrange(4)),
                                 dict(access=(r.randrange(1024),)), dict(access=(r.randrange(1024), r.getrandbits(32)))])
            chip.step(*bench.pins(chip), **what)
        chip.step(*bench.pins(chip))
        return chip.dp.trace, at(chip, img, "results", 8), chip.core.irq, chip.dp.read(isa.REG_DP_STATUS), len(nand.violations)

    quiet, noisy = go(False), go(True)
    assert quiet[:3] == noisy[:3] and quiet[4] == noisy[4] == 0
    assert noisy[3] == quiet[3] | isa.DP_LOST


def test_h3_without_a_script_the_host_goes_first():
    """FEED sends 50 words to lane 0 and the host pops the answers, while it writes a register on most edges.
    Every word and every write arrives."""
    chip, r, got = Chip(), random.Random(1), []
    for reg, *values in (_frame(f) for f in host.load_frames(ECHO)):
        for k, v in enumerate(values):
            chip.step(write=(reg + k, v))
    for reg, v in ((isa.REG_CTRL, 1), (isa.REG_FEED_DATA, 9), (isa.REG_FEED_AREA, isa.area(0, 50)),
                   (isa.REG_FEED_CTRL, isa.feed_ctrl(gen=1, flag=3))):
        chip.step(write=(reg, v))
    for n in range(2000):
        rxf = chip.core.lanes[0].rxf
        pop = 0 if rxf and chip.pop is None else None
        got += [rxf[0]] if pop == 0 else []
        busy = r.random() < 0.8
        chip.step(pop=pop, write=(isa.REG_TRIG_DELAY, n) if busy else None)
        assert not busy or chip.bus == (isa.REG_TRIG_DELAY, n)
    assert got == generated(9, 50) and chip.core.irq == 1 << 3 and not chip.dp.lost
    assert chip.core.bus_read(isa.REG_FDEBUG) & 0x000F0000 == 0


def _frame(f):
    if f[0] == host.CMD_WRITE_IMEM:
        return (isa.REG_INSTR_MEM0 + f[1], *(int.from_bytes(f[i:i + 2], "big") for i in range(2, len(f), 2)))
    if f[0] == host.CMD_FORCE:
        return isa.reg_sm(f[1], isa.SM_INSTR), int.from_bytes(f[2:4], "big")
    return (f[1], *(int.from_bytes(f[i:i + 4], "big") for i in range(2, len(f), 4)))


# --------------------------------------------------------------- the experiment
class NandBench:
    """The flash model on the pins of a Chip, as in test_onfi_program.py: one clock edge every 25 ns."""

    def __init__(self, chip, nand):
        self.chip, self.nand, self.t = chip, nand, 0

    def pins(self, chip):
        """What the chip's pins do to the flash since the last edge, and what it answers just before the next."""
        core, n = chip.core, self.nand
        uo, oe = core.uo_lane, core.uio_oe
        n.pins(self.t, cle=uo & 1, ale=uo >> 1 & 1, we=uo >> 2 & 1, re=uo >> 3 & 1, ce=uo >> 4 & 1, wp=uo >> 5 & 1,
               dq=core.uio_out if oe else None, power=0 if uo >> powercut.CUT & 1 else 1)
        self.t += CLK_NS
        d = n.dq_out(self.t - 1)
        return n.rb_out(self.t - 1) << 3, 0 if d is None else d


def test_the_power_cut_experiment():
    """The image of test/test_dp.py, on the model: the same cuts, the same counts, and the TRACE that the RTL and
    the netlist have (test_dp_power_cut_experiment)."""
    chip, nand = Chip(), onfi.Nand()
    data = random.Random(7).randbytes(nand.geo.page_size)
    delays, rows = (40, 1000, 1960), (8, 10, 12)
    img = powercut.image(ONFI, nand.geo, data, rows, delays, power_up=nand.busy.tPOR // CLK_NS + 40)
    chip.load(img.build())
    cycles = chip.run(pins=NandBench(chip, nand).pins)
    out = at(chip, img, "results", 12)
    assert nand.violations == []
    assert [c.since_confirm for c in nand.cuts] == [(d + 5) * CLK_NS for d in delays]
    for r, cut in enumerate(nand.cuts):
        assert out[4 * r] == powercut.expected_counts(nand.mem[(cut.block, cut.page)], data)
    assert chip.dp.read(isa.REG_DP_STATUS) == isa.DP_ERRORS and chip.core.irq == 1 << 6
    assert (cycles, chip.dp.trace) == (powercut.CYCLES, powercut.TRACE)


def test_a_page_that_does_not_fit_into_buf():
    """A page of 8,192 bytes, twice the size of BUF: both generators make its data, one for the lane and one for
    CHECK. The counts are what the flash kept."""
    seed, size, delays, rows = 0x2026_1225, 8192, (300, 1500), (8, 10)
    chip, nand = Chip(), onfi.Nand(geometry=onfi.Geometry(page_size=size, spare_size=0))
    img = powercut.image(ONFI, nand.geo, size, rows, delays, power_up=nand.busy.tPOR // CLK_NS + 40, seed=seed)
    assert len(img.build()) < 160
    chip.load(img.build())
    chip.run(pins=NandBench(chip, nand).pins)
    assert nand.violations == [] and [c.since_confirm for c in nand.cuts] == [(d + 5) * CLK_NS for d in delays]
    data, out = powercut.generated_page(seed, size), at(chip, img, "results", 8)
    for r, cut in enumerate(nand.cuts):
        kept = nand.mem[(cut.block, cut.page)]
        assert out[4 * r] == powercut.expected_counts(kept, data) > 1000
        first = next(k for k in range(size) if kept[k] != data[k])
        assert out[4 * r + 1] >> 8 == (size // 4 - first // 4) << 8 | first % 4
    assert not chip.dp.read(isa.REG_DP_STATUS) & isa.DP_TIMEOUT
