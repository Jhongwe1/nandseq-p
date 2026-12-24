# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The data plane (v2 draft, docs/isa.md 14) through the pins of the whole chip: SCRIPT, FEED, DRAIN, CHECK,
SNIFF, TRACE. Each test writes one image into BUF, says GO, and reads the results: what a user does.

The last tests put them together: one image programs a NAND page, cuts the power on a chosen clock cycle,
brings it back, reads the page, counts the wrong bits and goes on to the next cut, without the host; and the
same image takes the same cycles while the host sends whatever it likes.
"""
import random
import zlib

import cocotb
from cocotb.triggers import FallingEdge

from build import BUF_WORDS as N
from nand_model import NandOnChip
from test import CLK_NS, start
from test_buf import read, shift
from test_onfi import CLE_PIN, INIT, LANE, ONFI, PCUT, WE_PIN, W
from nandseq import asm, host, isa, onfi
from nandseq.script import Image

ECHO = asm.assemble_one(".program echo\n.wrap_target\n pull block\n mov isr, osr\n push block\n.wrap\n")


async def go(h, img, wait=True):
    await h.xfer(host.buf_write(0, img.build()))
    await h.write_reg(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO | img.address("start") if "start" in img.at else isa.SCRIPT_GO)
    return await finish(h) if wait else None


async def finish(h):
    while await h.read_reg(isa.REG_SCRIPT_CTRL) & isa.SCRIPT_RUN:
        pass
    return await h.read_reg(isa.REG_DP_STATUS)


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
    # a word that is no command stops the script and says so; writing the bits clears them
    await h.xfer(host.buf_write(0, [0x9ABCDEF0, 0]))
    await h.write_reg(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO)
    assert await finish(h) == isa.DP_BAD, "GO cleared TIMEOUT"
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


# ------------------------------------------------------------- the experiment
DELAYS = (40, 1000, 1960)              # cycles from the 10h cycle to the cut: 40, then 960 more each round
WIDTH, ROWS = 400, (8, 10, 12)          # even pages: a cut in an odd one also hurts the page before


def experiment(geo, busy, data):
    """The image: program the page at row address ROWS[r] and cut the power DELAYS[r] cycles after the 10h cycle,
    for three rounds r. Its results are four words for each round: CHECK_COUNT, CHECK_FIRST, TRACE, DP_STATUS."""
    img = Image(N)
    words = len(data) // 4
    img.frames(host.load_frames(ONFI, **LANE))
    img.write(isa.REG_NSCTRL, 1)
    img.write(isa.reg_txf(0), 1 << 24)                             # the lane's busy budget
    img.frames([host.force(w) for w in INIT])
    img.write(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=7, strobe=WE_PIN, qual=CLE_PIN, qual_level=1,
                                                 pattern=onfi.CMD_PROG2))
    img.write(isa.REG_TRIG_WIDTH, WIDTH)
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("out"))
    img.write(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))

    def step(words, count, rx=4, **drain):                         # words to the lane, and what it sends back
        img.drain(0, rx, flag=0, **drain)
        img.feed(0, words, count)
        img.wait(0, limit=20_000)

    step("reset", 1)
    img.label("round")
    img.load("delay", isa.REG_TRIG_DELAY)
    img.write(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=7, pin=PCUT))
    step("program", 8 + words)                                     # ends when the power goes: R/B# rises
    img.pause(WIDTH + busy.tPOR // CLK_NS + 40)
    step("reset", 1)
    step("read", 7)
    step("dout", 1, rx=words, place="data", check=1, clear=1)
    img.store(isa.REG_CHECK_COUNT, 4)
    img.add("delay", DELAYS[1] - DELAYS[0])
    img.add(("program", 3), (ROWS[1] - ROWS[0]) << 5)              # the row address is in bits 12:5
    img.add(("read", 3), (ROWS[1] - ROWS[0]) << 5)
    img.djnz("rounds", "round")
    img.end(flags=1 << 6)

    address = [W.addr(0), W.addr(0)] + [W.addr(a) for a in W.row(geo, *divmod(ROWS[0], geo.pages_per_block))]
    head, *page = W.din(data)
    img.data("program", [W.cmd(onfi.CMD_PROG), *address, head])
    img.data("data", page)
    img.data("confirm", [W.cmd(onfi.CMD_PROG2, busy=True)])        # FEED runs on through all three
    img.data("read", [W.cmd(onfi.CMD_READ), *address, W.cmd(onfi.CMD_READ2, busy=True)])
    img.data("reset", [W.cmd(onfi.CMD_RESET, busy=True)])
    img.data("dout", [W.dout(len(data))])
    img.data("delay", [DELAYS[0]])
    img.data("rounds", [len(DELAYS)])
    img.data("out", 4 * len(DELAYS))
    return img


async def noise(h, rng, nand):
    """A host that never stops talking, at the fastest SPI clock, until the last cut: writes, pushes, pops,
    reads, BUF frames, GO, and frames cut short on any bit. Returns how many frames it sent."""
    sent = 0
    while len(nand.cuts) < len(DELAYS):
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
    img = experiment(nand.geo, nand.busy, data)
    await go(h, img, wait=False)
    frames = await noise(h, random.Random(9), nand) if noisy else 0
    status = await finish(h)
    out = await results(h, img, "out", 4 * len(DELAYS))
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
        torn = nand.mem[(cut.block, cut.page)]
        up = sum((g & ~w).bit_count() for g, w in zip(torn, data))
        down = sum((w & ~g).bit_count() for g, w in zip(torn, data))
        assert out[4 * r] == down << 16 | up, (r, hex(out[4 * r]), up, down)
        assert out[4 * r + 3] == isa.DP_SCRIPT | (isa.DP_ERRORS if up + down else 0)
        dut._log.info(f"cut {DELAYS[r]} cycles after 10h ({cut.progress:.3f} of tPROG): {up} bits not yet "
                      f"programmed, {down} wrong the other way")
    assert out[0] > out[4] > out[8] > 0
    assert status == isa.DP_ERRORS and await h.read_reg(isa.REG_IRQ) == 1 << 6


@cocotb.test()
async def test_dp_the_host_cannot_change_a_cycle(dut):
    """The same image, once in silence and once with a host that never stops sending: the same results and the
    same TRACE, so the same pins on every cycle."""
    _, _, _, _, status, quiet, trace, _ = await run_experiment(dut)
    _, nand, _, _, status_noisy, noisy, trace_noisy, frames = await run_experiment(dut, noisy=True)
    dut._log.info(f"{frames} frames during the run; TRACE {trace:08x} and {trace_noisy:08x}")
    assert frames > 30 and nand.violations == []
    assert status_noisy == status | isa.DP_LOST
    # DP_STATUS in the results has LOST as well: the host did try
    assert [w & ~isa.DP_LOST if i % 4 == 3 else w for i, w in enumerate(noisy)] == quiet
    assert trace_noisy == trace
