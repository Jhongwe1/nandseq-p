# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The power-cut experiment as an image (v2 draft, docs/isa.md 14.4): program a NAND page, cut its power on a
chosen clock cycle, power up, read the page back, count the wrong bits, go on to the next page and the next cut.

The chip runs programs/onfi.pio on lane 0 and does all of it by itself after GO. The tests run the same image
on the Python model (sw/tests/test_dataplane.py), on the RTL and on the gate-level netlist (test/test_dp.py).
"""
from . import asm, host, isa, onfi
from .script import Image

WE_PIN, CLE_PIN, CUT = 10, 8, 6        # the match unit watches WE# and CLE; the trigger's pin is uo_out[6]
LANE = dict(clkdiv=1, shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1, autopush=1),
            pinctrl=isa.pinctrl(sideset_count=2, set_count=2, out_count=10, in_base=0, sideset_base=10, set_base=12,
                                out_base=0))
# Forced after loading: deselect while WE# and RE# are still low from reset, raise them, select with
# WP# high; then Y = the busy budget, from the word pushed first.
INIT = asm.assemble_one(".program f\n.pio_version 1\n.side_set 2\nset pins, 1 side 0\nnop side 3\n"
                        "set pins, 2 side 3\npull block side 3\nout y, 32 side 3\n").words
RESULTS = 4                            # words for each round: CHECK_COUNT, CHECK_FIRST, TRACE, DP_STATUS
# What the experiment of the tests has everywhere, in the model, on the RTL and on a netlist: how many clock
# cycles its script runs, and TRACE at the end.
CYCLES, TRACE = 10474, 0x07B297E9


def generated_page(seed, size):
    """A page of the generator's words, as FEED sends them and CHECK expects them."""
    out = b""
    while len(out) < size:
        out, seed = out + seed.to_bytes(4, "little"), isa.xorshift32(seed)
    return out


def image(program, geo, data, rows, delays, power_up, width=400, words=1024, seed=None):
    """`program` is programs/onfi.pio, assembled. Round r programs the page at row address rows[r] with `data` and
    cuts the power delays[r] cycles after the 10h cycle, for `width` cycles; `power_up` is how many cycles the
    device then needs. Rows and delays are arithmetic sequences: the script adds the same step every round.

    With a `seed` the page is generated_page(seed, data): the generators of FEED and DRAIN make its words, none is
    in BUF, and `data` is the size in bytes. So a page can be larger than BUF."""
    size = len(data) if seed is None else data
    w, n = onfi.ProgramWords(program), size // 4
    row_step, delay_step = (s[1] - s[0] if len(s) > 1 else 0 for s in (rows, delays))
    assert list(rows) == [rows[0] + r * row_step for r in range(len(delays))] and rows[-1] < 256
    assert list(delays) == [delays[0] + r * delay_step for r in range(len(delays))]
    img = Image(words)
    img.frames(host.load_frames(program, **LANE))
    img.write(isa.REG_NSCTRL, 1)
    img.write(isa.reg_txf(0), 1 << 24)                             # the lane's busy budget
    img.frames([host.force(word) for word in INIT])
    img.write(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=7, strobe=WE_PIN, qual=CLE_PIN, qual_level=1,
                                                 pattern=onfi.CMD_PROG2))
    img.write(isa.REG_TRIG_WIDTH, width)
    img.write(isa.REG_SCRIPT_RP, lambda: img.address("results"))
    img.write(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))

    limit = 20_000 + 40 * n

    def step(what, count, rx=4, **drain):                          # words to the lane, and what it sends back
        img.drain(0, rx, flag=0, **drain)
        img.feed(0, what, count)
        img.wait(0, limit)

    step("reset", 1)
    img.label("round")
    img.load("delay", isa.REG_TRIG_DELAY)
    img.write(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=7, pin=CUT))
    if seed is None:
        step("program", 8 + n)                                     # ends when the power goes: R/B# rises
    else:
        img.drain(0, 4, flag=0)
        for what, count, gen in (("program", 7, 0), (seed, n, 1)):
            img.feed(0, what, count, gen=gen, flag=1)
            img.wait(1, limit)
        img.feed(0, "confirm", 1)
        img.wait(0, limit)
    img.pause(width + power_up)
    step("reset", 1)
    step("read", 7)
    step("dout", 1, rx=n, check=1, clear=1, **(dict(place="data") if seed is None else dict(seed=seed)))
    img.store(isa.REG_CHECK_COUNT, RESULTS)
    img.add("delay", delay_step)
    img.add(("program", 3), row_step << 5)                         # the row address is in bits 12:5
    img.add(("read", 3), row_step << 5)
    img.djnz("rounds", "round")
    img.end(flags=1 << 6)

    address = [w.addr(0), w.addr(0)] + [w.addr(a) for a in w.row(geo, *divmod(rows[0], geo.pages_per_block))]
    head, *page = w.din(bytes(size) if seed is not None else data)
    img.data("program", [w.cmd(onfi.CMD_PROG), *address, head])
    img.data("data", page if seed is None else [])
    img.data("confirm", [w.cmd(onfi.CMD_PROG2, busy=True)])        # FEED runs on through all three
    img.data("read", [w.cmd(onfi.CMD_READ), *address, w.cmd(onfi.CMD_READ2, busy=True)])
    img.data("reset", [w.cmd(onfi.CMD_RESET, busy=True)])
    img.data("dout", [w.dout(size)])
    img.data("delay", [delays[0]])
    img.data("rounds", [len(delays)])
    img.data("results", RESULTS * len(delays))
    return img


def expected_counts(torn, data):
    """CHECK_COUNT for what the device kept: bits that should be 0 and read 1, and the other way round."""
    up = sum((g & ~w).bit_count() for g, w in zip(torn, data))
    down = sum((w & ~g).bit_count() for g, w in zip(torn, data))
    return down << 16 | up
