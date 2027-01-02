# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip is an AM2302 (DHT22) humidity and temperature sensor; the bench is the microcontroller that reads it.

A message is one reading: the microcontroller's start signal, the sensor's response, 40 bits, high bit first
(humidity 16, temperature 16, check byte 8), and the end signal. The table numbers are those of Aosong's
AM2302 manual v1.1; notes.md has the link.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import Timer, ValueChange, with_timeout
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, host, isa

HERE = Path(__file__).resolve().parent
SENSOR = asm.assemble_file(HERE / "am230x.pio")[0]
CLK_HZ, CLKDIV = 40_000_000, 80     # one lane tick is 2 us
SDA = 0                             # uio[0], with the bench's pull-up
READINGS = 16
IDLE_US = 1000                      # between two readings. A real sensor wants 2 s, to measure: notes.md

# table 6: the shortest and the longest time of each pulse that follows the start signal, in us
TABLE_6 = {"Tgo": (25, 45), "Trel": (75, 85), "Treh": (75, 85), "TLOW": (48, 55), "TH0": (22, 30), "TH1": (68, 75),
           "Ten": (45, 55)}


def readings():
    """The messages, 5 bytes each. Both fields are 16 bits: each takes the next two bytes of the payload, and
    then the next two again, until the manual allows the value. Tables 2, 3 and 5: humidity is 0 to 99.9 %, sent
    as ten times that; temperature is -40 to 80 C, also times ten, with bit 15 set if it is below 0."""
    data = payload(RANDOMNESS, "am230x", 1 << 16)
    values = iter(int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 2))
    for _ in range(READINGS):
        humidity = next(v for v in values if v <= 999)
        temperature = next(v for v in values if v <= 800 or 1 <= v - 0x8000 <= 400)
        fields = humidity.to_bytes(2, "big") + temperature.to_bytes(2, "big")
        yield fields + bytes([sum(fields) & 0xFF])


class Microcontroller:
    """The other device: it sends the start signal and reads the answer by measuring it."""

    def __init__(self, dut):
        self.dut, self.seen = dut, {}

    async def until(self, level):
        """Wait for a level on the wire; returns how long it took, in us."""
        begin = get_sim_time("ns")
        while int(self.dut.uio.value) >> SDA & 1 != level:
            await with_timeout(ValueChange(self.dut.uio), 200, "us")
        return (get_sim_time("ns") - begin) / 1000

    def check(self, name, us):
        shortest, longest = TABLE_6[name]
        assert shortest <= us <= longest, f"{name} is {us} us, not {shortest} to {longest}"
        low, high = self.seen.get(name, (us, us))
        self.seen[name] = min(low, us), max(high, us)

    async def start_signal(self, us):
        """Pull the wire low, let go, and wait until the pull-up has raised it."""
        self.dut.dev_out.value, self.dut.dev_oe.value = 0, 1 << SDA
        await Timer(us, "us")
        self.dut.dev_oe.value = 0
        await self.until(1)

    async def read(self, start_us=1000):
        """One reading: the 5 bytes. Every pulse must be as long as table 6 says."""
        await self.start_signal(start_us)
        self.check("Tgo", await self.until(0))
        self.check("Trel", await self.until(1))
        self.check("Treh", await self.until(0))
        bits = 0
        for _ in range(40):
            self.check("TLOW", await self.until(1))
            high = await self.until(0)
            bit = high > 48                                 # half way between 26 us, a 0, and 70 us, a 1
            self.check("TH1" if bit else "TH0", high)
            bits = bits << 1 | bit
        self.check("Ten", await self.until(1))
        return bits.to_bytes(5, "big")


async def sensor(dut):
    """The chip, set up as the sensor on lane 0, and running."""
    h = await start(dut)
    await h.load(SENSOR, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=SDA, wrap_top=0),
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, in_shiftdir=0, pull_thresh=8),
                 pinctrl=isa.pinctrl(set_count=1, set_base=SDA, in_base=SDA))
    await h.start()
    return h


@cocotb.test()
async def am230x(dut):
    """The recorded run."""
    h, mcu, expected = await sensor(dut), Microcontroller(dut), []
    await h.record()
    for message in readings():
        await h.xfer(host.push8(message))                   # the fields and the check byte: 40 bits, nothing else
        await Timer(IDLE_US, "us")
        assert await mcu.read() == message, "the microcontroller reads what the host sent"
        expected += [("start", "Start"), ("response", "Response"), *(("byte", f"Byte: {b:#04x}") for b in message),
                     ("checksum", "Checksum: OK"), ("end", "End")]
    await h.stop_recording(4000)
    assert not await h.read_reg(isa.REG_FDEBUG) >> 16 & 15, "a push was lost"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    for name, (low, high) in mcu.seen.items():
        dut._log.info("%-4s %7.3f to %7.3f us; table 6: %d to %d", name, low, high, *TABLE_6[name])
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "am230x", "wires": {"sda": SDA}, "options": {}, "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))


@cocotb.test()
async def answers_only_a_start_signal(dut):
    """Not recorded: a start signal gets no answer while the host has sent no reading, and a low of only 0.7 ms
    never gets one. The shortest start signal of table 6, 0.8 ms, does."""
    h, mcu, message = await sensor(dut), Microcontroller(dut), next(readings())

    async def silent():
        for _ in range(100):
            await Timer(1, "us")
            assert int(dut.uio_oe.value) == 0, "an answer"
    await mcu.start_signal(1000)
    await silent()
    await h.xfer(host.push8(message))
    await mcu.start_signal(700)
    await silent()
    assert await mcu.read(800) == message
