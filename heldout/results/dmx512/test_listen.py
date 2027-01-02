# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded line on ui_in[3], and the host must get the same packets.
Then it hears two of them again from a damaged copy, and must get the damage."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_dmx512 import DMX, PACKETS, TICK, packets  # noqa: E402

EAR = 19                                            # the lane pin of ui_in[3]
PROGRAM = asm.assemble_file(HERE / "listen.pio")[0]


def slots_of(words):
    """The packets in the RX words: at every BREAK a new list, of the slots' values; None for a low stop bit."""
    heard = []
    for word in words:
        for shift in (5, 14, 23):
            nine = word >> shift & 0x1FF
            if nine == 0:
                heard.append([])
            else:
                heard[-1].append(nine & 0xFF if nine >> 8 else None)
    return heard


def damaged(samples):
    """The first two packets once more, with a data bit and a stop bit of the first one inverted."""
    line, low = bytes(s >> DMX & 1 for s in samples), bytes(352 * TICK)
    first = line.index(low)                             # where the BREAKs start
    second = line.index(low, first + len(low))
    copy = samples[:line.index(low, second + len(low))]
    slot_1, slot_2 = 352 + 32 + 97, 352 + 32 + 2 * 97   # in ticks, after BREAK, mark and START Code: 97 a slot
    for tick in (slot_1 + 8, slot_2 + 72):              # the lowest bit of slot 1, the first stop bit of slot 2
        for i in range(first + tick * TICK, first + (tick + 8) * TICK):
            copy[i] ^= 1 << DMX
    return copy


@cocotb.test()
async def listen(dut):
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    h.set_ui(EAR - 16, 1)
    await h.load(PROGRAM, clkdiv=TICK, pinctrl=isa.pinctrl(set_count=0, in_base=EAR))
    await h.start()

    # 514 times 9 bits a packet: after three packets, or 18, the last word is full
    playing = cocotb.start_soon(replay(dut, h, samples + damaged(samples), {DMX: EAR}))
    words = []
    while not playing.done():
        words += [w for w in await h.pop(32) if w]  # an empty FIFO reads 0, and no word of slots is 0
    words += [w for w in await h.pop(4) if w]
    assert not await h.read_reg(isa.REG_FDEBUG) & 1, "RXSTALL: the host was too slow, and the lane missed bits"

    sent = packets(PACKETS)
    heard = slots_of(words)
    assert heard[:PACKETS] == sent
    sent[0][1] ^= 1
    sent[0][2] = None
    assert heard[PACKETS:] == sent[:2]
    dut._log.info(f"heard {PACKETS} packets as they were sent, and the damage in the copy")
