# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Random images and random hosts for the lockstep test of the data plane (test/dp).

An image sets its lanes up like a real one, mostly with a program that moves data, and then does anything the
commands of docs/isa.md 14.4 allow, in any order: transfers in every mode, also while others are at work, loops,
jumps, writes to registers of the core, now and then a word that is no command. Everything comes from one seed.
"""
import random

from . import asm, host, isa, randprog, script

ECHO = ".program echo\n.wrap_target\n pull block [{a}]\n mov isr, {op}osr\n push block [{b}]\n.wrap\n"
STREAM = ".program stream\n.wrap_target\n out pins, 8 [{a}]\n in pins, 8 [{b}]\n.wrap\n"
DRIVE = asm.assemble_one(".program d\n.pio_version 1\n mov pindirs, ~null\n").words[0]      # uio are outputs
DP_REGS = range(isa.REG_DP_INFO, isa.REG_DP_STATUS + 1)


def value(r):
    return r.choice([r.getrandbits(32), r.getrandbits(32), r.getrandbits(8), 0, 0xFFFFFFFF, 1 << r.randrange(32)])


def small(r, most=12):
    return r.choice([0, 1, 1, 2, r.randint(1, most), r.randint(1, most)])


def lane_setup(r, lanes):
    """Register writes that load a program and start the lanes."""
    kind = r.random()
    if kind < 0.35:
        return list(_simple(r, lanes, ECHO, dict(autopush=0, autopull=0)))
    if kind < 0.65:
        return list(_simple(r, lanes, STREAM, dict(autopush=1, autopull=1)))
    return [e[1:] for e in randprog.Scenario(r.getrandbits(32), lanes=lanes).setup()]


def _simple(r, lanes, text, shift):
    prog = asm.assemble_one(text.format(a=r.choice([0, 0, 0, 1, 3]), b=r.choice([0, 0, 0, 1, 2]), op=r.choice(["", "", "!", "::"])))
    for a, w in enumerate(prog.words):
        yield isa.REG_INSTR_MEM0 + a, w
    for k in range(lanes):
        yield isa.reg_sm(k, isa.SM_CLKDIV), isa.clkdiv(r.choice([1, 1, 1, 2, 3]))
        yield isa.reg_sm(k, isa.SM_EXECCTRL), prog.default_registers()["execctrl"]
        yield isa.reg_sm(k, isa.SM_SHIFTCTRL), isa.shiftctrl(out_shiftdir=1, in_shiftdir=1, **shift)
        yield isa.reg_sm(k, isa.SM_PINCTRL), isa.pinctrl(out_count=8, set_count=0, in_base=0, out_base=0)
    if r.random() < 0.7:
        yield isa.reg_sm(0, isa.SM_INSTR), DRIVE
    yield isa.REG_CTRL, isa.ctrl(enable=(1 << lanes) - 1 if r.random() < 0.8 else r.randrange(1 << lanes), clkdiv_restart=15)


def feed_ctrl(r):
    return isa.feed_ctrl(lane=r.choice([0, 0, r.randrange(4)]), gen=r.random() < 0.4, sniff=r.random() < 0.3,
                         flag=r.randrange(8) if r.random() < 0.7 else None)


def drain_ctrl(r):
    return isa.drain_ctrl(lane=r.choice([0, 0, r.randrange(4)]), store=r.random() < 0.5, check=r.random() < 0.5,
                          gen=r.random() < 0.5, inv=r.random() < 0.2, clear=r.random() < 0.3, sniff=r.random() < 0.4,
                          flag=r.randrange(8) if r.random() < 0.7 else None)


def dp_writes(r, area):
    """(first register, values): something a script or a host does with the data plane."""
    kind = r.randrange(12)
    if kind < 3:
        w = [isa.area(area(), small(r)), feed_ctrl(r)]
        return (isa.REG_FEED_DATA, [value(r)] + w) if r.random() < 0.4 else (isa.REG_FEED_AREA, w)
    if kind < 6:
        w = [isa.area(area(), small(r)), drain_ctrl(r)]
        return (isa.REG_DRAIN_DATA, [value(r)] + w) if r.random() < 0.4 else (isa.REG_DRAIN_AREA, w)
    if kind == 6:
        return isa.REG_SNIFF_CTRL, [r.getrandbits(2), value(r), value(r)][:r.randint(1, 3)]
    if kind == 7:
        return isa.REG_SCRIPT_RP, [area()]
    if kind == 8:
        return r.choice([isa.REG_CHECK_COUNT, isa.REG_TRACE]), [value(r)]
    if kind == 9:
        return isa.REG_DP_STATUS, [r.getrandbits(12)]
    if kind == 10:
        return r.choice([isa.REG_FEED_CTRL, isa.REG_DRAIN_CTRL]), [r.getrandbits(14)]      # with what is left there
    return r.choice(list(DP_REGS)), [value(r) & ~isa.SCRIPT_GO]


KINDS = dict(trip=7, dp=8, blink=3, push=2, pack=1, irq=1, core=1, store=3, wait=3, pause=1, load=1, add=2, djnz=2,
             jump=4, go=0.5, raw=0.4)


def random_image(r, words, lanes):
    """All words of BUF. The script starts at 0; `lanes` is how many the chip has."""
    img = script.Image(words)
    if r.random() < 0.9:
        for reg, v in lane_setup(r, lanes):
            img.write(reg, v)
    names = [f"c{k}" for k in range(r.randint(6, 50))]

    def var():
        return "vars", r.randrange(8)

    def limit():
        return r.choice([1, 2, r.randint(1, 30), r.randint(1, 30), r.randint(30, 300)])

    def area():
        x = r.random()
        return img.address(("source" if x < 0.45 else "sink", r.randrange(24))) if x < 0.95 else r.randrange(1024)

    def trip():
        """What real images are made of: words to a lane and words back, mostly as many, and a WAIT for both."""
        lane, n, flag, seed = r.choice([0, 0, 0, r.randrange(lanes)]), r.randint(1, 24), r.randrange(8), value(r)
        keep = ~3 & ~(15 << 8)
        if r.random() < 0.4:
            img.write(isa.REG_SNIFF_CTRL, r.getrandbits(2), value(r), value(r))
        img.write(isa.REG_DRAIN_DATA, seed, lambda: isa.area(area(), n),
                  drain_ctrl(r) & keep | isa.drain_ctrl(lane, check=r.random() < 0.3, flag=flag))
        img.write(isa.REG_FEED_DATA, r.choice([seed, value(r)]), lambda: isa.area(area(), r.choice([n, n, n, small(r)])),
                  feed_ctrl(r) & keep | isa.feed_ctrl(lane, flag=r.choice([None, r.randrange(8)])))
        if r.random() < 0.3:                                           # again, while they are at work
            img.pause(r.randint(1, 30))
            img.write(*r.choice([(isa.REG_FEED_CTRL, feed_ctrl(r)), (isa.REG_DRAIN_CTRL, drain_ctrl(r))]))
        if r.random() < 0.5:                                           # else the script goes on beside them
            img.wait(flag, r.choice([600, 600, limit()]))

    for name in names:
        img.label(name)
        kind = r.choices(list(KINDS), weights=list(KINDS.values()))[0]
        if kind == "trip":
            trip()
        elif kind == "dp":
            reg, values = dp_writes(r, lambda: 0)
            # the areas are known when the image is complete: they come in then
            places = (isa.REG_FEED_AREA, isa.REG_DRAIN_AREA, isa.REG_SCRIPT_RP)
            img.write(reg, *((lambda v=v: v | area()) if reg + k in places else v for k, v in enumerate(values)))
        elif kind == "blink":                                          # flags of DRAIN while FEED is busy
            if r.random() < 0.5:
                img.write(isa.REG_FEED_DATA, value(r), isa.area(0, r.randint(20, 300)), isa.feed_ctrl(gen=1))
            for _ in range(r.randint(1, 4)):
                img.write(isa.REG_DRAIN_AREA, isa.area(0, r.randrange(3)), isa.drain_ctrl(flag=r.randrange(8)))
        elif kind == "push":                                           # mostly one word each, sometimes two values in one
            n, pack, same = r.randint(1, 6), r.random() < 0.4, r.random() < 0.8
            img.code += [script.WRITE << 28 | same << 27 | pack << 26 | n << 18 | isa.reg_txf(r.choice([0, r.randrange(4)])) << 10,
                         *(value(r) for _ in range((n + 1) // 2 if pack else n))]
        elif kind == "pack":
            img.write_packed(r.choice([isa.REG_INSTR_MEM0 + r.randrange(32), isa.REG_FEED_DATA, isa.REG_DRAIN_CTRL,
                                       isa.REG_DRAIN_CTRL]), [r.getrandbits(16) for _ in range(r.randint(1, 12))])
        elif kind == "irq":
            img.write(r.choice([isa.REG_IRQ, isa.REG_IRQ_FORCE]), r.getrandbits(8))
        elif kind == "core":
            img.write(r.choice([isa.REG_CTRL, isa.REG_FDEBUG, isa.reg_sm(0, isa.SM_INSTR), r.randrange(256)]),
                      r.choice([0xFFF, 0xF0F, value(r)]))
        elif kind == "store":
            img.store(r.choice([*DP_REGS, isa.REG_CHECK_COUNT, isa.REG_DP_STATUS, r.randrange(256)]), r.randint(1, 6))
        elif kind == "wait":
            img.wait(r.randrange(8), limit(), clear=r.random() < 0.6)
        elif kind == "pause":
            img.code += [script.WAIT << 28 | 1 << 14 | r.getrandbits(1) << 13 | r.randrange(8) << 10, r.choice([0, 1, limit()])]
        elif kind == "load":
            img.load(var(), r.choice([isa.reg_txf(0), isa.REG_FEED_DATA, isa.REG_IRQ_FORCE, isa.REG_TRIG_DELAY]))
        elif kind == "add":
            # a variable, or the word that the script fetches next
            img.add(var() if r.random() < 0.6 else (name, 1), r.choice([1, -1, r.randrange(-1 << 17, 1 << 17)]))
        elif kind == "djnz":
            img.djnz(("loops", r.randrange(8)), r.choice(names))
        elif kind == "jump":                                           # forward, mostly: a jump back may never end
            k = names.index(name)
            target, cond = r.choice(names[k:] if r.random() < 0.8 else names), r.randrange(8)
            img.code.append(lambda target=target, cond=cond: script.JUMP << 28 | img.address(target) << 10 | cond)
        elif kind == "go":                                             # does nothing: a script runs
            img.write(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO | r.getrandbits(10))
        else:
            img.code.append(r.getrandbits(32))
    img.end(flags=r.getrandbits(8))
    img.data("vars", [value(r) for _ in range(8)])
    img.data("loops", [r.choice([1, 2, 3, 5]) for _ in range(8)])
    img.data("source", [value(r) for _ in range(48)])
    img.data("sink", [value(r) for _ in range(48)])
    out = img.build()
    return out + [value(r) for _ in range(words - len(out))]


# ------------------------------------------------------------------ the host
def random_frame(r, words, running):
    """One SPI frame of a host that does what it likes. `running`: a script runs at the moment."""
    lane = r.choice([0, 0, r.randrange(4)])
    if r.random() < (0.05 if running else 0.35):
        return host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO | r.choice([0, 0, 0, r.randrange(256)]))
    kind = r.choices(["stop", "dp", "push", "pop", "read", "write", "buf_read", "buf_write", "force", "push8"],
                     weights=[2 if running else 0.5, 9, 3, 6, 5, 1, 7, 4, 0.7, 0.7])[0]
    if kind == "stop":
        return host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_STOP | r.getrandbits(32) & (isa.SCRIPT_GO | 0xFC0003FF))
    if kind == "dp":
        reg, values = dp_writes(r, lambda: r.randrange(words))
        if r.random() < 0.4:                                           # both units, on lane 0, for a long time
            count, seed = isa.area(r.randrange(words), r.randint(50, 2000)), value(r)
            reg, values = isa.REG_FEED_DATA, [seed, count, isa.feed_ctrl(gen=1), seed, count, isa.drain_ctrl(gen=1, check=1)]
        return host.write_regs(reg, *values)
    if kind == "push":
        return host.push32([value(r) for _ in range(r.randint(1, 4))], lane)
    if kind == "pop":
        return host.pop32(r.randint(1, 3), lane)
    if kind == "read":
        return host.read_regs(r.choice([*DP_REGS, *DP_REGS, r.randrange(256)]), r.randint(1, 3))
    if kind == "write":
        return host.write_regs(r.choice([isa.REG_IRQ, isa.REG_IRQ_FORCE, isa.REG_CTRL, r.randrange(256)]), value(r))
    if kind == "buf_read":
        return host.buf_read(r.randrange(1 << 16), r.randint(0, 3))
    if kind == "buf_write":
        return host.buf_write(r.randrange(1 << 16), [value(r) for _ in range(r.randint(1, 3))])
    if kind == "force":
        return host.force(randprog.random_instruction(r, 32), lane)
    return host.push8(r.randbytes(3), lane)


def spi_pins(r, next_frame):
    """SCK, MOSI and CS_N as bits 0 to 2 of ui_in, one value for each clock cycle, for ever. The clock is at most
    clk / 4 (B7); one frame of five ends on any bit."""
    while True:
        for _ in range(r.choice([2, 3, 4, r.randint(2, 40)])):
            yield 0b100
        data, half = next_frame(), r.choice([2, 2, 2, 3, 4, 5])
        bits = 8 * len(data) if r.random() < 0.8 else r.randint(1, 8 * len(data))
        for i in range(bits):
            mosi = (data[i // 8] >> (7 - i % 8) & 1) << 1
            for _ in range(half if i else 4):
                yield mosi
            for _ in range(half):
                yield mosi | 1
        for _ in range(2):
            yield mosi | 1
