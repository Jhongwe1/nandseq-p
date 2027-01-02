# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""TLC5620, the other direction: the chip hears the recorded wires at their own speed and hands the host the same
words. From a copy with one bit inverted it must hear that bit inverted."""
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_tlc5620 import CLK, DATA, LOAD, MESSAGES, TICK, messages

CLK_IN, LOAD_IN, DATA_IN = 19, 20, 21      # lane pins, ui_in[3] to ui_in[5]; the program needs LOAD just before DATA
PROGRAM, = asm.assemble_file(Path(__file__).with_name("listen.pio"))


@cocotb.test()
async def listen(dut):
    sent = [dac << 9 | rng << 8 | value for dac, rng, value in messages(payload(RANDOMNESS, "tlc5620", 3 * MESSAGES))]
    samples = read_samples(OUT.parent / "samples.bin")
    bad = samples[:]
    falls = [i for i in range(1, len(bad)) if bad[i - 1] >> CLK & 1 and not bad[i] >> CLK & 1]
    for i in range(falls[2] - TICK, falls[2] + TICK):      # the third bit of the first word: RNG, bit 8
        bad[i] ^= 1 << DATA

    h = await start(dut)
    h.set_ui(LOAD_IN - 16, 1)                              # the wires at rest
    await h.load(PROGRAM, execctrl=isa.execctrl(jmp_pin=CLK_IN, wrap_top=0), entry="low",
                 pinctrl=isa.pinctrl(in_base=DATA_IN, set_count=0))
    await h.start()
    await ClockCycles(dut.clk, 100)

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {CLK: CLK_IN, LOAD: LOAD_IN, DATA: DATA_IN}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return heard

    assert await hear(samples) == sent
    assert await hear(bad) == [sent[0] ^ 1 << 8] + sent[1:]
    assert await h.read_reg(isa.REG_FDEBUG) == 0           # the RX FIFO was never full: the lane never had to wait
