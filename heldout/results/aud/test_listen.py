# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction, not counted: listen.pio hears the recording of test_aud.py and gives the host every address."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from harness import OUT, RANDOMNESS, read_samples, replay, start  # noqa: E402
from test_aud import AUDATA, AUDCK, AUDSYNC, branches  # noqa: E402
from nandseq import asm, isa  # noqa: E402

LISTEN = asm.assemble_file(HERE / "listen.pio")[0]
DATA, CK, SYNC = 0, 4, 5                                       # the pins that hear the wires: uio[5:0]
SAMPLES = read_samples(OUT.parent / "samples.bin")             # of the last `make run` or judge.py


async def hear(dut, recording, hold):
    """What the host gets from the recording, played with `hold` cycles a sample: AUDCK has a period of 2 * hold."""
    h = await start(dut)
    await h.load(LISTEN, clkdiv=1, execctrl=isa.execctrl(jmp_pin=SYNC, wrap_top=0),   # wrap comes from the program
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=DATA), entry="ready")
    await h.start()
    wires = {AUDCK: CK, AUDSYNC: SYNC, **{AUDATA + i: DATA + i for i in range(4)}}
    playing = cocotb.start_soon(replay(dut, h, recording, wires, hold))
    heard = []
    while not playing.done() or (await h.status())["rx_not_empty"] & 1:
        if (await h.status())["rx_not_empty"] & 1:
            heard += await h.pop(1)
    assert await h.read_reg(isa.REG_FDEBUG) == 0               # the lane never had to wait for the host
    return heard


@cocotb.test()
async def listen(dut):
    assert await hear(dut, SAMPLES, hold=3) == [address for _, address in branches(RANDOMNESS)]


@cocotb.test()
async def listen_to_a_damaged_copy(dut):
    """One bit of the last nibble inverted, and the clock slower: only that bit of the last address may differ."""
    sent = branches(RANDOMNESS)
    bad = SAMPLES[:]
    end = max(i for i, sample in enumerate(bad) if not sample >> AUDSYNC & 1)
    for i in (end - 1, end):                                   # a nibble is two samples
        bad[i] ^= 1 << AUDATA + 1
    xx, address = sent[-1]
    assert await hear(dut, bad, hold=4) == [a for _, a in sent[:-1]] + [address ^ 2 << 4 * ((1 << xx) - 1)]
