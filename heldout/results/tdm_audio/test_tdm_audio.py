# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""TDM audio from the chip: 16 frames of 8 channels of 16 bits, every sample from the payload.

The message is a frame. Its fields are its 8 samples, 2 payload bytes each, in the order of the channels.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

TDM_TX = next(p for p in asm.assemble_file(Path(__file__).with_name("tdm_audio.pio")) if p.name == "tdm_tx")
FRAMES, CHANNELS, BITS = 16, TDM_TX.symbol("CHANNELS"), TDM_TX.symbol("BITS")
DATA, BCLK, FSYNC = 8, 9, 10                   # uo_out[0], uo_out[1], uo_out[2]
CLOCK_HZ = 24_576_000                          # the chip's clock: 512 x 48 kHz, a usual audio master clock
SAMPLE_RATE = 8_000
PERIOD = CLOCK_HZ // (SAMPLE_RATE * CHANNELS * BITS)       # clock cycles a bit: 24, so BCLK is 1.024 MHz


async def feed(h, words):
    """Push the samples four words at a time, while two or fewer wait: then a push never overflows the FIFO
    (a word takes the lane 32 x 24 = 768 cycles and the host 384) and the FIFO never runs dry."""
    for i in range(0, len(words), 4):
        while await h.read_reg(isa.REG_FLEVEL) & 15 > 2:
            pass
        await h.push32(words[i:i + 4])


async def watch(dut, trace):
    """The chip's three wires, once per clock cycle."""
    while True:
        await FallingEdge(dut.clk)
        trace.append(int(dut.uo_out.value) & 7)


def check(trace, bits):
    """The wires against the specification, which the decoder does not check: a steady bit clock with equal
    halves, DATA and FSYNC that change only as it falls, FSYNC on one bit in each frame's length, and the bits."""
    data, bclk, fsync = ([level >> wire - DATA & 1 for level in trace] for wire in (DATA, BCLK, FSYNC))
    rises = [i for i in range(1, len(trace)) if bclk[i] > bclk[i - 1]]
    falls = [i for i in range(1, len(trace)) if bclk[i] < bclk[i - 1]]
    assert all(b - a == PERIOD for a, b in zip(rises, rises[1:])), "the bit clock is not steady"
    assert [b - a for a, b in zip(rises, falls)] == [PERIOD // 2] * len(rises), "the bit clock's halves differ"
    moved = {i for i in range(1, len(trace)) if (data[i], fsync[i]) != (data[i - 1], fsync[i - 1])}
    assert moved <= set(falls), "DATA or FSYNC changes while the receiver samples"
    frame = CHANNELS * BITS
    assert [fsync[i] for i in rises] == [0] + ([1] + [0] * (frame - 1)) * FRAMES + [1], "FSYNC is not where it belongs"
    assert [data[i] for i in rises][2:] == bits, "the bits are not the samples"


@cocotb.test()
async def tdm_audio(dut):
    data = payload(RANDOMNESS, "tdm_audio", FRAMES * CHANNELS * BITS // 8)
    samples = [int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 2)]
    words = [int.from_bytes(data[i:i + 4], "big") for i in range(0, len(data), 4)]        # two samples to a word
    h = await start(dut)
    await h.load(TDM_TX, clkdiv=PERIOD // 2,
                 pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=DATA, sideset_base=BCLK))
    await h.start()                                        # it waits for the first samples with its clocks low
    await h.record()
    trace = []
    watching = cocotb.start_soon(watch(dut, trace))
    await feed(h, words)
    await h.stop_recording(6 * 32 * PERIOD)                # the last words: 4 in the FIFO, 1 in the lane
    watching.cancel()
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    check(trace, [int(b) for b in f"{int.from_bytes(data, 'big'):0{8 * len(data)}b}"])

    # The decoder counts the channels from 1, and its class ch0 is channel 8 (heldout/formats.txt)
    expected = [(f"ch{n % CHANNELS}", f"Channel {n}: {samples[CHANNELS * f + n - 1]:04x}")
                for f in range(FRAMES) for n in range(1, CHANNELS + 1)]
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "tdm_audio", "wires": {"clock": BCLK, "frame": FSYNC, "data": DATA},
         "options": {"bps": BITS, "channels": CHANNELS, "edge": "rising"}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))
