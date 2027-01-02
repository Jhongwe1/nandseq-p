# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""MDIO, heard by the chip: listen.pio gets the recorded wires on two input pins, at the speed at which they were
recorded, and hands the host every frame. Needs the recording of test_mdio.py (make -C heldout run P=mdio)."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_mdio import MDC, MDIO, messages  # noqa: E402

DELAY, LISTEN = asm.assemble_file(HERE / "listen.pio")
MDIO_IN, MDC_IN = 19, LISTEN.symbol("MDC")      # ui_in[3], ui_in[4]
LATE = 8                                        # uo_out[0]: MDIO, 3 cycles late


def word(frame):
    st, op, first, second, data = frame
    return st << 30 | op << 28 | first << 23 | second << 18 | 0b10 << 16 | data


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def listen(dut):
    frames = messages(iter(payload(RANDOMNESS, "mdio", 4096)))
    samples = read_samples(OUT.parent / "samples.bin")

    # a copy with two bits inverted: the last one of DATA in the first frame, and one of the 32 ones of the second
    bad = samples[:]
    rises = [i for i in range(1, len(bad)) if (bad[i] & ~bad[i - 1]) >> MDC & 1]
    for at in (rises[63], rises[65 + 10]):
        for i in range(at - 8, at + 8):
            bad[i] ^= 1 << MDIO

    h = await start(dut)
    h.set_ui(MDIO_IN - 16, 1)
    await h.load(DELAY, lane=1, pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=LATE, in_base=MDIO_IN))
    await h.load(LISTEN, lane=0, offset=len(DELAY.words), execctrl=isa.execctrl(jmp_pin=LATE, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=LATE))
    await h.start(0b11)

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {MDIO: MDIO_IN, MDC: MDC_IN}))
        heard = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return heard

    assert await hear(samples) == [word(f) for f in frames]
    assert await hear(bad) == [word(frames[0]) ^ 1] + [word(f) for f in frames[2:]]      # no frame without its PRE
