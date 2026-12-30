# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Held-out protocol `wiegand`: the chip is a card reader and sends 26-bit Wiegand messages to a panel.

A message, in the order on the wire: even parity over the next 12 bits, facility code (8 bits), card number
(16 bits), odd parity over the 12 bits before it. The host computes the two parity bits and puts each message
into the FIFO as one word; wiegand.pio does the rest. There is no other device: the panel only listens, and its
pull-up resistors are tb.v's `pull`.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, ValueChange
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start  # first: it puts sw/ on the path
from nandseq import asm, isa

HERE = Path(__file__).resolve().parent
CLK_HZ = 200_000                    # 5 us a cycle: slow, so that 1.7 s on the wires are 330,000 cycles to simulate
TICK_US = 25                        # what wiegand.pio expects: CLKDIV 5 here, 1000 with a 40 MHz clock
MS = CLK_HZ // 1000                 # clock cycles
DATA0, DATA1 = 0, 1                 # uio[0], uio[1]
MESSAGES, BITS = 16, 26


def messages(data, count):
    """The messages, as numbers whose highest bit goes first. Facility codes and card numbers count from one,
    so a zero from the payload is skipped."""
    data = iter(data)

    def field(size):
        value = 0
        while not value:
            value = int.from_bytes(bytes(next(data) for _ in range(size)), "big")
        return value

    out = []
    for _ in range(count):
        body = field(1) << 16 | field(2)                        # facility code, card number
        even = (body >> 12).bit_count() & 1                     # makes the number of ones in the first 13 bits even
        odd = ~(body & 0xFFF).bit_count() & 1                   # ... and in the last 13 bits odd
        out.append(even << 25 | body << 1 | odd)
    return out


async def watch(dut, seen):
    """Note every change of the two wires: (time in us, level of DATA1, level of DATA0)."""
    while True:
        await ValueChange(dut.uio)
        seen.append((round(get_sim_time("us")), int(dut.uio.value) >> DATA1 & 1, int(dut.uio.value) >> DATA0 & 1))


def panel(seen, sent, log):
    """What a panel makes of the wires. The judge does not check the times, so they are held against the limits
    of the standard here."""
    falls, rises = seen[::2], seen[1::2]
    assert all(one + zero == 1 for _, one, zero in falls) and all(one + zero == 2 for _, one, zero in rises)
    assert "".join(str(zero) for _, _, zero in falls) == "".join(f"{m:0{BITS}b}" for m in sent)   # DATA0 high: a 1
    pulse = {b - a for (a, *_), (b, *_) in zip(falls, rises)}
    interval = {b - a for i, ((a, *_), (b, *_)) in enumerate(zip(falls, falls[1:]), 1) if i % BITS}
    silence = {b - a for i, ((a, *_), (b, *_)) in enumerate(zip(rises, falls[1:]), 1) if not i % BITS}
    log.info(f"in us: pulse {pulse}, interval {interval}, silence between messages {silence}")
    assert 20 <= min(pulse) and max(pulse) <= 100 and 200 <= min(interval) and max(interval) <= 20_000 < min(silence)


@cocotb.test()
async def wiegand(dut):
    sent = messages(payload(RANDOMNESS, "wiegand", 4 * MESSAGES), MESSAGES)
    h = await start(dut, clk_ns=10**9 // CLK_HZ)
    await h.load(asm.assemble_file(HERE / "wiegand.pio")[0], clkdiv=CLK_HZ * TICK_US // 10**6,
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, pull_thresh=BITS),
                 pinctrl=isa.pinctrl(set_count=2, set_base=DATA0))
    await h.start()
    seen = []
    cocotb.start_soon(watch(dut, seen))
    await h.record(10 * MS)                                     # some silence first
    for message in sent:
        while (await h.status())["tx_full"] & 1:
            await ClockCycles(dut.clk, 5 * MS)
        await h.push32([message << 32 - BITS])
    # The last message is over when the FIFO is empty and the lane waits in `pull` again (STALLED).
    while await h.read_reg(isa.REG_FLEVEL) & 15 or not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:
        await ClockCycles(dut.clk, 5 * MS)
    await h.stop_recording()
    panel(seen, sent, dut._log)
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "wiegand", "wires": {"d0": DATA0, "d1": DATA1}, "options": {"active": "low", "bitwidth_ms": 4},
         "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"state\t{BITS} bits {message:0{BITS}b}\n" for message in sent))
