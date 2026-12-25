# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The data plane (v2, docs/isa.md 14) through the pins of the whole chip: SCRIPT, FEED, DRAIN, CHECK,
SNIFF, TRACE. Each test writes one image into BUF, says GO, and reads the results: what a user does.

The last tests put them together: one image programs a NAND page, cuts the power on a chosen clock cycle,
brings it back, reads the page, counts the wrong bits and goes on to the next cut, without the host; and the
same image takes the same cycles while the host sends whatever it likes.
"""
import random
import zlib

import cocotb
from cocotb.triggers import FallingEdge

from build import BUF_WORDS as N, LANES
from nand_model import NandOnChip
from test import CLK_NS, start
from test_buf import read, shift
from test_onfi import ONFI
from nandseq import asm, host, isa, onfi, powercut
from nandseq.dataplane import Chip
from nandseq.script import Image

ECHO = asm.assemble_one(".program echo\n.wrap_target\n pull block\n mov isr, osr\n push block\n.wrap\n")


async def go(h, img, wait=True):
    await h.xfer(host.buf_write(0, img.build()))
    await h.write_reg(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO | img.address("start") if "start" in img.at else isa.SCRIPT_GO)
    return await finish(h) if wait else None


async def finish(h):
    for _ in range(500):                                               # 0.3 million clock cycles
        if not await h.read_reg(isa.REG_SCRIPT_CTRL) & isa.SCRIPT_RUN:
            return await h.read_reg(isa.REG_DP_STATUS)
    raise AssertionError("the script does not end")


async def results(h, img, name, count):
    return host.words_from_reply(await h.xfer(host.buf_read(img.address(name), count)), 4)


def echo_image():
    """Lane 0 sends back every word it gets."""
    img = Image(N)
    img.frames(host.load_frames(ECHO))
    img.write(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))
    return img


def generated(seed, count):
    words = []
    for _ in range(count):
        words.append(seed)
        seed = isa.xorshift32(seed)
    return words


@cocotb.test()
async def test_dp_script(dut):
    """Every command of SCRIPT once: the registers, the words in BUF and the flags it leaves."""
    h = await start(dut)
    img = Image(N)
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
    img.write(isa.REG_TRIG_DELAY, 0x111111, 0x222222)            # two registers in a row
    img.write_packed(isa.REG_TRIG_CTRL + 3, [0x5550, 0x0003])    # MATCH_CTRL, CRC_CTRL: 16 bits each
    img.write_same(isa.reg_txf(1), [7, 8, 9])                    # three words into one FIFO
    img.label("again")
    img.add("sum", 100)
    img.add("sum", -1)
    img.store(isa.REG_SCRIPT_RP)                                 # RP counts up: a word of BUF for each round
    img.djnz("rounds", "again")
    img.load("sum", isa.REG_NSCTRL)
    img.write(isa.REG_IRQ_FORCE, 0b100)
    img.wait(2, limit=50)                                        # set already: no time-out, and cleared
    img.jump("bad", "timed out")
    img.wait(3, limit=20)                                        # nobody sets it
    img.jump("bad", "not timed out")
    img.jump("bad", "errors")
    img.jump("good", "no errors")
    img.label("bad")
    img.end(flags=0x80)
    img.label("good")
    img.pause(10)
    img.end(flags=0x21)
    img.data("rounds", [5])
    img.data("sum", [0xFFFFFFF0])                                # 32-bit sums
    img.data("out", 8)
    status = await go(h, img)
    assert status == isa.DP_TIMEOUT, hex(status)
    assert await h.read_reg(isa.REG_IRQ) == 0x21
    out = img.address("out")
    assert await results(h, img, "out", 6) == [out, out + 1, out + 2, out + 3, out + 4, 0]
    assert await results(h, img, "rounds", 2) == [0, 0xFFFFFFF0 + 5 * 99 & 0xFFFFFFFF]
    assert await h.read_reg(isa.REG_TRIG_DELAY, 3) == [0x111111, 0x222222, 0x5550]
    assert await h.read_reg(isa.REG_CRC_CTRL) == 3
    assert await h.read_reg(isa.REG_NSCTRL) == (0xFFFFFFF0 + 5 * 99) & 0xF
    assert (await h.read_reg(isa.REG_FLEVEL) >> 8) & 0xF == 3
    # GO starts clean, whatever the run before left: here FEED and DRAIN at work and an error in CHECK
    busy = echo_image()
    busy.drain(0, 1, seed=1, check=1, flag=0)
    busy.write(isa.reg_txf(0), 0)
    busy.wait(0, limit=100)
    busy.drain(1, 5)
    busy.feed(1, 0, 5)
    busy.end()
    assert await go(h, busy) == isa.DP_ERRORS | isa.DP_FEED | isa.DP_DRAIN
    # a word that is no command stops the script and says so; writing the bits clears them
    await h.write_reg(isa.REG_IRQ, 0xFF)
    await h.xfer(host.buf_write(0, [0x9ABCDEF0, 0xFF << 10]))          # an END that would set all flags comes next
    await h.write_reg(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO)
    assert await finish(h) == isa.DP_BAD, "GO cleared TIMEOUT"
    assert await h.read_reg(isa.REG_IRQ) == 0
    await h.write_reg(isa.REG_DP_STATUS, isa.DP_BAD)
    assert await h.read_reg(isa.REG_DP_STATUS) == 0


@cocotb.test()
async def test_dp_feed_and_drain(dut):
    """FEED sends words from BUF to a lane, DRAIN stores what the lane sends back; each sets its flag."""
    h = await start(dut)
    rng = random.Random(3)
    words = [rng.getrandbits(32) for _ in range(40)]
    img = echo_image()
    img.drain(0, 40, "back", store=1, flag=5)
    img.feed(0, "words", 40, flag=4)
    img.wait(4, limit=2000)
    img.wait(5, limit=2000)
    img.end()
    img.data("words", words)
    img.data("back", 41)
    assert await go(h, img) == 0
    assert await results(h, img, "back", 41) == words + [0]
    assert await h.read_reg(isa.REG_FEED_AREA) == isa.area(img.address("words") + 40, 0)
    assert await h.read_reg(isa.REG_DRAIN_AREA) == isa.area(img.address("back") + 40, 0)
    assert await h.read_reg(isa.REG_FDEBUG) & 0x000F000F == 0, "no word lost"


@cocotb.test()
async def test_dp_generator_and_check(dut):
    """300 generated words, not one in BUF: right against their own seed; against another seed, against BUF
    and as an erased page, CHECK counts what Python counts."""
    h = await start(dut)
    seed, n = 0x2026_1225, 300
    sent = generated(seed, n)
    img = echo_image()
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))

    def check(count, first, **drain):
        img.drain(0, count, check=1, clear=1, flag=0, **drain)
        img.feed(0, first, count, gen=1)
        img.wait(0, limit=20000)
        img.store(isa.REG_CHECK_COUNT, 2)

    flipped = [sent[0], sent[1] ^ 0x00400000, sent[2], sent[3] ^ 0x80000001]
    check(n, seed, seed=seed)                        # the same generator on both ends
    check(4, seed, seed=seed ^ 1)
    check(4, seed, place="flipped")
    check(2, 0, seed=0, inv=1)                       # zeros, where an erased page would have ones
    img.end()
    img.data("flipped", flipped)
    img.data("out", 8)
    assert await go(h, img) == isa.DP_ERRORS

    def expect(got, want):
        up = down = dq = 0
        first = None
        for i, (g, w) in enumerate(zip(got, want)):
            up, down = up + (g & ~w).bit_count(), down + (w & ~g).bit_count()
            for b in range(4):
                e = ((g ^ w) >> 8 * b) & 0xFF
                dq |= e
                first = (len(want) - i, b) if e and first is None else first
        count, byte = first or (0, 0)
        return [down << 16 | up, count << 16 | byte << 8 | dq]

    assert await results(h, img, "out", 8) == (expect(sent, sent) + expect(sent[:4], generated(seed ^ 1, 4))
                                               + expect(sent[:4], flipped) + expect([0, 0], [0xFFFFFFFF] * 2))


@cocotb.test()
async def test_dp_counts_stay_at_their_end(dut):
    """67,200 wrong bits: the sum says 65535."""
    h = await start(dut)
    img = echo_image()
    img.drain(0, 2100, seed=0, check=1, inv=1, flag=0)
    img.feed(0, 0, 2100, gen=1)
    img.wait(0, limit=40_000)
    img.end()
    assert await go(h, img) == isa.DP_ERRORS
    assert await h.read_reg(isa.REG_CHECK_COUNT) == 0xFFFF0000


@cocotb.test()
async def test_dp_sniff(dut):
    """The CRC unit: ONFI's CRC-16 over words FEED sends, and Ethernet's CRC-32 over words DRAIN takes."""
    h = await start(dut)
    data = bytes(random.Random(5).randrange(256) for _ in range(64))
    img = echo_image()
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
    img.write(isa.REG_SNIFF_CTRL, isa.sniff_ctrl(), 0x8005 << 16, 0x4F4E << 16)
    img.feed(0, "data", 16, sniff=1)
    img.drain(0, 16, flag=0)
    img.wait(0, limit=2000)
    img.store(isa.REG_SNIFF_DATA)
    img.write(isa.REG_SNIFF_CTRL, isa.sniff_ctrl(lsb_first=1), 0x04C11DB7, 0xFFFFFFFF)
    img.feed(0, "data", 16)
    img.drain(0, 16, sniff=1, flag=0)
    img.wait(0, limit=2000)
    img.store(isa.REG_SNIFF_DATA)
    img.end()
    img.data("data", [int.from_bytes(data[i:i + 4], "little") for i in range(0, 64, 4)])
    img.data("out", 2)
    assert await go(h, img) == 0
    crc16, crc32 = await results(h, img, "out", 2)
    assert crc16 == onfi.onfi_crc16(data) << 16
    assert int(f"{crc32:032b}"[::-1], 2) ^ 0xFFFFFFFF == zlib.crc32(data)


@cocotb.test()
async def test_dp_trace(dut):
    """TRACE is the signature of the output pins on every cycle of the run: the same number as Python's, from
    the pins seen outside. A pulse one cycle later gives another number."""
    h = await start(dut)
    signatures = []
    for gap in (20, 21, 20):
        img = Image(N)
        img.write(isa.REG_TRIG_DELAY, gap, 3)                        # uo_out[2] pulses for 3 cycles
        img.write(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=1, pin=2))
        img.write(isa.REG_IRQ_FORCE, 2)
        img.pause(60)
        img.end()
        cocotb.start_soon(go(h, img, wait=False))
        pins = []
        while not any(p & 0b100 << 16 for p in pins[:-40]):          # until 40 cycles after the pulse began
            assert len(pins) < 60_000, "no pulse"
            await FallingEdge(dut.clk)
            pins.append(int(dut.uo_out.value[6:0]) << 16 | int(dut.uio_oe.value) << 8 | int(dut.uio_out.value))
        await h.xfer(host.status())
        assert await finish(h) == 0
        got = await h.read_reg(isa.REG_TRACE)
        signatures.append(got)
        # before and after the pulse the pins are 0, so only the number of cycles is open: some run fits
        begin = next(i for i, p in enumerate(pins) if p)
        pulse = [p for p in pins if p]
        fits = []
        for before in range(20, 120):
            t = 1
            for p in [0] * before + pulse:
                t = isa.xorshift32(t) ^ p
            for after in range(80):
                if t == got:
                    fits.append((before, after))
                t = isa.xorshift32(t)
        assert len(pulse) == 3 and len(fits) == 1, (begin, fits)
        dut._log.info(f"gap {gap}: TRACE {got:08x}, {fits[0][0]} cycles before the pulse and {fits[0][1]} after")
    assert signatures[0] == signatures[2] != signatures[1]


@cocotb.test()
async def test_dp_stop(dut):
    """While a script runs the host's writes do nothing but set LOST; STOP works, and the units are free again."""
    h = await start(dut)
    img = Image(N)
    img.label("for ever")
    img.pause(1000)
    img.jump("for ever")
    await go(h, img, wait=False)
    await h.write_reg(isa.REG_TRIG_DELAY, 0x123)
    await h.push32([1, 2])
    await h.xfer(host.buf_write(100, [0xDEAD]))
    assert await h.read_reg(isa.REG_DP_STATUS) == isa.DP_SCRIPT | isa.DP_LOST
    assert await h.read_reg(isa.REG_TRIG_DELAY) == 0 and await h.read_reg(isa.REG_FLEVEL) == 0
    await h.write_reg(isa.REG_SCRIPT_CTRL, isa.SCRIPT_STOP)
    assert await h.read_reg(isa.REG_DP_STATUS) == isa.DP_LOST
    await h.write_reg(isa.REG_DP_STATUS, isa.DP_LOST)
    await h.write_reg(isa.REG_TRIG_DELAY, 0x123)
    assert await h.read_reg(isa.REG_DP_STATUS) == 0 and await h.read_reg(isa.REG_TRIG_DELAY) == 0x123


