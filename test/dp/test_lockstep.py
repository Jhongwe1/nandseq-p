# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The whole chip and the model (sw/nandseq/dataplane.py) in lockstep: the state of the core, of every unit of
the data plane, of the host port's outputs and of the SRAM's inputs is compared after every clock edge, and all
of BUF at the end.

Each seed is one chip after a reset: BUF is full, with a random image (sw/nandseq/randimage.py). A random host
talks to the SPI pins the whole time, also while scripts run. It says GO, sometimes STOP, starts transfers itself,
and pops, pushes, reads and writes. The other pins change at random. So every rule of docs/isa.md 14.4 to 14.9 is
checked in states that nobody thought of; the list at the end makes sure that the interesting ones were there.
"""
import os
import random
import sys
from collections import Counter
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw"))
from nandseq import host, isa, randimage, script, trace  # noqa: E402
from nandseq.dataplane import Bus, Chip, Crc, Keep, Look, Pop, Read, Write  # noqa: E402
from nandseq.iss import state  # noqa: E402

LANES, SEEDS, SEED0, CYCLES = (int(os.environ[k]) for k in ("LANES", "SEEDS", "SEED0", "CYCLES"))
WORDS = 1 << int(os.environ["BUF_AW"])

HOST = [("we", 1), ("pop", 1), ("valid", 1), ("stop", 1), ("look", 1), ("lane", 2)]
PORT = [("we", 1), ("addr", 8), ("wdata", 32), ("pop", 1), ("under", 1), ("lane", 2), ("req", 1), ("hwe", 1), ("haddr", 10),
        ("hwdata", 32), ("stop", 1), ("hrdata", 32), ("rdata", 32), ("raddr", 8)]
SRAM = [("men", 1), ("wen", 1), ("addr", 10), ("din", 32)]
UNITS = [("run", 1), ("pc", 10), ("rp", 10), ("feed", 1), ("feed data", 32), ("feed ptr", 10), ("feed count", 16),
         ("drain", 1), ("drain data", 32), ("drain ptr", 10), ("drain count", 16), ("check count", 32),
         ("check first", 32), ("poly", 32), ("crc", 32), ("high first", 1), ("lsb first", 1), ("trace", 32),
         ("timeout", 1), ("bad", 1), ("lost", 1)]


def fields(signal, layout):
    return trace._fields(signal.value.to_unsigned(), layout, sum(w for _, w in layout))


def units(dp):
    """The model's units, as UNITS names them."""
    return {"run": int(dp.running()), "pc": dp.pc, "rp": dp.rp, "feed": int(dp.units["feed"] is not None),
            "feed data": dp.feed.data, "feed ptr": dp.feed.ptr, "feed count": dp.feed.count,
            "drain": int(dp.units["drain"] is not None), "drain data": dp.drain.data, "drain ptr": dp.drain.ptr,
            "drain count": dp.drain.count, "check count": dp.read(isa.REG_CHECK_COUNT),
            "check first": dp.read(isa.REG_CHECK_FIRST), "poly": dp.poly, "crc": dp.crc,
            "high first": int(dp.high_first), "lsb first": int(dp.lsb_first), "trace": dp.trace,
            "timeout": int(dp.timeout), "bad": int(dp.bad), "lost": int(dp.lost)}


