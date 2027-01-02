# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: a lane hears the two wires that test_avr_pdi.py has recorded, the programmer's frames and
the device's, and the host finds the same messages in them. In a copy with one bit inverted it finds the error."""
import sys
from itertools import islice
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
import test_avr_pdi as sender  # noqa: E402
from test_avr_pdi import KEY, LD, LDCS, LDS, REPEAT, ST, STCS, STS  # noqa: E402

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
DATA, CLK = 19, 20                      # ui_in[3] and ui_in[4]
HOLD = 4                                # a quarter of the speed, because the host reads slowly


def split(heard):
    """The messages in the bytes from the wires: [(what the programmer sent, what the device answered)], both as
    lists of numbers. Nothing on the wires says who sends what: it follows from the instructions alone."""
    rest, out, runs = iter(heard), [], 1
    for op in rest:
        cmd, a, b = op >> 5, (op >> 2 & 3) + 1, (op & 3) + 1
        sizes = {LDS: [a], STS: [a, b], ST: [b] * runs, REPEAT: [b], STCS: [1], KEY: [8]}.get(cmd, [])
        operands = [bytes(islice(rest, size)) for size in sizes]
        answer = [bytes(islice(rest, size)) for size in {LDS: [b], LD: [b] * runs, LDCS: [1]}.get(cmd, [])]
        out.append(([bytes([op]), *operands], answer))
        runs = int.from_bytes(operands[0], "little") + 1 if cmd == REPEAT else 1
    return out


def sound(frame):
    """Even parity, and both stop bits high?"""
    return (frame & 0x1FF).bit_count() % 2 == 0 and frame >> 9 == 3


@cocotb.test(timeout_time=500, timeout_unit="ms")
async def listen(dut):
    samples = read_samples(OUT.parent / "samples.bin")
    first = next(i for i in range(1, len(samples)) if samples[i - 1] & ~samples[i] & 1 << sender.DATA)   # start bit
    period = 8 * sender.CLKDIV
    bad = samples[:first + 50 * period]
    for i in range(first + period, first + 2 * period):     # bit 0 of the first byte
        bad[i] ^= 1 << sender.DATA
    h = await start(dut)
    await h.load(PROGRAM, execctrl=isa.execctrl(jmp_pin=DATA, wrap_top=0), pinctrl=isa.pinctrl(set_count=0, in_base=DATA))

    async def hear(recording):
        h.set_ui(DATA - 16, 1)                              # both wires rest high, and the lane starts anew: the
        h.set_ui(CLK - 16, 1)                               # recording before this one may have ended in a frame
        await h.write_reg(isa.REG_CTRL, isa.ctrl(enable=1, restart=1))
        playing = cocotb.start_soon(replay(dut, h, recording, {sender.DATA: DATA, sender.CLK: CLK}, hold=HOLD))
        frames = []
        while True:
            over = playing.done()
            level = await h.read_reg(isa.REG_FLEVEL) >> 4 & 15
            frames += [w >> 21 for w in await h.pop(level)]
            if over and not level:
                return frames

    faulty = await hear(bad)
    frames = await hear(samples)
    assert all(map(sound, frames))
    messages = sender.messages(payload(RANDOMNESS, "avr_pdi", 1 << 16))
    assert split(bytes(f & 0xFF for f in frames)) == [(sent, answer) for _, sent, answer in messages]
    assert len(faulty) > 1 and faulty == [frames[0] ^ 1, *frames[1:len(faulty)]] and not sound(faulty[0])
    assert not await h.read_reg(isa.REG_FDEBUG) & 1, "the RX FIFO was full, so the lane missed a bit"
    dut._log.info(f"{len(messages)} messages heard, {len(frames)} frames")