@cocotb.test()
async def test_dp_the_host_cannot_pop_from_drain(dut):
    """No script runs, and the host pops from the lane DRAIN works on: the pop does nothing but set LOST, and
    DRAIN still gets every word."""
    h = await start(dut)
    for frame in host.load_frames(ECHO):
        await h.xfer(frame)
    await h.start()
    await h.push32([1, 2, 3])
    await h.write_reg(isa.REG_DRAIN_AREA, isa.area(0, 8), isa.drain_ctrl(lane=0, store=1))    # takes the three
    await h.pop(1)
    assert await h.read_reg(isa.REG_DP_STATUS) == isa.DP_DRAIN | isa.DP_LOST
    assert await h.read_reg(isa.REG_FDEBUG) & 0xF00 == 0, "an empty FIFO, but the pop did not count as RXUNDER"
    await h.write_reg(isa.REG_DP_STATUS, isa.DP_LOST)
    await h.push32([4, 5, 6, 7])
    await h.push32([8])
    assert await read(h, 0, 8) == [1, 2, 3, 4, 5, 6, 7, 8]
    assert await h.read_reg(isa.REG_DP_STATUS) == 0


@cocotb.test()
async def test_dp_the_host_reads_while_a_script_runs(dut):
    """H5: at SCK = clk/8, the fastest clock for reading, registers and words of BUF are right while a script keeps
    the registers and BUF as busy as it can."""
    h = await start(dut)
    img = Image(N)
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("sink"))
    img.label("again")
    img.store(isa.REG_SCRIPT_CTRL, 8)
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("sink"))
    img.jump("again")
    img.data("sink", 8)
    img.data("there", [0x12345678, 0x9ABCDEF0, 0])
    await go(h, img, wait=False)
    for _ in range(12):
        reply = await shift(h, host.read_regs(isa.REG_DP_INFO, 1), half=4)
        assert int("".join(reply[2:]), 2) == N, reply
        assert await read(h, img.address("there"), 2, half=4) == [0x12345678, 0x9ABCDEF0]
    assert await h.read_reg(isa.REG_DP_STATUS) == isa.DP_SCRIPT


