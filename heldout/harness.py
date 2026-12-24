# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""What every held-out test uses: the chip behind its pins, the host's SPI port, and the recorder in tb.v."""
import json
import os
import re
import sys
from array import array
from pathlib import Path

from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
import cocotb

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "sw"), str(ROOT / "test"), str(ROOT / "heldout")]
from draw import payload  # noqa: E402,F401
import test as chip  # noqa: E402  test/test.py
from nandseq import host as frames, isa  # noqa: E402

RANDOMNESS = os.environ.get("RANDOMNESS", "")      # the drand round's, as 64 hex digits
assert re.fullmatch("[0-9a-f]{64}", RANDOMNESS), "RANDOMNESS is not 64 hex digits: is there a heldout/randomness.txt?"
OUT = Path(os.environ.get("OUT", "."))


class Host(chip.Host):
    """The host of test/test.py, which also starts and stops the recorder and counts what it feeds the chip."""

    def __init__(self, dut):
        super().__init__(dut)
        self.fifo_bits = self.other_bits = 0
        self.recording = False

    async def xfer(self, data):
        fifo, bits = 0, 8 * (len(data) - 2)
        if data[0] in (frames.CMD_TXF_PUSH8, frames.CMD_TXF_PUSH32):
            fifo = bits
        elif data[0] == frames.CMD_WRITE_REG and data[1] <= isa.reg_txf(3):      # a burst can reach TXF0-3
            words = range(data[1], data[1] + (len(data) - 2) // 4)
            fifo = 32 * sum(isa.reg_txf(0) <= r <= isa.reg_txf(3) for r in words)
        self.fifo_bits += fifo
        if self.recording and data[0] in (frames.CMD_WRITE_IMEM, frames.CMD_WRITE_REG, frames.CMD_FORCE):
            self.other_bits += bits - fifo
        return await super().xfer(data)

    async def record(self, cycles_before=100):
        """Start the recorder and give the decoder some idle line first."""
        self.recording = True
        self.dut.rec.value = 1
        await ClockCycles(self.dut.clk, cycles_before)

    async def stop_recording(self, cycles_after=100):
        """Stop it, and write host.json: how many bits the host put into the TX FIFOs, from reset to now, and
        how many it wrote to anything else (instructions, registers) while recording."""
        await ClockCycles(self.dut.clk, cycles_after)
        self.dut.rec.value = 0
        self.recording = False
        await ClockCycles(self.dut.clk, 1)
        assert not int(self.dut.fought.value), "the chip and the other device drove one wire at different levels"
        (OUT / "host.json").write_text(json.dumps({"tx_fifo_bits": self.fifo_bits, "other_bits": self.other_bits}) + "\n")


async def start(dut, clk_ns=25, pull=0xFF):
    """Power up and reset. Returns the host. The simulated clock is 40 MHz; the protocol's real clock
    is whatever the test tells the judge, because the chip only counts cycles."""
    cocotb.start_soon(Clock(dut.clk, clk_ns, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 1 << chip.CS_N
    dut.dev_oe.value, dut.dev_out.value, dut.pull.value = 0, 0, pull
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return Host(dut)


async def replay(dut, host, samples, wires, hold=1):
    """Play a recording into the chip's input pins, one sample every `hold` clock cycles. `samples` is an
    array("I") as the recorder wrote it; `wires` maps a recorded lane pin to the lane pin that hears it:
    0-7 (uio) or 19-23 (ui_in[7:3])."""
    assert all(to in range(8) or to in range(19, 24) for to in wires.values())
    dut.dev_oe.value = sum(1 << to for to in wires.values() if to < 8)
    last = None
    for sample in samples:
        levels = [(to, sample >> wire & 1) for wire, to in wires.items()]
        if levels != last:
            dut.dev_out.value = sum(level << to for to, level in levels if to < 8)
            for to, level in levels:
                if to >= 16:
                    host.set_ui(to - 16, level)
            last = levels
        for _ in range(hold):
            await FallingEdge(dut.clk)


def read_samples(path):
    return array("I", Path(path).read_bytes())
