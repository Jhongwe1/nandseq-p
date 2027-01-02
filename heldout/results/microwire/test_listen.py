# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded wires and hands the host each instruction as one word. It must
hear what test_microwire.py sent, and from two damaged copies of the recording the same with one data bit inverted."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_microwire import CS, SI, SK, SO, draw_messages, instruction  # noqa: E402

EARS = {SI: 19, CS: 20, SO: 21, SK: 22}         # recorded lane pin: the pin that hears it, ui_in[3] to ui_in[6]
PROGRAM = asm.assemble_file(HERE / "listen.pio")[0]


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def listen(dut):
    messages, *_ = draw_messages(payload(RANDOMNESS, "microwire", 1024))
    kinds = [instruction(op, address) for op, address, _ in messages]
    sent = [op << 22 | address << 16 | (word or 0) for op, address, word in messages]
    samples = read_samples(OUT.parent / "samples.bin")
    clocks = [i for i in range(1, len(samples)) if samples[i] >> SK & 1 > samples[i - 1] >> SK & 1]
    first = [0]                                                     # each message's first clock, and one more
    for kind in kinds:
        first.append(first[-1] + (25 if kind in ("READ", "WRITE", "WRALL") else 9))
    assert first[-1] == len(clocks)

    h = await start(dut)
    await h.load(PROGRAM, execctrl=isa.execctrl(jmp_pin=0, wrap_top=0), pinctrl=isa.pinctrl(set_count=0, in_base=EARS[SI]))
    await h.start()

    async def hear(recording):
        playing, heard = cocotb.start_soon(replay(dut, h, recording, EARS)), []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += await h.pop(1)
        return heard

    async def hear_damaged(kind, wire):
        """The recording up to the end of the first message of a kind, with its first data bit inverted on a wire."""
        n = kinds.index(kind)
        bad = samples[:clocks[first[n + 1]] - 200]
        for i in range(clocks[first[n] + 9] - 40, clocks[first[n] + 10] - 40):
            bad[i] ^= 1 << wire
        assert await hear(bad) == [*sent[:n], sent[n] ^ 1 << 15]

    assert await hear(samples) == sent
    await hear_damaged("READ", SO)
    await hear_damaged("WRITE", SI)
