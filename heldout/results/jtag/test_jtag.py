# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""JTAG (IEEE 1149.1): the chip scans the instruction and data registers of a device, which this test plays.

A message is one scan. Its fields, all from the payload, in the order in which they come on the wires:
  1 bit    TMS at the second clock: 1 scans the instruction register (IR), 0 a data register (DR)
  6 bits   n - 1: the next n clocks shift n bits, 1 to 64 (an IR has 2 or more, so no 1 at its start)
  n bits   TDI, first bit lowest
  n bits   TDO, first bit lowest. An IR always answers with 1, then 0: only the bits after these are open
  1 bit    TMS after the last of the n bits: 1 ends the scan, 0 lets it rest in Pause
  1 bit    after Pause only, TMS at the second clock: 1 ends the scan, 0 goes on with it at `n - 1`
The last field is not open in the recording, where a paused scan always ends: sigrok's decoder counts the
clock that goes back to Shift as one more bit, which the standard does not (notes.md). `resume` draws it
too, and only the device judges that.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402
from judge import classes  # noqa: E402

TCK, TMS, TDI, TDO = 8, 9, 10, 0            # uo_out[0..2]; TDO on uio[0], where it can be high-impedance
CLK_HZ = 40_000_000
CLKDIV = 2                                  # TCK = 40 MHz / (2 * 4) = 5 MHz
SCANS = 32

# The TAP controller: from each state, the next one with TMS = 0 and with TMS = 1
NEXT = {"TEST-LOGIC-RESET": ("RUN-TEST/IDLE", "TEST-LOGIC-RESET"),
        "RUN-TEST/IDLE": ("RUN-TEST/IDLE", "SELECT-DR-SCAN"),
        "SELECT-DR-SCAN": ("CAPTURE-DR", "SELECT-IR-SCAN"),
        "SELECT-IR-SCAN": ("CAPTURE-IR", "TEST-LOGIC-RESET")}
for r in ("DR", "IR"):
    NEXT |= {f"CAPTURE-{r}": (f"SHIFT-{r}", f"EXIT1-{r}"), f"SHIFT-{r}": (f"SHIFT-{r}", f"EXIT1-{r}"),
             f"EXIT1-{r}": (f"PAUSE-{r}", f"UPDATE-{r}"), f"PAUSE-{r}": (f"PAUSE-{r}", f"EXIT2-{r}"),
             f"EXIT2-{r}": (f"SHIFT-{r}", f"UPDATE-{r}"), f"UPDATE-{r}": ("RUN-TEST/IDLE", "SELECT-DR-SCAN")}


class Fields:
    """The payload, field by field: n bits are the lowest n of the next ceil(n / 8) bytes, big-endian."""

    def __init__(self, data):
        self.data = data

    def take(self, n, allowed=lambda value: True):
        while True:
            size = (n + 7) // 8
            assert len(self.data) >= size, "the payload is too short"
            value = int.from_bytes(self.data[:size], "big") & (1 << n) - 1
            self.data = self.data[size:]
            if allowed(value):
                return value


def draw_scans(resume):
    """[(ir, [(n, tdi, tdo), once and again each time it goes on], whether it rests in Pause before its end)]"""
    fields, scans = Fields(payload(RANDOMNESS, "jtag", 8192)), []
    for _ in range(SCANS):
        ir, parts, more = fields.take(1), [], True
        while more:
            start_of_ir = ir and not parts
            n = fields.take(6, lambda value: value or not start_of_ir) + 1
            tdi = fields.take(n)
            tdo = fields.take(n - 2) << 2 | 0b01 if start_of_ir else fields.take(n)
            parts.append((n, tdi, tdo))
            rests = not fields.take(1)
            more = rests and resume and not fields.take(1)
        scans.append((ir, parts, rests))
    return scans


def expected(scans):
    """What the decoder must say about scans that never go on after Pause, [(class, text)]. Each clock gives one
    state: the one that the TAP controller enters, until the next clock. Each scan gives its TDI and its TDO bits,
    first bit on the right: from the clock that shifts the first one to the clock after the last."""
    said, now = [], 0                                       # (first clock, last clock, class, text)

    def state(name, clocks=1):
        nonlocal now
        for _ in range(clocks):
            said.append((now, now + 1, name.lower(), name))
            now += 1

    name = "RUN-TEST/IDLE"                                  # where the decoder takes the device to be at first
    for _ in range(5):
        name = NEXT[name][1]
        state(name)
    for ir, [(n, tdi, tdo)], rests in scans:
        r = "IR" if ir else "DR"
        state("RUN-TEST/IDLE")
        state("SELECT-DR-SCAN")
        if ir:
            state("SELECT-IR-SCAN")
        state(f"CAPTURE-{r}")
        for wire, bits in (("TDI", tdi), ("TDO", tdo)):     # + 1: the clock that enters Shift shifts nothing
            said.append((now + 1, now + 1 + n, f"bitstring-{wire.lower()}", f"{r} {wire}: {bits:0{n}b} ({bits:#x}), {n} bits"))
        state(f"SHIFT-{r}", n)
        state(f"EXIT1-{r}")
        if rests:
            state(f"PAUSE-{r}")
            state(f"EXIT2-{r}")
        state(f"UPDATE-{r}")
    order = classes("jtag")[0]                              # judge.py: by first, by last, by class
    return [(c, text) for _, _, c, text in sorted(said, key=lambda x: (x[0], x[1], order.index(x[2])))]


