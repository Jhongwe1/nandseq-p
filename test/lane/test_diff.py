# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Differential test: random programs, configuration, pins and host traffic; the RTL core and the
Python model (sw/nandseq/iss.py) are compared on every architectural field, every clock cycle, for all
lanes at once. Every cycle also checks the RTL's prefetch invariant: each lane's prefetched instruction
equals the memory word at its PC.

The first mismatch prints 12 cycles of both traces on each side of it and writes both traces as JSON
lines to diff_<seed>_{rtl,iss}.jsonl. Seeds that ever failed are kept in regressions.txt and run
first, every time.
"""
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sw"))
from nandseq import isa, randprog, trace  # noqa: E402
from nandseq.iss import Core, state  # noqa: E402

SEEDS = int(os.environ.get("SEEDS", "200"))
CYCLES = int(os.environ.get("CYCLES", "1500"))
SEED0 = int(os.environ.get("SEED0", "1"))
LANES = int(os.environ.get("LANES", str(isa.LANES)))
# What the host reads: every index of the register map, those with something in them more often
INDEXES = [i for i in range(256)] + 3 * [*range(18), *range(50, 74), *range(0x80, 0x8B), *range(0x90, 0xB0)]


def regression_seeds():
    f = HERE / "regressions.txt"
    if not f.exists():
        return []
    return [int(t) for t in f.read_text().split() if t.strip().isdigit()]


def drive(dut, events, ui, uio):
    """Set every bus input for the next rising edge (strobes default to 0)."""
    dut.bus_we.value = 0
    dut.rx_pop.value = 0
    for e in events:
        if e[0] == "w":
            dut.bus_we.value, dut.bus_addr.value, dut.bus_wdata.value = 1, e[1], e[2]
        elif e[0] == "pop":
            dut.rx_pop.value, dut.rx_lane.value = 1, e[1]
    dut.ui_in.value = ui
    dut.uio_ext.value = uio


def prefetch_errors(rec):
    return [f"lane{k}: ir={l['ir']:04x} but imem[{l['pc']}]={rec['imem'][l['pc']]:04x}"
            for k, l in enumerate(rec["lanes"]) if l["ir"] != rec["imem"][l["pc"]]]


async def run_seed(dut, seed):
    sc = randprog.Scenario(seed, CYCLES, lanes=LANES)
    dut.rst_n.value = 0
    dut.bus_raddr.value = 0
    drive(dut, [], 0, 0)
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    core = Core(lanes=LANES)

    # the setup traffic, one host event per cycle, then the random run
    schedule = [([e], 0, 0) for e in sc.setup()]
    reads = random.Random(seed)
    rtl_hist, iss_hist = [], []
    total = len(schedule) + CYCLES

    async def one(events, ui, uio):
        drive(dut, events, ui, uio)
        dut.bus_raddr.value = index = reads.choice(INDEXES)
        randprog.track_enables(sc, events)
        randprog.apply_to_model(core, events)
        await RisingEdge(dut.clk)
        core.step(ui_in=ui, uio_ext=uio)
        await FallingEdge(dut.clk)
        for what, rtl, model in ((f"the register at index {index:#04x}", dut.bus_rdata, core.bus_read(index)),
                                 ("the status byte", dut.status_byte, core.status_byte())):
            assert rtl.value.to_unsigned() == model, \
                f"seed {seed}: first mismatch at cycle {len(rtl_hist)} in {what}: RTL {rtl.value.to_unsigned():#x}, model {model:#x}"
        rec = trace.decode_dbg(dut.dbg_state.value.to_unsigned(), LANES, uo=dut.uo_lane.value.to_unsigned())
        rtl_hist.append(trace.architectural(rec))
        iss_hist.append(state(core))
        return rec

    for cyc in range(total):
        events, ui, uio = schedule[cyc] if cyc < len(schedule) else sc.cycle(cyc)
        rec = await one(events, ui, uio)
        bad = prefetch_errors(rec)
        if rtl_hist[-1] != iss_hist[-1] or bad:
            for _ in range(5):                                # a few more cycles of context
                await one(*sc.cycle(cyc))
            trace.write_jsonl(HERE / f"diff_{seed}_rtl.jsonl", rtl_hist)
            trace.write_jsonl(HERE / f"diff_{seed}_iss.jsonl", iss_hist)
            listing = "\n".join(f"  {a:2d}: {w:04x}  {isa.disasm(w)}" for a, w in enumerate(sc.program))
            regs = "  ".join(f"r{k}={v:#010x}" for k, v in sc.regs.items())
            what = bad or trace.diff_fields(rtl_hist[cyc], iss_hist[cyc])
            raise AssertionError(
                f"seed {seed}: first mismatch at cycle {cyc} in {what}\n"
                f"program:\n{listing}\nregisters: {regs}\n{trace.context(rtl_hist, iss_hist, cyc)}")
    return total


@cocotb.test()
async def test_differential(dut):
    """RTL and model agree on every field, on the status byte and on what the host reads at a random index,
    every cycle, for regression seeds and SEEDS random seeds."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    seeds = regression_seeds() + list(range(SEED0, SEED0 + SEEDS))
    cycles = 0
    for seed in seeds:
        cycles += await run_seed(dut, seed)
    dut._log.info(f"{len(seeds)} seeds, {cycles} cycles, {LANES} lanes: RTL and model agree on every field")
