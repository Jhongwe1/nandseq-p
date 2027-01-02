# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the three wires that test_i2s.py recorded, and hands the host the same
words. At half the speed, because this host looks for every single word before it reads it."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

LISTEN = asm.assemble_file(HERE / "listen.pio")[0]
SD, SCK, WS = 8, 9, 10                                  # the wires in the recording...
SD_IN, SCK_IN, WS_IN = 19, 20, 21                       # ...and where the chip hears them: ui_in[3], [4], [5]
WORDS = 64
RECORDING = read_samples(OUT.parent / "samples.bin")
DATA = payload(RANDOMNESS, "i2s", 4 * WORDS)
SENT = [int.from_bytes(DATA[i:i + 4], "big") for i in range(0, len(DATA), 4)]
RISES = [i for i in range(1, len(RECORDING)) if RECORDING[i] >> SCK & 1 and not RECORDING[i - 1] >> SCK & 1]
FIRST = 2                                               # the first word starts at the third clock


async def hear(dut, samples):
    """What the host gets when the chip listens to these samples."""
    h = await start(dut)
    # wrap_top=0: load_frames() ORs this register into the program's own, and the default is 31
    await h.load(LISTEN, execctrl=isa.execctrl(jmp_pin=WS_IN, wrap_top=0), pinctrl=isa.pinctrl(set_count=0, in_base=SD_IN))
    await h.start()
    playing = cocotb.start_soon(replay(dut, h, samples, {SD: SD_IN, SCK: SCK_IN, WS: WS_IN}, hold=2))
    heard = []
    while not playing.done() or (await h.status())["rx_not_empty"] & 1:
        if (await h.status())["rx_not_empty"] & 1:
            heard += await h.pop(1)
    assert await h.read_reg(isa.REG_FDEBUG) == 0, "no word was lost, and no empty FIFO was read"
    return heard


@cocotb.test()
async def listen(dut):
    assert await hear(dut, RECORDING) == SENT


@cocotb.test()
async def listen_to_a_damaged_copy(dut):
    """SD inverted during one bit, the fourth of the second word, in the first 8 words of the recording."""
    bad = RECORDING[:RISES[FIRST + 8 * 32]]
    for i in range(RISES[FIRST + 32 + 3] - 8, RISES[FIRST + 32 + 3] + 8):
        bad[i] ^= 1 << SD
    assert await hear(dut, bad) == [SENT[0], SENT[1] ^ 1 << 31 - 3, *SENT[2:8]]


@cocotb.test()
async def listen_from_the_middle(dut):
    """The chip begins to listen in the third word, a left one: the first word it can know is the fifth."""
    assert await hear(dut, RECORDING[RISES[FIRST + 2 * 32 + 10]:RISES[FIRST + 8 * 32]]) == SENT[4:8]
