# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded bus at full speed and hands the host the same messages."""
from pathlib import Path

import cocotb

from harness import OUT, read_samples, replay, start
from nandseq import asm, isa
from test_can import BIT, BUS, bits, crc15, messages, number

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
TICKS = 40                                # per bit


def message(words):
    """What the host reads in the words of one frame: (identifier, extended identifier or None, RTR, DLC, data), or
    None if the CRC does not fit."""
    stream = [bit for word in words for bit in bits(word >> 1, 31)] + 117 * [1]      # never too short to read
    at = 13 + 20 * stream[12]                                     # IDE: 20 more bits before r0 in the extended format
    rtr, dlc = stream[at - 2], number(stream[at + 1:at + 5])
    end = at + 5 + 8 * (0 if rtr else min(dlc, 8))
    if number(stream[end:end + 15]) != crc15([0] + stream[:end]):
        return None
    return (number(stream[:11]), number(stream[13:31]) if stream[12] else None, rtr, dlc,
            bytes(number(stream[i:i + 8]) for i in range(at + 5, end, 8)))


@cocotb.test()
async def listen(dut):
    sent = [(f.ident, f.ext_ident, f.rtr, f.dlc, f.data) for f in messages()[0]]
    samples = read_samples(OUT.parent / "samples.bin")
    first = next(i for i, sample in enumerate(samples) if not sample >> BUS & 1)
    bad = samples[:first + 400 * BIT]                             # a few frames are enough
    for i in range(first + 40 * BIT, first + 41 * BIT):           # one bit of the first frame
        bad[i] ^= 1 << BUS

    h = await start(dut)
    await h.load(PROGRAM, clkdiv=BIT // TICKS, entry="idle", execctrl=isa.execctrl(jmp_pin=BUS, wrap_top=0),
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, pull_thresh=31, in_shiftdir=0, autopush=1, push_thresh=32),
                 pinctrl=isa.pinctrl(set_count=0, in_base=BUS))
    await h.start()

    async def hear(recording):
        """Play it, and read the words as they come. Returns one message for each frame, and the number of words."""
        playing = cocotb.start_soon(replay(dut, h, recording, {BUS: BUS}))
        heard, words, count = [], [], 0
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
                count += 1
                if words[-1] & 1:                                 # the last word of a frame
                    heard.append(message(words))
                    words = []
        return heard, count

    heard, count = await hear(samples)
    assert heard == sent, "the chip heard something else"
    dut._log.info(f"{len(heard)} frames heard, {count} words")

    heard, _ = await hear(bad)
    right = [m for m in heard if m]
    dut._log.info(f"damaged copy: {len(heard)} frames heard, {len(right)} with a correct CRC")
    assert heard[0] is None and len(right) >= 2 and right == sent[1:1 + len(right)], "the damage was not noticed"
    assert await h.read_reg(isa.REG_FDEBUG) & 0x00FF00FF == 0, "a FIFO lost a word"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
