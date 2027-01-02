# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""RC-6: ir_rc6.pio sends 20 frames of an infrared remote control. No other device takes part: a remote only sends.

sigrok reads the pin IR. The test itself checks what the judge doesn't: every edge of IR against the
specification, to the clock cycle, and the pulses at 36 kHz on the pin LED.
"""
import json
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import RisingEdge, Timer, ValueChange

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, host, isa

TX, CARRIER = asm.assemble_file(Path(__file__).with_name("ir_rc6.pio"))
IR, LED = 8, 9                 # lane pins: uo_out[0] and uo_out[1]
PERIOD = 9                     # clock cycles in one period of the carrier
T = 16 * PERIOD                # the protocol's unit of time, 444 us
CLOCK_HZ = 36_000 * PERIOD     # 324 kHz: slow, so that the simulation is short
MESSAGES = 20


def message(data):
    """The next frame: mode, trailer bit, address, command. The payload fills the open fields, in the order of the wire."""
    def field(bits, allowed=lambda value: True):
        while True:
            value = int.from_bytes(bytes(next(data) for _ in range((bits + 7) // 8)), "big") % (1 << bits)
            if allowed(value):
                return value
    mode = field(3, lambda value: value in (0, 6))                     # no public document describes another mode
    if mode == 0:
        return mode, field(1), field(8), field(8)                      # toggle bit, address, command
    return mode, 0, field(16, lambda value: value >> 15), field(16)    # mode 6A: trailer 0, a customer code that starts with 1


def bits(frame):
    """The four fields as they go on the wire."""
    mode, trailer, address, command = frame
    size = 8 if mode == 0 else 16
    return f"{mode:03b}", f"{trailer:b}", f"{address:0{size}b}", f"{command:0{size}b}"


def for_the_chip(frame):
    """What the host pushes: the fields and nothing else, with four empty bits that fill up the first byte."""
    mode, trailer, address, command = bits(frame)
    sent = mode + trailer + "0000" + address + command
    return int(sent, 2).to_bytes(len(sent) // 8, "big")


def for_the_judge(frame):
    """What the decoder must say about a frame. A field begins with the same sample as its first bit and ends later, or,
    if it has only one bit, comes later in pool.csv: so it always stands after its first bit.

    Two things are habits of this decoder. It calls the leader a bit as well, a 1, because it is a mark and then a
    space. And it says the header twice, with the same samples, if the light changes just between the trailer bit and
    the body, which is so when the trailer bit equals the first bit of the body."""
    mode, trailer, address, command = frame
    sent = bits(frame)
    header = 2 if sent[1] == sent[2][0] else 1
    said = []
    for field, times, text in (("1", header, ("sync", "Synchronisation")),
                               ("1", header, ("startbit", "Startbit")),
                               (sent[0], header, ("field", f"Field: {mode}")),
                               (sent[1], header, ("togglebit", f"Toggle: {trailer}")),
                               (sent[2], 1, ("address", f"Address: {address:02X}")),
                               (sent[3], 1, ("command", f"Data: {command:02X}"))):
        first, *others = [("bit", bit) for bit in field]
        said += [first, *times * [text], *others]
    return said


def light(frame):
    """The frame as the specification draws it, one character for each t: 1 is a mark, 0 a space."""
    mode, trailer, address, command = bits(frame)
    halves = {"1": "10", "0": "01"}
    twice = "".join(2 * half for half in halves[trailer])
    return "11111100" + "".join(halves[b] for b in "1" + mode) + twice + "".join(halves[b] for b in address + command)


def check(frames, ir, led):
    """The clock cycles in which the two pins changed, against the specification."""
    pulses = [a + (3 * k + 2) * PERIOD // 3 for a, b in zip(ir[::2], ir[1::2]) for k in range((b - a) // PERIOD)]
    assert led == [edge for p in pulses for edge in (p, p + PERIOD // 3)], "whole periods in every mark, a third of each is light"
    free = 0
    for frame in frames:
        drawn = "0" + light(frame) + "0"
        edges = [i for i in range(len(drawn) - 1) if drawn[i] != drawn[i + 1]]
        begin = ir[0]
        assert begin >= free, "6t of silence after the frame before"
        assert ir[:len(edges)] == [begin + T * i for i in edges], f"{frame}: an edge is not where it should be"
        ir, free = ir[len(edges):], begin + T * (len(light(frame)) + 6)
    assert not ir, "nothing else was sent"


async def watch(dut, changes):
    """Note the clock cycle of every change of the pins in `changes`."""
    last = int(dut.uo_out.value)
    while True:
        await ValueChange(dut.uo_out)
        now = int(dut.uo_out.value)
        for pin, cycles in changes.items():
            if (now ^ last) >> (pin - 8) & 1:
                cycles.append(round(get_sim_time("ns") / 25))
        last = now


async def pause(dut):
    """The host asks again after two bits, not all the time: a byte lasts eight, and the simulation gets shorter."""
    await Timer(4 * T * 25, "ns")
    await RisingEdge(dut.clk)


@cocotb.test()
async def ir_rc6(dut):
    data = iter(payload(RANDOMNESS, "ir_rc6", 2048))
    frames = [message(data) for _ in range(MESSAGES)]
    h = await start(dut)
    await h.load(TX, lane=0, clkdiv=T // 4, pinctrl=isa.pinctrl(out_count=1, out_base=IR, set_count=1, set_base=IR))
    await h.load(CARRIER, lane=1, offset=len(TX.words), clkdiv=PERIOD // 3,
                 pinctrl=isa.pinctrl(set_count=0, in_base=IR, sideset_base=LED))
    changes = {IR: [], LED: []}
    cocotb.start_soon(watch(dut, changes))
    await h.start(0b11)
    await h.record()
    stream = b"".join(map(for_the_chip, frames))
    for i in range(0, len(stream), 4):
        while await h.read_reg(isa.REG_FLEVEL) & 15:                       # the FIFO of lane 0 holds four bytes
            await pause(dut)
        await h.xfer(host.push8(stream[i:i + 4]))
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:      # STALLED: it waits for another frame
        await pause(dut)
    await h.stop_recording(10 * T)
    check(frames, changes[IR], changes[LED])
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "ir_rc6", "wires": {"ir": IR}, "options": {"polarity": "active-high"}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for frame in frames for c, t in for_the_judge(frame)))