# ------------------------------------------------------------- the experiment
DELAYS = (40, 1000, 1960)              # cycles from the 10h cycle to the cut: 40, then 960 more each round
ROWS = (8, 10, 12)                     # even pages: a cut in an odd one also hurts the page before


async def noise(h, rng, nand):
    """A host that never stops talking, at the fastest SPI clock, until the last cut: writes, pushes, pops,
    reads, BUF frames, GO, and frames cut short on any bit. Returns how many frames it sent."""
    sent = 0
    while len(nand.cuts) < len(DELAYS):
        assert sent < 1000, "the script does not cut the power three times"
        lane, reg = rng.randrange(4), rng.choice([0, 2, 12, 13, 18, 50, 54, 0x85, 0xB4, 0xB5, 0xB8, 0xBE, 0xBF])
        frame = rng.choice([host.write_regs(reg, rng.getrandbits(32)), host.push32([rng.getrandbits(32)], lane),
                            host.pop32(1, lane), host.read_regs(rng.randrange(256), 1), host.force(0xE001, lane),
                            host.buf_write(rng.randrange(N), [rng.getrandbits(32)]), host.buf_read(rng.randrange(N), 2),
                            host.write_imem([0], rng.randrange(32)), host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO)])
        cut_short = rng.random() < 0.2
        await shift(h, frame, bits=rng.randrange(1, 8 * len(frame)) if cut_short else None, half=2)
        sent += 1
    return sent


