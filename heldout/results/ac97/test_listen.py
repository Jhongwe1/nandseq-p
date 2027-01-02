# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recording of test_ac97.py, one lane on each data wire, and the host
must get the same frames. From a copy with one bit inverted it must get them with that one bit wrong.

The recording plays at half its speed: the host's port is too slow for two lanes at full speed.
"""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_ac97 import BIT, BIT_CLK, SDATA_IN, SDATA_OUT, SYNC  # noqa: E402

WIRES = {BIT_CLK: 0, SYNC: 1, SDATA_OUT: 2, SDATA_IN: 3}    # recorded pin: the pin that hears it
KINDS = {"slot-out-raw": SDATA_OUT, "slot-in-raw": SDATA_IN}                        # for lane 0 and lane 1


def sent(kind):
    """The frames that are not empty, from expected.txt, which test_ac97.py computed from the payload."""
    lines = [line.split("\t") for line in (OUT.parent / "expected.txt").read_text().splitlines()]
    slots = [int(text, 16) for k, text in lines if k == kind]
    return [slots[i:i + 13] for i in range(0, len(slots), 13) if slots[i]]


def frames(words):
    """What the host makes of a lane's words: the tag says which slots follow it."""
    words, out = iter(words), []
    for tag in words:
        used = [n for n in range(1, 13) if tag >> 15 - n & 1 or n < 3 and tag & 3]
        out.append([tag] + [next(words) if n in used else 0 for n in range(1, 13)])
    return out


async def hear(dut, recording):
    """Play a recording to the chip. Returns the frames that the host got from each lane."""
    h = await start(dut)
    program, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
    for lane, wire in enumerate(KINDS.values()):
        await h.load(program, lane=lane, shiftctrl=isa.shiftctrl(in_shiftdir=0, out_shiftdir=0, pull_thresh=29),
                     pinctrl=isa.pinctrl(set_count=0, in_base=WIRES[wire]))
    await h.start(0b11)
    playing = cocotb.start_soon(replay(dut, h, recording, WIRES, hold=2))
    words, waiting = [[], []], 0
    while waiting or not playing.done():
        waiting = (await h.status())["rx_not_empty"]
        for lane in range(2):
            if waiting >> lane & 1:
                words[lane] += await h.pop(1, lane)
    assert not await h.read_reg(isa.REG_FDEBUG) & 0b11, "a lane had to wait for the host"
    return [frames(w) for w in words]


@cocotb.test()
async def listen(dut):
    heard = await hear(dut, read_samples(OUT.parent / "samples.bin"))
    for kind, got in zip(KINDS, heard):
        assert got == sent(kind), kind
        dut._log.info("%s: the host got the same %d frames", kind, len(got))


@cocotb.test()
async def listen_to_a_damaged_copy(dut):
    """Inverted: the first bit of the first slot in use, in the first message."""
    samples = read_samples(OUT.parent / "samples.bin")
    begins = [i + BIT for i in range(1, len(samples)) if samples[i] & ~samples[i - 1] & 1 << SYNC]
    first = next(n for n, at in enumerate(begins) if samples[at + BIT // 2] >> SDATA_OUT & 1)       # "valid frame"
    message = sent("slot-out-raw")[0]
    slot = next(n for n in range(1, 13) if message[n])
    at = begins[first] + BIT * (16 + 20 * (slot - 1))
    for i in range(at, at + BIT):
        samples[i] ^= 1 << SDATA_OUT
    message[slot] ^= 1 << 19
    heard = await hear(dut, samples[:begins[first + 1] + BIT])                       # to the end of that message
    assert heard == [[message], sent("slot-in-raw")[:first]]                         # the codec's frame 0 is empty
