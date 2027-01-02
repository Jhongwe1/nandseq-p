# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded wire on an input pin and hands the host the bytes that went into
ir_rc6.pio. It must hear all of them; one other bit from a copy of the first frame with that bit inverted; and only the
second frame if it starts to listen in the middle of the first."""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_ir_rc6 import IR, MESSAGES, T, for_the_chip, light, message

RX = asm.assemble_one(Path(__file__).with_name("listen.pio").read_text())
PIN = 19                        # ui_in[3]


@cocotb.test()
async def listen(dut):
    data = iter(payload(RANDOMNESS, "ir_rc6", 2048))
    frames = [message(data) for _ in range(MESSAGES)]
    sent = [for_the_chip(frame) for frame in frames]
    whole = read_samples(OUT.parent / "samples.bin")
    begin = next(i for i, sample in enumerate(whole) if sample >> IR & 1)
    end = begin + T * len(light(frames[0]))                         # of the first frame, without its silence
    second = next(i for i in range(end + T, len(whole)) if whole[i] >> IR & 1)
    inverted = whole[:end + 6 * T]
    for i in range(end - 2 * T, end):                               # its last bit: 01 becomes 10, or the opposite
        inverted[i] ^= 1 << IR
    late = whole[begin + 10 * T:second + T * (len(light(frames[1])) + 6)]

    h = await start(dut)
    await h.load(RX, clkdiv=T // 8, execctrl=isa.execctrl(jmp_pin=PIN, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=PIN))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {IR: PIN}))
        heard = bytearray()
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0])
        return bytes(heard)

    assert await hear(inverted) == sent[0][:-1] + bytes([sent[0][-1] ^ 1])
    assert await hear(late) == sent[1]
    assert await hear(whole) == b"".join(sent)
