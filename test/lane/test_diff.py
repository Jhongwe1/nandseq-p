# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Differential test: random programs, configuration, pins and host traffic; the RTL core and the
Python model (sw/nandseq/iss.py) are compared on every architectural field, every clock cycle.

The first mismatch prints 20 cycles of both traces on each side of it and writes both traces as JSON
lines to diff_<seed>_{rtl,iss}.jsonl. Seeds that ever failed are kept in regressions.txt and run
first, every time.
"""
import os
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("NANDSEQ_SW", str(HERE.parents[1] / "sw")))   # NANDSEQ_SW: mutation tests
from nandseq import isa, randprog, trace  # noqa: E402
from nandseq.iss import Core, state  # noqa: E402

SEEDS = int(os.environ.get("SEEDS", "200"))
CYCLES = int(os.environ.get("CYCLES", "1500"))
SEED0 = int(os.environ.get("SEED0", "1"))


def regression_seeds():
    f = HERE / "regressions.txt"
    if not f.exists():
        return []
    return [int(t) for t in f.read_text().split() if t.strip().isdigit()]


def drive(dut, events, ui, uio):
    """Set every bus input for the next rising edge (strobes default to 0)."""
    dut.bus_we.value = 0
    dut.imem_we.value = 0
    dut.txf_push.value = 0
    dut.rxf_pop.value = 0
    dut.force_we.value = 0
    for e in events:
        if e[0] == "imem":
            dut.imem_we.value, dut.imem_waddr.value, dut.imem_wdata.value = 1, e[1], e[2]
        elif e[0] == "reg":
            dut.bus_we.value, dut.bus_addr.value, dut.bus_wdata.value = 1, e[1], e[2]
        elif e[0] == "push":
            dut.txf_push.value, dut.txf_wdata.value = 1, e[1]
        elif e[0] == "pop":
            dut.rxf_pop.value = 1
        elif e[0] == "force":
            dut.force_we.value, dut.force_instr.value = 1, e[1]
    dut.ui_in.value = ui
    dut.uio_ext.value = uio


async def run_seed(dut, seed):
    sc = randprog.Scenario(seed, CYCLES)
    dut.rst_n.value = 0
    drive(dut, [], 0, 0)
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    core = Core()

    # the setup traffic, one host event per cycle, then the random run
    schedule = [([e], 0, 0) for e in sc.setup()]
    rtl_hist, iss_hist = [], []
    total = len(schedule) + CYCLES
    for cyc in range(total):
        events, ui, uio = schedule[cyc] if cyc < len(schedule) else sc.cycle(cyc)
        drive(dut, events, ui, uio)
        randprog.apply_to_model(core, events)
        await RisingEdge(dut.clk)
        core.step(ui_in=ui, uio_ext=uio)
        await FallingEdge(dut.clk)
        rtl = trace.decode_dbg(dut.dbg_state.value.to_unsigned())
        iss = state(core)
        rtl_hist.append(rtl)
        iss_hist.append(iss)
        if rtl != iss:
            # a few more cycles of context after the mismatch
            for _ in range(5):
                ev, ui, uio = sc.cycle(cyc)
                drive(dut, ev, ui, uio)
                randprog.apply_to_model(core, ev)
                await RisingEdge(dut.clk)
                core.step(ui_in=ui, uio_ext=uio)
                await FallingEdge(dut.clk)
                rtl_hist.append(trace.decode_dbg(dut.dbg_state.value.to_unsigned()))
                iss_hist.append(state(core))
            trace.write_jsonl(HERE / f"diff_{seed}_rtl.jsonl", rtl_hist)
            trace.write_jsonl(HERE / f"diff_{seed}_iss.jsonl", iss_hist)
            listing = "\n".join(f"  {a:2d}: {w:04x}  {isa.disasm(w)}" for a, w in enumerate(sc.program))
            regs = "  ".join(f"r{k}={v:#010x}" for k, v in sc.regs.items())
            raise AssertionError(
                f"seed {seed}: first mismatch at cycle {cyc} in {trace.diff_fields(rtl, iss)}\n"
                f"program:\n{listing}\nregisters: {regs}\n{trace.context(rtl_hist, iss_hist, cyc)}")
    return total


@cocotb.test()
async def test_differential(dut):
    """RTL and model agree on every field, every cycle, for regression seeds and SEEDS random seeds."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    seeds = regression_seeds() + list(range(SEED0, SEED0 + SEEDS))
    cycles = 0
    for seed in seeds:
        cycles += await run_seed(dut, seed)
    dut._log.info(f"{len(seeds)} seeds, {cycles} cycles: RTL and model agree on every field")
