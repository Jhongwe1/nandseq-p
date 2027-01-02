# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the 8 recorded lines, and its host gets one bit for each step of the shaft,
in the same FIFO words that the sending host wrote. Needs the recording of `make run P=graycode`."""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm

LISTEN = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
LINES = {n: n for n in range(8)}             # line n was recorded on lane pin n, and is heard on lane pin n (uio[n])
STEPS = [byte & 1 for byte in payload(RANDOMNESS, "graycode", 512)]


def words(steps):
    return [int("".join(map(str, steps[i:i + 32])), 2) for i in range(0, len(steps), 32)]


async def hear(dut, recording):
    """Every FIFO word that the chip makes of a recording."""
    h = await start(dut)
    await h.load(LISTEN, entry="entry")
    await replay(dut, h, recording[:1], LINES)           # the encoder is there before the chip looks at it
    await h.start()
    playing = cocotb.start_soon(replay(dut, h, recording, LINES))
    heard = []
    while not playing.done() or (await h.status())["rx_not_empty"] & 1:
        if (await h.status())["rx_not_empty"] & 1:
            heard += await h.pop(1)
    return heard


@cocotb.test()
async def listen(dut):
    assert await hear(dut, read_samples(OUT.parent / "samples.bin")) == words(STEPS)


@cocotb.test()
async def listen_to_other_steps(dut):
    """The same recording with two steps exchanged, the first two that go different ways: the chip must hear it."""
    recording = read_samples(OUT.parent / "samples.bin")
    k = next(k for k in range(511) if STEPS[k] != STEPS[k + 1])
    changes = [i for i in range(1, len(recording)) if (recording[i] ^ recording[i - 1]) & 0xFF]
    position = (sum(1 if s else -1 for s in STEPS[:k]) + (-1 if STEPS[k] else 1)) % 256     # on the other side
    for i in range(changes[k], changes[k + 1]):
        recording[i] = recording[i] & ~0xFF | position ^ position >> 1
    exchanged = [*STEPS[:k], STEPS[k + 1], STEPS[k], *STEPS[k + 2:]]
    assert await hear(dut, recording) == words(exchanged) != words(STEPS)
