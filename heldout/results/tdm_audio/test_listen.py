# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: tdm_rx hears the wires that test_tdm_audio.py recorded, and hands the host the samples.

It must hear the payload from the recording, and what is really there from two damaged copies of its
first frames: one with a bit inverted, one with a clock pulse missing.
"""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_tdm_audio import BCLK, BITS, CHANNELS, DATA, FRAMES, FSYNC, PERIOD

TDM_RX = next(p for p in asm.assemble_file(Path(__file__).with_name("listen.pio")) if p.name == "tdm_rx")
HEARS = {DATA: 19, BCLK: 20, FSYNC: 21}        # ui_in[3], ui_in[4], ui_in[5]
FRAME = CHANNELS * BITS


@cocotb.test()
async def listen(dut):
    data = payload(RANDOMNESS, "tdm_audio", FRAMES * FRAME // 8)
    bits = f"{int.from_bytes(data, 'big'):0{8 * len(data)}b}"
    good = read_samples(OUT.parent / "samples.bin")
    rises = [i for i in range(1, len(good)) if (good[i] & ~good[i - 1]) >> BCLK & 1][2:]    # one for each bit
    assert len(rises) == len(bits)

    def first(frames):
        """A copy of the recording up to the end of a frame."""
        return good[:rises[frames * FRAME - 1] + PERIOD]

    h = await start(dut)
    await h.load(TDM_RX, execctrl=isa.execctrl(jmp_pin=HEARS[FSYNC], wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=HEARS[DATA]))

    async def hear(recording):
        """Start the lane anew and play to it, at half the speed because the host reads slowly. Returns the
        bits that it hands over, and whether it missed an FSYNC."""
        await h.stop()
        await h.write_reg(isa.REG_CTRL, isa.ctrl(restart=1))
        await h.write_reg(isa.REG_IRQ, 1)
        await h.start()
        playing = cocotb.start_soon(replay(dut, h, recording, HEARS, hold=2))
        heard = ""
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += f"{(await h.pop(1))[0]:032b}"
        assert not await h.read_reg(isa.REG_FDEBUG) & 1, "the host read too slowly"           # RXSTALL
        return heard, await h.read_reg(isa.REG_IRQ) & 1

    assert await hear(good) == (bits, 0)

    inverted = first(2)
    for i in range(rises[0] - PERIOD // 2, rises[0] + PERIOD // 2):
        inverted[i] ^= 1 << DATA
    assert await hear(inverted) == (str(1 - int(bits[0])) + bits[1:2 * FRAME], 0)

    lost = 2 * FRAME + 53                                  # a bit in the middle of the third frame
    missing = first(6)
    for i in range(rises[lost], rises[lost] + PERIOD // 2):
        missing[i] &= ~(1 << BCLK)
    # the third frame ends one bit late, without FSYNC; the fourth goes by while the lane looks for one
    third = bits[2 * FRAME:lost] + bits[lost + 1:3 * FRAME + 1]
    assert await hear(missing) == (bits[:2 * FRAME] + third + bits[4 * FRAME:6 * FRAME], 1)