def note(seen, chip, h, bus, before):
    """Count what this edge is about, for the list at the end. `before`: the units' wants and state."""
    dp, wants = chip.dp, before["wants"]
    kind = {n: "BUF" if isinstance(w, (Read, Write, Keep)) else type(w).__name__ for n, w in wants.items() if w is not None}
    for what in ("BUF", "Bus", "Crc"):
        asking = [n for n, k in kind.items() if k == what]
        if len(asking) > 1:
            seen[f"{' and '.join(asking)} want {what}"] += 1
    seen["the host waits for BUF"] += dp.access is not None
    seen["the host writes BUF while a script runs"] += h["buf_write"] and before["run"]
    if "Crc" in kind.values():
        seen[f"SNIFF lsb_first={int(dp.lsb_first)} high_first={int(dp.high_first)}"] += 1
    if h["we"] and "Bus" in kind.values() and not before["run"]:
        seen["a unit waits for the host on the bus"] += 1
    if h["pop"] and isinstance(wants["drain"], Pop) and not before["run"]:
        seen["DRAIN and the host pop on one edge"] += 1
    if h["stop"]:
        seen["STOP" if before["run"] else "STOP without a script"] += 1
    if dp.commands != before["commands"]:
        c = dp.command
        op = c >> 28
        seen[f"command {op}" if op < 8 else "no command"] += 1
        if op == script.WRITE:
            seen[f"WRITE pack={c >> 26 & 1} same={c >> 27 & 1}"] += 1
        elif op == script.WAIT:
            seen[f"WAIT clear={c >> 13 & 1} none={c >> 14 & 1}"] += 1
        elif op == script.JUMP:
            seen[f"JUMP cond={c & 7}"] += 1
        elif op == script.ADD:
            seen["ADD to the next word"] += c & 0x3FF == dp.pc
    if bus and bus[0] == isa.REG_FEED_CTRL:
        seen[f"FEED gen={bus[1] >> 4 & 1} sniff={bus[1] >> 5 & 1}"] += 1
        seen["FEED starts while it is at work"] += before["feed"]
    if bus and bus[0] == isa.REG_DRAIN_CTRL:
        seen["DRAIN " + " ".join(f"{n}={bus[1] >> k & 1}" for n, k in (("store", 6), ("check", 7), ("gen", 4), ("sniff", 5)))] += 1
        seen["DRAIN starts while it is at work"] += before["drain"]
    looks = [w.reg for w in wants.values() if isinstance(w, Look)]
    seen["STORE of DP_STATUS when LOST is set"] += isa.REG_DP_STATUS in looks and before["lost"]
    if bus and bus[0] == isa.REG_SCRIPT_CTRL and bus[1] & isa.SCRIPT_GO:
        seen["GO while a script runs" if before["run"] else "GO"] += 1
        seen["GO after a run with errors"] += not before["run"] and before["errors"]
        seen["GO while FEED or DRAIN is at work"] += not before["run"] and (before["feed"] or before["drain"])
    seen["TIMEOUT"] += dp.timeout and not before["timeout"]
    seen["LOST"] += dp.lost and not before["lost"]
    seen["words fed"] += before["fed"] != dp.feed.count and before["feed"]
    seen["words drained"] += before["drained"] != dp.drain.count and before["drain"]


EXPECTED = ([f"command {k}" for k in range(8)] + ["no command", "GO", "GO while a script runs", "STOP", "STOP without a script",
            "GO while FEED or DRAIN is at work", "GO after a run with errors",
            "STORE of DP_STATUS when LOST is set", "ADD to the next word", "FEED starts while it is at work", "DRAIN starts while it is at work",
            "TIMEOUT", "LOST", "the host waits for BUF", "the host writes BUF while a script runs",
            "a unit waits for the host on the bus", "drain and feed want Crc", "drain and feed want BUF", "drain and script want BUF", "feed and script want BUF",
            "feed and script want Bus"]
            + [f"WRITE pack={p} same={s}" for p in (0, 1) for s in (0, 1)]
            + [f"WAIT clear={c} none={n}" for c in (0, 1) for n in (0, 1)] + [f"JUMP cond={c}" for c in range(8)]
            + [f"FEED gen={g} sniff={s}" for g in (0, 1) for s in (0, 1)]
            + [f"SNIFF lsb_first={a} high_first={b}" for a in (0, 1) for b in (0, 1)]
            + [f"DRAIN store={a} check={b} gen={c} sniff={d}" for a in (0, 1) for b in (0, 1) for c in (0, 1) for d in (0, 1)])
RARE = ["DRAIN and the host pop on one edge", "drain and feed want Bus", "drain and script want Bus",
        "drain and feed and script want BUF"]                    # a few in 100 seeds


