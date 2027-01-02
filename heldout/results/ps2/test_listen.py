# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the two wires that test_ps2.py recorded, and hands the host the same bytes.
Run `make -C heldout run P=ps2` first: git does not keep samples.bin."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_ps2 import CLK, DATA, FRAMES, US  # noqa: E402

PROGRAM = asm.assemble_file(HERE / "listen.pio")[0]


@cocotb.test()
async def listen(dut):
    data = payload(RANDOMNESS, "ps2", FRAMES)
    samples = read_samples(OUT.parent / "samples.bin")
    falls = [i for i in range(1, len(samples)) if samples[i - 1] >> CLK & ~samples[i] >> CLK & 1]
    bad = samples[:falls[3 * 12 - 1]]                           # three frames, with the PC's own edge 12 to a frame,
    for i in range(falls[1] - 10 * US, falls[1] + 50 * US):     # and the first bit of the first byte inverted
        bad[i] ^= 1 << DATA

    h = await start(dut, clk_ns=1000 // US)
    await h.load(PROGRAM, clkdiv=US, execctrl=isa.execctrl(jmp_pin=CLK, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=DATA))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {CLK: CLK, DATA: DATA}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0] & 0xFF)
        return bytes(heard)

    assert await hear(samples) == data
    assert await h.read_reg(isa.REG_IRQ) == 0, "no bad frame"
    assert await hear(bad) == data[1:3], "a bad frame gives no byte"
    assert await h.read_reg(isa.REG_IRQ) == 1, "but it sets flag 0"
