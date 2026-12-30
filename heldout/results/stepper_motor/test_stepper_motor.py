# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Step/direction, the interface of stepper motor drivers, sent by one lane (stepper_motor.pio).

The message is one step. Its only field is the direction, 1 bit, so each step takes one byte of the payload
and keeps the lowest bit. 256 steps, 50,000 a second, with the chip at its full 40 MHz.
"""
import json
import sys
from itertools import accumulate
from pathlib import Path

import cocotb
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

STEPS = 256
DIR, STEP = 8, 9                     # lane pins: uo_out[0] and uo_out[1]
CLK_HZ = 40_000_000
CLKDIV = 50                          # a tick is 1.25 us, and a step takes 16
PROGRAM = asm.assemble_file(Path(__file__).with_name("stepper_motor.pio"))[0]

# The DRV8825's datasheet (TI SLVSA73F, section 7.6), in ns. The A4988 asks for less: 1000, 1000, 200, 200.
LEAST = {"STEP high": 1900, "STEP low": 1900, "DIR before STEP rises": 650, "DIR after STEP rises": 650,
         "one step": 4000}


class Driver:
    """The other device, a stepper motor driver as its datasheet describes it: one step at each rising edge of
    STEP, the way DIR says. It only listens. sigrok does not look at its timing rules, so they are checked here."""

    def __init__(self, dut):
        self.dut = dut
        self.directions = []                                 # DIR at each rising edge of STEP
        self.rises, self.falls, self.turns = [], [], []      # when STEP rose, when it fell, when DIR changed: ns

    async def run(self):
        level = lambda pin: int(self.dut.uo_out.value) >> (pin - 8) & 1   # noqa: E731
        step, direction = level(STEP), level(DIR)
        while True:
            await self.dut.uo_out.value_change
            now = get_sim_time("ns")
            if level(DIR) != direction:
                direction = level(DIR)
                self.turns.append(now)
            if level(STEP) != step:
                step = level(STEP)
                (self.rises if step else self.falls).append(now)
                if step:
                    self.directions.append(direction)

    def shortest(self):
        """The shortest of each time in LEAST that was on the wires, in ns."""
        def gap(first, then):
            return min(b - a for a in first for b in then if b >= a)
        return {"STEP high": gap(self.rises, self.falls), "STEP low": gap(self.falls, self.rises),
                "DIR before STEP rises": gap(self.turns, self.rises), "DIR after STEP rises": gap(self.rises, self.turns),
                "one step": min(b - a for a, b in zip(self.rises, self.rises[1:]))}


@cocotb.test()
async def stepper_motor(dut):
    directions = [byte & 1 for byte in payload(RANDOMNESS, "stepper_motor", STEPS)]
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=CLKDIV, shiftctrl=isa.shiftctrl(out_shiftdir=1, autopull=1),
                 pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=DIR, sideset_base=STEP))
    driver = Driver(dut)
    cocotb.start_soon(driver.run())
    await h.start()                                          # the lane waits for its first step
    await h.record()
    for i in range(0, STEPS, 32):
        while (await h.status())["tx_full"] & 1:
            pass
        await h.push32([sum(bit << k for k, bit in enumerate(directions[i:i + 32]))])
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:      # STALLED: it waits for another step
        pass
    await h.stop_recording(2 * 16 * CLKDIV)                  # two steps' time, in which nothing may move

    assert driver.directions == directions, "what the motor did"
    shortest = driver.shortest()
    dut._log.info(f"shortest times in ns: {shortest}")
    assert all(shortest[name] >= least for name, least in LEAST.items()), shortest

    # The motor starts at 0, and the drivers' step tables count up while DIR is high. The decoder reports a position
    # from the step that reaches it to the step that leaves it. Nothing leaves the last one, so that one is not
    # reported: only `driver` has seen the last step's direction.
    positions = list(accumulate(1 if d else -1 for d in directions))
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "stepper_motor", "wires": {"step": STEP, "dir": DIR}, "options": {}, "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"position\t{p} steps\n" for p in positions[:-1]))