async def run_experiment(dut, noisy=False):
    h = await start(dut)
    nand = onfi.Nand()
    NandOnChip(dut, nand, h.set_ui).start()
    data = random.Random(7).randbytes(nand.geo.page_size)
    img = powercut.image(ONFI, nand.geo, data, ROWS, DELAYS, power_up=nand.busy.tPOR // CLK_NS + 40, words=N)
    await go(h, img, wait=False)
    frames = await noise(h, random.Random(9), nand) if noisy else 0
    status = await finish(h)
    out = await results(h, img, "results", powercut.RESULTS * len(DELAYS))
    return h, nand, data, img, status, out, await h.read_reg(isa.REG_TRACE), frames


@cocotb.test()
async def test_dp_power_cut_experiment(dut):
    """One image, no host: program a page, cut the power on cycle k, power up, read back, count, next k."""
    h, nand, data, img, status, out, trace, _ = await run_experiment(dut)
    dut._log.info(f"the image has {len(img.build())} words; TRACE {trace:08x}")
    assert nand.violations == [], [(v.t, v.name, v.detail) for v in nand.violations]
    assert [c.since_confirm for c in nand.cuts] == [(d + 5) * CLK_NS for d in DELAYS]
    for r, cut in enumerate(nand.cuts):
        assert (cut.op, cut.block, cut.page) == ("program", *divmod(ROWS[r], nand.geo.pages_per_block))
        want = powercut.expected_counts(nand.mem[(cut.block, cut.page)], data)
        assert out[4 * r] == want, (r, hex(out[4 * r]), hex(want))
        assert out[4 * r + 3] == isa.DP_SCRIPT | (isa.DP_ERRORS if want else 0)
        dut._log.info(f"cut {DELAYS[r]} cycles after 10h ({cut.progress:.3f} of tPROG): {want & 0xFFFF} bits not "
                      f"yet programmed, {want >> 16} wrong the other way")
    assert out[0] > out[4] > out[8] > 0
    assert status == isa.DP_ERRORS and await h.read_reg(isa.REG_IRQ) == 1 << 6


@cocotb.test()
async def test_dp_a_page_as_large_as_buf(dut):
    """The same experiment with a page of 4,096 bytes, which FEED and CHECK generate at both ends: one cut."""
    h = await start(dut)
    seed, size = 0x2026_1225, 4096
    nand = onfi.Nand(geometry=onfi.Geometry(page_size=size, spare_size=0))
    NandOnChip(dut, nand, h.set_ui).start()
    img = powercut.image(ONFI, nand.geo, size, (8,), (1000,), power_up=nand.busy.tPOR // CLK_NS + 40, words=N, seed=seed)
    await go(h, img)
    count, first, *_ = await results(h, img, "results", powercut.RESULTS)
    kept, data = nand.mem[(2, 0)], powercut.generated_page(seed, size)
    assert nand.violations == [] and len(nand.cuts) == 1
    assert count == powercut.expected_counts(kept, data) > 1000
    wrong = next(k for k in range(size) if kept[k] != data[k])
    assert first >> 8 == (size // 4 - wrong // 4) << 8 | wrong % 4
    dut._log.info(f"the image has {len(img.build())} words, the page {size // 4}: {count & 0xFFFF} bits not yet programmed")


@cocotb.test()
async def test_dp_the_host_cannot_change_a_cycle(dut):
    """The same image, once in silence and once with a host that never stops sending: the same results and the
    same TRACE, so the same pins on every cycle."""
    _, _, _, _, status, quiet, trace, _ = await run_experiment(dut)
    _, nand, _, _, status_noisy, noisy, trace_noisy, frames = await run_experiment(dut, noisy=True)
    dut._log.info(f"{frames} frames during the run; TRACE {trace:08x} and {trace_noisy:08x}")
    assert frames > 30 and nand.violations == []
    assert status_noisy == status | isa.DP_LOST
    assert noisy == quiet, "and that has DP_STATUS in it: a script reads LOST as 0"
    assert trace_noisy == trace


# ------------------------------------------------------------- units that never wait
SHOW = asm.assemble_one(".program show\n.wrap_target\n out pins, 32\n.wrap\n")
ZEROS = asm.assemble_one(".program zeros\n.wrap_target\n in null, 32\n.wrap\n")
ROUNDS = 440


async def run_busy_units(dut, frames=()):
    """A loop in which FEED, DRAIN and SCRIPT work one after the other, so that a cycle lost anywhere is lost for
    good. The host sends `frames` meanwhile. Returns the cycles that a round takes, seen on uio[0], whether the
    loop still ran when the last frame was over, and what the run left: DP_STATUS, three words of BUF, TRACE."""
    h = await start(dut)
    img = Image(N)
    img.frames(host.load_frames(SHOW, 0, shiftctrl=isa.shiftctrl(autopull=1), pinctrl=isa.pinctrl(out_count=8)))
    img.frames(host.load_frames(ZEROS, 1, shiftctrl=isa.shiftctrl(autopush=1), offset=1))
    img.write(isa.REG_CTRL, isa.ctrl(enable=0b11, clkdiv_restart=0b11))
    img.label("again")
    img.feed(0, "words", 2, flag=0)
    img.wait(0)
    img.drain(1, 2, "zeros", store=1, check=1, flag=0)
    img.wait(0)
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("trace"))
    img.store(isa.REG_TRACE, 2)
    img.add("n", 1)
    img.load("n", isa.REG_TRIG_DELAY)
    img.djnz("rounds", "again")
    img.end()
    img.data("words", [1, 0])
    img.data("zeros", 2)
    img.data("trace", 2)
    img.data("n", 1)
    img.data("rounds", [ROUNDS])
    await go(h, img, wait=False)
    rises, was_high = [], 0
    for cycle in range(500):
        await FallingEdge(dut.clk)
        high = int(dut.uio_out.value[0])
        if high and not was_high:
            rises.append(cycle)
        was_high = high
    for frame in frames:
        await shift(h, frame, half=2)
    busy = await h.read_reg(isa.REG_SCRIPT_CTRL) & isa.SCRIPT_RUN
    left = await finish(h), *await results(h, img, "trace", 3), await h.read_reg(isa.REG_TRACE)
    return {b - a for a, b in zip(rises, rises[1:])}, busy, left


@cocotb.test()
async def test_dp_the_host_cannot_delay_a_busy_unit(dut):
    """The experiment above waits most of the time: the host hardly ever wants something on the same cycle as a
    unit. Here it does so on every cycle there is. The loop takes an odd number of cycles, 103, and a word on the
    fastest SPI clock takes 128. So 103 words, one after the other, come on 103 different cycles of the loop."""
    periods, _, quiet = await run_busy_units(dut)
    (period,) = periods
    assert period % 2 == 1, "a word every 128 cycles does not come to every cycle of the loop"
    _, busy, noisy = await run_busy_units(dut, [
        host.buf_read(0, period), host.buf_write(0, [0xFFFFFFFF] * period), host.pop32(period, 1), host.push8(bytes(period), 0)])
    dut._log.info(f"{period} cycles for a round; TRACE {quiet[-1]:08x} and {noisy[-1]:08x}")
    assert busy, "the loop ended before the last frame"
    assert (quiet[0], noisy[0]) == (0, isa.DP_LOST)
    assert noisy[1:] == quiet[1:]


@cocotb.test()
async def test_dp_a_unit_started_again(dut):
    """A write to FEED_CTRL or DRAIN_CTRL alone starts a unit again while it is at work. It goes on with the word that it was at, and
    reads it from BUF once, not twice. The pause before that write grows by a cycle in each round, for longer than a word takes. With
    SNIFF, as SCRIPT reads BUF, too: when a word takes 4 or 8 cycles, its own reads keep that write away from the cycle that matters.
    The Python model runs the same image, and TRACE counts the cycles, too."""
    img = Image(N)
    img.frames(host.load_frames(SHOW, 0, shiftctrl=isa.shiftctrl(autopull=1), pinctrl=isa.pinctrl(out_count=8)))
    img.frames(host.load_frames(ZEROS, 1, shiftctrl=isa.shiftctrl(autopush=1), offset=1))
    img.write(isa.REG_CTRL, isa.ctrl(enable=0b11, clkdiv_restart=0b11))
    img.write(isa.REG_SNIFF_POLY, 0x04C11DB7)
    img.label("again")
    img.feed(0, "words", 4, sniff=1)                             # 12 cycles for a word: 4 for BUF and the push, 8 for SNIFF
    img.label("pause FEED")
    img.pause(1)
    img.write(isa.REG_FEED_CTRL, isa.feed_ctrl(0, sniff=1, flag=0))
    img.wait(0, limit=1000)
    img.drain(1, 4, "words", check=1, sniff=1)                   # 16: 8 for BUF, CHECK and the pop, 8 for SNIFF
    img.label("pause DRAIN")
    img.pause(1)
    img.write(isa.REG_DRAIN_CTRL, isa.drain_ctrl(1, check=1, sniff=1, flag=0))
    img.wait(0, limit=1000)
    img.add(("pause FEED", 1), 1)
    img.add(("pause DRAIN", 1), 1)
    img.djnz("rounds", "again")
    img.end()
    img.data("words", [1, 2, 4, 8])
    img.data("rounds", [18])
    model = Chip(LANES, N)
    model.load(img.build())
    cycles = model.run()
    h = await start(dut)
    assert await go(h, img) == model.dp.read(isa.REG_DP_STATUS) == isa.DP_ERRORS
    for reg in (isa.REG_SNIFF_DATA, isa.REG_CHECK_COUNT, isa.REG_TRACE):
        assert await h.read_reg(reg) == model.dp.read(reg), f"register {reg:#x}"
    dut._log.info(f"{cycles} clock cycles, TRACE {model.dp.trace:08x}")
