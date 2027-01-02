# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: a lane hears the recorded FlexRay wire and gives the host the same 32 frames.

It listens at a quarter of the speed, 2.5 Mbit/s, because the host reads slowly: SCK is at most clk / 8 for reads, so a
word takes 256 cycles or more, and at 10 Mbit/s there is a new one every 160. Needs samples.bin: `make -C heldout run
P=flexray` first, then `make -C heldout listen P=flexray`.
"""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from test_flexray import BIT, FRAMES, IDLE, TSS, TXD, bits, crc, line, messages  # noqa: E402
import test as chip  # noqa: E402  test/test.py
from nandseq import asm, isa  # noqa: E402

RXD = 19                         # lane pin, ui_in[3]
HOLD = 4                         # clock cycles for each recorded one


def received(words):
    """What a host makes of the words: for every frame its bits, and whether both CRCs are right."""
    frames = []
    while words:
        size = 8 + 2 * (words[0] >> 9 & 127)                        # bytes
        count = (size + 3) // 4
        frame = [bit for word in words[:count] for bit in bits(word, 32)][:8 * size]
        words = words[count:]
        # a CRC over a message and its own CRC ends at 0
        good = crc(frame[3:34], 11, 0x01A, 0x385) == 0 and crc(frame, 24, 0xFEDCBA, 0x5D6DCB) == 0
        frames.append((frame, good))
    return frames


@cocotb.test()
async def listen(dut):
    frames = list(messages(payload(RANDOMNESS, "flexray", 1 << 16), FRAMES))
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    h.set_ui(RXD - 16, 1)
    # execctrl's own default for wrap_top is 31, which would be ORed into the program's
    await h.load(asm.assemble_file(HERE / "listen.pio")[0], clkdiv=HOLD,
                 execctrl=isa.execctrl(jmp_pin=RXD, wrap_top=0), shiftctrl=isa.shiftctrl(in_shiftdir=0, autopush=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=RXD))
    await h.start()
    chip.SPI_HALF = 4                                               # clk / 8

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {TXD: RXD}, hold=HOLD))
        words = []
        while True:
            over = playing.done()
            if (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
            elif over:
                return received(words)

    assert await hear(samples) == [(f["bits"], True) for f in frames]

    # and from a copy of the first frame with one bit inverted, the first after the header, it hears just that
    first = next(i for i, sample in enumerate(samples) if not sample >> TXD & 1)
    bad = samples[:first + BIT * (len(line(frames[0])) + IDLE)]
    at = first + BIT * (TSS + 1 + 5 * 10 + 2)
    for i in range(at, at + BIT):
        bad[i] ^= 1 << TXD
    wrong = frames[0]["bits"][:]
    wrong[40] ^= 1
    assert await hear(bad) == [(wrong, False)]

    assert await h.read_reg(isa.REG_FDEBUG) == 0, "the RX FIFO was never full when a word came, or empty when one was read"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