class Tap:
    """The device: a TAP controller whose registers are as long as the scans that come. As TCK rises it takes
    TMS and TDI, which must not move from a clock cycle (25 ns) before until TCK falls. As TCK falls it changes
    TDO, which it drives in the Shift states only."""

    def __init__(self, dut, registers):
        self.dut, self.registers = dut, registers           # for each scan: (bits, what it captures)
        self.state = "SHIFT-DR"                             # unknown at power-up; this one is 5 clocks from reset
        self.updated = []                                   # what each scan left behind: (register, value)

    async def run(self):
        captures, size, reg, last = iter(self.registers), 1, 0, (0, 0, 0)
        while True:
            await FallingEdge(self.dut.clk)
            pins = int(self.dut.uo_out.value) << 8
            tck, tms, tdi = now = tuple(pins >> pin & 1 for pin in (TCK, TMS, TDI))
            assert not tck or now[1:] == last[1:], "TMS or TDI moved while TCK was high or rose"
            if tck and not last[0]:
                if self.state.startswith("CAPTURE"):
                    size, reg = next(captures)
                elif self.state.startswith("SHIFT"):
                    reg = reg >> 1 | tdi << (size - 1)
                self.state = NEXT[self.state][tms]
            elif last[0] and not tck:
                self.dut.dev_oe.value = self.state.startswith("SHIFT") << TDO
                self.dut.dev_out.value = (reg & 1) << TDO
                if self.state == "TEST-LOGIC-RESET":
                    self.updated.clear()
                elif self.state.startswith("UPDATE"):
                    self.updated.append((self.state[-2:], reg))
            last = now


def joined(parts, which):
    """The TDI (1) or TDO (2) bits of a whole scan as one number."""
    value, at = 0, 0
    for part in parts:
        value |= part[which] << at
        at += part[0]
    return value


async def shift(h, header, n, tdi):
    """A header and its data, through the host port. Returns the bits from TDO."""
    # no FIFO check: the lane shifts a byte out in 64 clock cycles and the host needs 96 to send the next one
    await h.xfer(host.push8(bytes([header]) + tdi.to_bytes((n + 7) // 8, "little")))
    count = n // 32 + 1
    while await h.read_reg(isa.REG_FLEVEL) >> 4 & 15 < count:
        pass
    *full, rest = await h.pop(count)
    return sum(word << 32 * i for i, word in enumerate(full)) | rest >> 32 - n % 32 << 32 * len(full)


async def run(dut, scans, record):
    """The chip does the scans. The device must end up with the TDI bits, and the host with the TDO bits."""
    program = asm.assemble_file(HERE / "jtag.pio")[0]
    h = await start(dut)
    tap = Tap(dut, [(sum(n for n, _, _ in parts), joined(parts, 2)) for _, parts, _ in scans])
    cocotb.start_soon(tap.run())
    await h.load(program, clkdiv=CLKDIV,
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1, autopull=1, pull_thresh=8, autopush=1),
                 pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=TDI, sideset_base=TCK, in_base=TDO))
    await h.start()
    await ClockCycles(dut.clk, 100)
    if record:
        await h.record()
    for ir, parts, rests in scans:
        for k, (n, tdi, tdo) in enumerate(parts):
            ends = k == len(parts) - 1 and not rests
            heard = await shift(h, (ir if k == 0 else 0) | n - 1 << 1 | ends << 7, n, tdi)
            assert heard == tdo, f"the chip's own view of TDO: {heard:#x}, not {tdo:#x}"
        if rests:
            await h.xfer(host.push8([1]))                   # the scan ends
    if record:
        await h.stop_recording()
    await ClockCycles(dut.clk, 100)
    assert tap.updated == [("IR" if ir else "DR", joined(parts, 1)) for ir, parts, _ in scans], "what the device took"
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << 24, "TXSTALL only: the lane waited for the host, and lost nothing"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0


@cocotb.test(timeout_time=20, timeout_unit="ms")               # it takes 2
async def jtag(dut):
    """The recording for sigrok."""
    scans = draw_scans(resume=False)
    await run(dut, scans, record=True)
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "jtag", "wires": {"tdi": TDI, "tdo": TDO, "tck": TCK, "tms": TMS}, "options": {},
         "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{text}\n" for c, text in expected(scans)))


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def resume(dut):
    """Not recorded: scans that also go on after Pause, so registers of any length."""
    scans = draw_scans(resume=True)
    assert max(len(parts) for _, parts, _ in scans) > 1
    await run(dut, scans, record=False)
