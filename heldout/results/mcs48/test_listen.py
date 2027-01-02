# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded bus and hands the host the same addresses and instructions."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_mcs48 import BUS, P20, PSEN, fetches  # noqa: E402

PROGRAM = asm.assemble_file(HERE / "listen.pio")[0]
HEARS_PSEN = 23
WIRES = {**{BUS + k: k for k in range(8)}, **{P20 + k: 19 + k for k in range(4)}, PSEN: HEARS_PSEN}     # 13; no ALE
HOLD = 4                                                    # a quarter of the speed: the host reads slowly


@cocotb.test()
async def listen(dut):
    """It must hear every fetch, and from a copy with wire d0 inverted during the first one, exactly that."""
    sent, samples = fetches(), read_samples(OUT.parent / "samples.bin")
    first = next(i for i, s in enumerate(samples) if s >> 24 == 0xFF)   # the chip drives BUS: the first address
    fall = next(i for i in range(first, len(samples)) if not samples[i] >> PSEN & 1)
    rise = next(i for i in range(fall, len(samples)) if samples[i] >> PSEN & 1)
    bad = samples[:]
    for i in range(first, rise):
        bad[i] ^= 1 << BUS

    h = await start(dut)
    h.set_ui(HEARS_PSEN - 16, 1)
    await h.load(PROGRAM, clkdiv=HOLD, execctrl=isa.execctrl(jmp_pin=HEARS_PSEN, wrap_top=0),
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, in_shiftdir=0), pinctrl=isa.pinctrl(set_count=0, in_base=BUS))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, WIRES, hold=HOLD))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return [(word >> 8, word & 0xFF) for word in heard]

    assert await hear(samples) == sent
    (address, instruction), *rest = sent
    assert await hear(bad) == [(address ^ 1, instruction ^ 1), *rest]