async def run_seed(dut, memory, seed, seen):
    r = random.Random(seed)
    chip = Chip(lanes=LANES, words=WORDS)
    chip.load(randimage.random_image(r, WORDS, LANES))
    frames = iter([host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO)])                    # GO comes first
    spi = randimage.spi_pins(r, lambda: next(frames, None) or randimage.random_frame(r, WORDS, chip.dp.running()))
    dut.rst_n.value, dut.ui_in.value, dut.uio_ext.value = 0, 0b100, 0
    await ClockCycles(dut.clk, 2)
    for a, w in enumerate(chip.dp.mem):
        memory[a].value = w
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)                                                          # the reset ends (10.2)
    await FallingEdge(dut.clk)
    chip.core.ts = fields(dut.core, [("", 752 + 601 * LANES)])[""] >> (601 * LANES + 169) & 0xFFFFFFFF
    p_pin, ui, uio = r.choice([0.02, 0.1, 0.4]), r.getrandbits(8) & 0xF8, r.getrandbits(8)
    register = 0                                                 # what the host reads of the data plane, one edge late
    before_pins = 0b100
    for cycle in range(CYCLES):
        if r.random() < p_pin:
            ui ^= 1 << r.randrange(3, 8)
        if r.random() < p_pin:
            uio ^= 1 << r.randrange(8)
        dut.ui_in.value, dut.uio_ext.value = levels = ui | next(spi), uio
        h, port = fields(dut.host, HOST), fields(dut.port, PORT)
        h["buf_write"] = port["req"] and port["hwe"]
        dp = chip.dp
        before = dict(wants=dict(dp.wants), run=dp.running(), commands=dp.commands, timeout=dp.timeout,
                      lost=dp.lost, feed=dp.units["feed"] is not None, drain=dp.units["drain"] is not None,
                      fed=dp.feed.count, drained=dp.drain.count, errors=dp.dq != 0)
        bus = chip.bus
        if not h["look"]:                                        # a STORE of the script has the multiplexer
            register = dp.read(port["raddr"])
        await FallingEdge(dut.clk)
        port = fields(dut.port, PORT)
        # what the host did on this edge: the port has it now, as the host goes first (H3)
        access = ((port["haddr"], port["hwdata"]) if port["hwe"] else (port["haddr"],)) if port["req"] else None
        chip.step(*levels, write=(port["addr"], port["wdata"]) if h["we"] else None,
                  pop=h["lane"] if h["pop"] and h["valid"] else None, under=h["lane"] if h["pop"] and not h["valid"] else None,
                  access=access, stop=bool(h["stop"]))
        note(seen, chip, h, bus, before)

        where = f"seed {seed}, cycle {cycle}"
        got = fields(dut.units, UNITS)
        want = units(dp)
        assert got == want, f"{where}: " + ", ".join(f"{k}: RTL {got[k]:#x}, model {want[k]:#x}" for k in want if got[k] != want[k])
        a, d = chip.bus or (port["addr"], port["wdata"])
        rtl = (port["we"], port["addr"], port["wdata"], port["pop"], port["under"], port["hrdata"], port["rdata"])
        model = (int(chip.bus is not None), a, d, int(chip.pop is not None), int(chip.under is not None), dp.host_word, register)
        assert rtl == model, f"{where}: the host port's outputs (we addr wdata pop under BUF register): RTL {rtl}, model {model}"
        sram = fields(dut.sram, SRAM)
        rtl = (sram["addr"], sram["din"])[:1 + sram["wen"]] if sram["men"] else None
        assert rtl == dp.port, f"{where}: BUF: RTL {rtl}, model {dp.port}"
        lane = chip.pop if chip.pop is not None else chip.under
        assert lane is None or lane == port["lane"], f"{where}: pops from lane {port['lane']}, not {lane}"
        rec = trace.decode_dbg(dut.core.value.to_unsigned(), LANES, uo=dut.uo_out.value.to_unsigned() & 0x7F)
        rec, core = trace.architectural(rec), state(chip.core)
        assert rec == core, f"{where}: the core differs in {trace.diff_fields(rec, core)}"
    await FallingEdge(dut.clk)                                  # the last access reaches the SRAM
    wrong = [a for a, w in enumerate(chip.dp.mem) if memory[a].value.to_unsigned() != w]
    if (written := fields(dut.sram, SRAM))["men"] and written["wen"]:
        wrong = [a for a in wrong if a != written["addr"]]      # one that the model does not know of yet
    assert not wrong, f"seed {seed}: BUF differs at {wrong}"
    seen["cycles"] += CYCLES


@cocotb.test()
async def test_the_chip_is_the_model(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    memory = dut.chip.dp.g_buf.g_mem.sram.i_SRAM_1P_behavioral_bm_bist.memory
    seen = Counter()
    for seed in range(SEED0, SEED0 + SEEDS):
        await run_seed(dut, memory, seed, seen)
    dut._log.info("%d lanes, %d words, seeds %d-%d: the RTL and the model agree on every cycle", LANES, WORDS, SEED0, SEED0 + SEEDS - 1)
    for what in sorted(seen):
        dut._log.info("  %8d  %s", seen[what], what)
    missing = [what for what in EXPECTED + RARE * (SEEDS >= 400) if not seen[what]]
    if missing:
        dut._log.info("never seen: %s", missing)
    assert not missing or SEEDS < 60, f"never seen in {SEEDS} seeds: {missing}"      # some come once in 15 seeds
