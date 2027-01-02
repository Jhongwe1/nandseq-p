# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""TLC5620, a quadruple 8-bit DAC: the chip sends 64 command words, filled from the drawn round.

The DAC has no digital output, so the bench drives no wire. It plays the DAC as a listener: class Dac has the
registers that the datasheet describes (SLAS081E), and it measures every minimum time that the datasheet sets.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

CLK_HZ = 40_000_000
CLK, LOAD, LDAC, DATA = 8, 9, 10, 11      # lane pins, uo_out[0] to uo_out[3]; the first three are the side-set
TICK = 25                                 # clock cycles in a lane tick, half a period of CLK: 625 ns, so 800 kHz
WORD = (1 + 2 * 11 + 3) * TICK            # clock cycles that the program spends on one word
MESSAGES = 64
PROGRAM, = asm.assemble_file(Path(__file__).with_name("tlc5620.pio"))


def messages(data):
    """[(DAC, range bit, value)]: fields of 2, 1 and 8 bits, one byte of the payload each."""
    return [(a & 3, r & 1, value) for a, r, value in zip(data[0::3], data[1::3], data[2::3])]


def expected(sent):
    """What the decoder must say: three fields, then the two edges that end a message."""
    return [said for dac, rng, value in sent for said in (
        ("dac-select", f"DAC select: DAC{'ABCD'[dac]}"), ("gain", f"Gain: x{1 + rng}"), ("value", f"DAC value: {value}"),
        ("data-latch", "Falling edge on LOAD"), ("ldac-fall", "Falling edge on LDAC"))]


def outputs(sent):
    """What the four DACs put out after each message, as (range bit, value). They start at value 0."""
    now, after = [(0, 0)] * 4, []
    for dac, rng, value in sent:
        now[dac] = rng, value
        after.append(tuple(now))
    return after


class Dac:
    """A TLC5620 on the four wires. It only listens."""

    EDGES = ["CLK rises", "CLK falls"] * 11 + ["LOAD falls", "LOAD rises", "LDAC falls", "LDAC rises"]   # Figure 2
    MINIMUM = {                           # page 6: ns from the last time of one event to the other event
        "tsu(DATA-CLK)": ("DATA changes", "CLK falls", 50), "tv(DATA-CLK)": ("CLK falls", "DATA changes", 50),
        "tsu(CLK-LOAD)": ("CLK falls", "LOAD falls", 50), "tsu(LOAD-CLK)": ("LOAD rises", "CLK falls", 50),
        "tw(LOAD)": ("LOAD falls", "LOAD rises", 250), "tw(LDAC)": ("LDAC falls", "LDAC rises", 250),
        "tsu(LOAD-LDAC)": ("LOAD rises", "LDAC falls", 0), "1/f(CLK)": ("CLK falls", "CLK falls", 1000)}

    def __init__(self, dut):
        self.dut = dut
        self.word, self.latches = 0, [(0, 0)] * 4
        self.outputs, self.edges, self.shortest = [], [], {}

    def wires(self):
        uo_out = int(self.dut.uo_out.value)
        return {name: uo_out >> (pin - 8) & 1 for name, pin in (("CLK", CLK), ("LOAD", LOAD), ("LDAC", LDAC), ("DATA", DATA))}

    async def run(self):
        last, at = self.wires(), {}
        while True:
            await FallingEdge(self.dut.clk)
            wires, now = self.wires(), get_sim_time("ns")
            events = [f"{name} {'changes' if name == 'DATA' else 'rises' if level else 'falls'}"
                      for name, level in wires.items() if level != last[name]]
            for name, (first, then, _) in self.MINIMUM.items():
                if then in events:
                    time = 0 if first in events and first != then else now - at.get(first, float("-inf"))
                    self.shortest[name] = min(time, self.shortest.get(name, time))
            if "CLK falls" in events:     # shift one bit in
                self.word = (self.word << 1 | wires["DATA"]) & 0x7FF
            if "LOAD falls" in events:    # the last 11 bits go to the latch of the DAC that they name
                self.latches[self.word >> 9] = self.word >> 8 & 1, self.word & 0xFF
            if "LDAC falls" in events:    # the outputs follow the latches
                self.outputs.append(tuple(self.latches))
            self.edges += [e for e in events if e != "DATA changes"]
            at.update(dict.fromkeys(events, now))
            last = wires


async def feed(h, entries):
    """Push four entries each time the FIFO is empty: some words follow the last one at once, some after a pause."""
    for i in range(0, len(entries), 4):
        while await h.read_reg(isa.REG_FLEVEL) & 15:
            pass
        await h.push32(entries[i:i + 4])


@cocotb.test()
async def tlc5620(dut):
    sent = messages(payload(RANDOMNESS, "tlc5620", 3 * MESSAGES))
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=TICK, pinctrl=isa.pinctrl(sideset_base=CLK, out_base=DATA, out_count=1, set_count=0))
    await h.start()
    await ClockCycles(dut.clk, 100)
    dac = Dac(dut)
    cocotb.start_soon(dac.run())
    await h.record()
    await feed(h, [(dac_select << 9 | rng << 8 | value) << 21 for dac_select, rng, value in sent])
    await h.stop_recording(5 * WORD)

    assert dac.edges == Dac.EDGES * MESSAGES
    assert dac.outputs == outputs(sent)
    dut._log.info("shortest times in ns (minimum): " + ", ".join(
        f"{name} {dac.shortest[name]:g} ({least})" for name, (_, _, least) in Dac.MINIMUM.items()))
    assert all(dac.shortest[name] >= least for name, (_, _, least) in Dac.MINIMUM.items())

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "tlc5620", "wires": {"clk": CLK, "data": DATA, "load": LOAD, "ldac": LDAC}, "options": {},
        "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected(sent)))
