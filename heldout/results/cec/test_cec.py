# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""HDMI-CEC: the chip is the initiator of 64 messages, and the bench is every other device on the line.

The line is uio[0] with the bench's pull-up. The chip and the bench only ever pull it low. Section numbers
are those of the HDMI Specification 1.3a, Supplement 1 (CEC).
"""
import json
import math
from pathlib import Path

import cocotb
from cocotb.triggers import Timer, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from messages import EVERYBODY, Fields, Message, message
from nandseq import asm, host, isa

PROGRAM = asm.assemble_file(Path(__file__).with_name("cec.pio"))[0]
CEC = 0
MESSAGES = 64
# The program needs a tick of 0.1 ms. A chip with a slow clock makes the simulation short; at 40 MHz CLKDIV is 4000
CLOCK_HZ, CLKDIV = 100_000, 10
MS = CLOCK_HZ // 1000 * 25          # a millisecond on the CEC line, in simulated ns: harness.py's clock has 25 ns


def ms(time):
    return Timer(round(time * MS), "ns")


async def level(dut, wanted):
    """Wait until the line has this level. Returns the time in ms."""
    while int(dut.uio.value) >> CEC & 1 != wanted:
        await ValueChange(dut.uio)
    return get_sim_time("ns") / MS


async def followers(dut, refusals):
    """Everybody who listens. They check each edge against 5.2 and 9.1 and acknowledge as 6.1.2 says.
    `refusals` has the number of the block to refuse for each frame. Returns [[information byte, ...], ...]."""
    frames, last = [], -math.inf
    for refused in refusals:
        fall = await level(dut, 0)
        assert fall - last >= 7 * 2.4, "signal free time"
        assert 3.5 <= await level(dut, 1) - fall <= 3.9, "low time of the start bit"
        period = 4.3, 4.7
        blocks, more = [], True
        while more:
            bits = ""
            for k in range(10):
                last, fall = fall, await level(dut, 0)
                assert period[0] <= fall - last <= period[1], "time between two falling edges"
                period = 2.05, 2.75
                if k == 9:                                    # ACK: low is the destination's yes, or a no to all
                    everybody = (blocks or [int(bits[:8], 2)])[0] & 15 == EVERYBODY
                    accepted = len(blocks) != refused
                    if accepted != everybody:
                        await ms(0.2)
                        dut.dev_oe.value = 1 << CEC
                        await ms(1.3)
                        dut.dev_oe.value = 0
                low = await level(dut, 1) - fall
                assert 0.4 <= low <= 0.8 or 1.3 <= low <= 1.7, "low time of a bit"
                bits += "1" if low < 1 else "0"
            blocks.append(int(bits[:8], 2))
            more = bits[8] == "0" and accepted
        frames.append(blocks)
        last = fall
    return frames


async def initiator(dut):
    """The chip, ready to send."""
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=CEC, wrap_top=0),
                 shiftctrl=isa.shiftctrl(pull_thresh=8, out_shiftdir=0, in_shiftdir=0, autopull=1, autopush=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=CEC, sideset_base=CEC))
    await h.write_reg(isa.REG_NSCTRL, 1)                      # WAIT gives up when X has run out
    await h.start()
    return h


def packed(blocks):
    """What the host sends for a message: 8 information bits and EOM for each block, and zeros up to a whole byte."""
    bits = "".join(f"{b:08b}{int(i == len(blocks))}" for i, b in enumerate(blocks, 1))
    return [int(bits[i:i + 8].ljust(8, "0"), 2) for i in range(0, len(bits), 8)]


async def send(h, messages):
    """The host: gives the FIFO the next byte when there is room, and collects one result for each message."""
    todo = [byte for m in messages for byte in packed(m.blocks)]
    results = []
    while len(results) < len(messages):
        status = await h.status()
        if status["rx_not_empty"] & 1:
            results += await h.pop(1)
        elif todo and not status["tx_full"] & 1:
            await h.xfer(host.push8([todo.pop(0)]))
        else:
            await ms(5)                                       # while it sends, the chip takes a byte in 19 ms or more
    return results


def expected(messages):
    for m in messages:
        yield "st", "ST"
        yield "frames", ":".join(f"{b:02x}" for b in m.sent)
        for i, _ in enumerate(m.sent):
            yield ("eom-1", "EOM=Y") if i == len(m.blocks) - 1 else ("eom-0", "EOM=N")
            yield ("nack", "NACK") if i == m.refused else ("ack", "ACK")


@cocotb.test()
async def cec(dut):
    fields = Fields(payload(RANDOMNESS, "cec", 1 << 16))
    messages = [message(fields) for _ in range(MESSAGES)]
    h = await initiator(dut)
    line = cocotb.start_soon(followers(dut, [m.refused for m in messages]))
    await h.record()
    assert await send(h, messages) == [m.accepted for m in messages], "what the chip tells the host"
    assert await line == [m.sent for m in messages], "what the followers heard"
    await h.stop_recording(round(7 * 2.4 * CLOCK_HZ / 1000))
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "cec", "wires": {"cec": CEC}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected(messages)))


async def talk(dut, blocks):
    """Another initiator sends this message, whatever else is on the line."""
    async def pull(low, period):
        dut.dev_oe.value = 1 << CEC
        await ms(low)
        dut.dev_oe.value = 0
        await ms(period - low)
    await pull(3.7, 4.5)
    for i, b in enumerate(blocks, 1):
        for bit in f"{b:08b}{int(i == len(blocks))}1":
            await pull(0.6 if bit == "1" else 1.5, 2.4)


@cocotb.test()
async def shared_line(dut):
    """Not recorded. The TV is talking when the chip gets a message: the chip must wait. Then both start at
    once: the TV's address is lower, so the chip must lose, stay quiet and say so. Its second try gets through."""
    tv, mine = [0x0F, 0x85], [0x4F, 0x82, 0x10, 0x00]
    h = await initiator(dut)
    line = cocotb.start_soon(followers(dut, [16, 16, 16]))

    async def television():
        await talk(dut, tv)
        await level(dut, 0)
        await talk(dut, tv)
    cocotb.start_soon(television())
    assert await send(h, [Message(mine), Message(mine)]) == [0, 1]
    assert await line == [tv, tv, mine]
