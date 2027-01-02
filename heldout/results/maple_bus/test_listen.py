# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded bus on two input pins, in real time.

The host must get all 32 frames that went over the bus: the 16 of the chip and the 16 answers of the bench. From a
copy of the first frame with one bit inverted, it must get that frame with that bit inverted. The recording is
samples.bin: `make run` writes it.
"""
from pathlib import Path

import cocotb

from harness import OUT, read_samples, replay, start
from nandseq import asm, isa
from test_maple_bus import MESSAGES, SDCKA, SDCKB, Draw, answer, request    # it also sets the speed of the host's SPI port

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
IN_B, IN_A = 19, 20          # ui_in[3], ui_in[4]


async def hear(dut, h, recording):
    """The frames that the host reads while the recording plays."""
    playing = cocotb.start_soon(replay(dut, h, recording, {SDCKB: IN_B, SDCKA: IN_A}))
    words, frames = [], []
    while True:
        over = playing.done()
        if level := await h.read_reg(isa.REG_FLEVEL) >> 4 & 15:
            words += await h.pop(level)
        elif over:
            break
    while words:
        n = 1 + (words[0] >> 24)                            # the first word and the data. Then the checksum
        frames.append(b"".join(w.to_bytes(4, "big") for w in words[:n]) + bytes([words[n]]))
        words = words[n + 1:]
    return frames


def one_bit_inverted(samples, frame):
    """The first frame of the recording, with the first bit of its data inverted."""
    falls = [i for i in range(1, len(samples)) if samples[i - 1] & ~samples[i] & 1 << SDCKA]
    bad = samples[:falls[1 + 4 * len(frame) + 2]]           # SDCKA falls once to start, once in two bits, twice to end
    clock = falls[1 + 4 * 4]                                # the data follows the first 4 bytes
    for i in range(clock - 5, clock + 10):                  # SDCKB holds the bit from 1 tick before the edge to 2 after it
        bad[i] ^= 1 << SDCKB
    return bad


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def listen(dut):
    draw, frames = Draw(), []
    for _ in range(MESSAGES):
        frames.append(request(draw))
        frames.append(answer(draw, frames[-1]))
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    for pin in (IN_A, IN_B):
        h.set_ui(pin - 16, 1)                               # an idle bus
    await h.load(PROGRAM, pinctrl=isa.pinctrl(in_base=IN_B, set_count=0))
    await h.start()
    assert await hear(dut, h, samples) == frames
    first = frames[0]
    assert await hear(dut, h, one_bit_inverted(samples, first)) == [first[:4] + bytes([first[4] ^ 0x80]) + first[5:]]
