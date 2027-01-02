# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip sends bytes to an ST7735 display controller over its 4-line serial interface: st7735.pio on lane 0.

A message is the flag D/CX (0: the byte is a command, 1: a parameter or pixel data) and the byte. The display only
listens, so the bench drives none of the four wires. The test checks what a display would take from them, and that
every time is as long as its datasheet asks, because sigrok does not look at times.
"""
import json
import math
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

CLOCK_HZ, CYCLE_NS = 40_000_000, 25
SDA, SCL, CSX, DCX = WIRES = 0, 8, 9, 10                        # lane pins: uio[0], uo_out[0], uo_out[1], uo_out[2]
MESSAGES = 128
PROGRAM, = asm.assemble_file(Path(__file__).with_name("st7735.pio"))

# The datasheet's minimum times for a write (table 8.3.1): name: (ns, from this event, to that one). An event is a wire
# that goes to a level, or a wire alone for any change of it. D/CX has no line here: it may only move while CSX is high
TIMES = {"TCSS": (15, (CSX, 0), (SCL, 1)), "TCSH": (15, (SCL, 1), (CSX, 1)), "TCHW": (40, (CSX, 1), (CSX, 0)),
         "TSCYCW": (66, (SCL, 1), (SCL, 1)), "TSHW": (30, (SCL, 1), (SCL, 0)), "TSLW": (30, (SCL, 0), (SCL, 1)),
         "TSDS": (10, SDA, (SCL, 1)), "TSDH": (10, (SCL, 1), SDA)}


# The commands to choose from, by how many parameters they take (tables 10.1.1 to 10.1.3); 2Ch takes pixels without end.
# The datasheet takes out the 11 that read, for they are complete only with the display's answer (9.3.2) and this program
# only sends, and B0h to FFh, which are "for factory use" (note 3). sigrok takes out 35h: its decoder crashes on a command
# that is not in its own list. 26h, 34h, 38h and 39h are out because I expect the same of them; I did not try
PARAMETERS = {code: count for count, codes in {
    0: "00 01 10 11 12 13 20 21 28 29", 1: "36 3A", 4: "2A 2B 30", math.inf: "2C",
}.items() for code in bytes.fromhex(codes)}


def messages():
    """[(D/CX, byte)] from the payload, in the order in which they go on the wires: D/CX is there before the byte's first
    bit. One payload byte for each field, of which D/CX keeps the lowest bit; the next one if the datasheet does not allow
    the value. It wants a command first and a defined one each time, and a parameter only where one is due (9.4, 9.5)."""
    data, sent, due = iter(payload(RANDOMNESS, "st7735", 64 * MESSAGES)), [], 0
    while len(sent) < MESSAGES:
        dcx = next(data) & 1
        if dcx and not due:
            continue
        byte = next(data)
        while not dcx and byte not in PARAMETERS:
            byte = next(data)
        due = due - 1 if dcx else PARAMETERS[byte]
        sent.append((dcx, byte))
    return sent


def display(samples):
    """[(D/CX, byte)] that an ST7735 takes from the wires (datasheet 9.3.1), given one sample of tb.v a clock cycle. Also
    checks TIMES, and that the chip drives SDA from the fall of CSX to the last fall of SCL, and never else: after a
    command that reads, the display drives it from that edge on (9.3.2)."""
    taken, bits, last, old = [], [], {}, samples[0]
    assert old >> CSX & 1 and not old >> SCL & 1, "the wires are not idle at the start"
    for now, new in enumerate(samples):
        if new == old:
            continue
        sda, scl, csx, dcx, driven = (new >> wire & 1 for wire in (*WIRES, 24 + SDA))
        events = {e for w in WIRES if (new ^ old) >> w & 1 for e in (w, (w, new >> w & 1))}
        before, last, old = last, last | dict.fromkeys(events, now), new
        for name, (least, this, that) in TIMES.items():
            since = (before if this == that else last).get(this)
            if that in events and since is not None:
                assert (now - since) * CYCLE_NS >= least, f"{name} is {(now - since) * CYCLE_NS} ns at sample {now}"
        if (SCL, 1) in events:
            assert driven and not csx, f"SCL rises at sample {now}, but the chip does not drive SDA, or CSX is high"
            bits.append(str(sda))
            if len(bits) == 8:                                  # with this edge the display takes D/CX too
                taken.append((dcx, int("".join(bits), 2)))
                bits = []
        if (SCL, 0) in events:
            assert driven == bool(bits), f"at the fall of SCL at sample {now} the chip {'drives' if driven else 'lets go of'} SDA"
        if CSX in events:
            assert not bits and driven != csx, f"CSX moves in the middle of a byte, or SDA is wrong, at sample {now}"
        assert DCX not in events or csx and CSX not in events, f"D/CX moves while CSX is low, at sample {now}"
    return taken


async def watch(dut, samples):
    """Keep what the recorder in tb.v writes: its file is complete only after the simulation."""
    while True:
        await FallingEdge(dut.clk)
        samples.append(int(dut.sample.value))


@cocotb.test()
async def send(dut):
    sent, seen = messages(), []
    h = await start(dut)
    await h.load(PROGRAM, shiftctrl=isa.shiftctrl(out_shiftdir=0, pull_thresh=8),
                 pinctrl=isa.pinctrl(sideset_base=SCL, set_count=1, set_base=DCX, out_count=1, out_base=SDA))
    await h.start()
    await ClockCycles(dut.clk, 100)
    cocotb.start_soon(watch(dut, seen))
    await h.record()
    # two bytes a message, all in one frame: the port takes 192 cycles for them and the lane 42, so the FIFO can't overflow
    await h.xfer(host.push8([field for message in sent for field in message]))
    await h.stop_recording(200)
    assert not await h.read_reg(isa.REG_FDEBUG) & 1 << 16, "TXOVER: the host was too fast"
    assert display(seen) == sent

    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "st7735", "wires": {"cs": CSX, "clk": SCL, "mosi": SDA, "dc": DCX}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{'data' if dcx else 'command'}\t{byte:02X}\n" for dcx, byte in sent))
