# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded bus, at full speed, and hands the host the same 16 messages."""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_ieee488 import ATN, DAV, DIO, EOI, MESSAGES, fields

LISTEN, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
WIRES = {**{DIO + k: k for k in range(8)}, DAV: 19, ATN: 20, EOI: 21}      # the recorded pin: the pin that hears it


@cocotb.test()
async def listen(dut):
    """All 16 messages; then the first one alone, with one data bit inverted, which the host must see inverted."""
    sent = [bytes(addresses) + data for addresses, data in fields(payload(RANDOMNESS, "ieee488", 32 * MESSAGES))]
    samples = read_samples(OUT.parent / "samples.bin")
    high = lambda sample, pin: sample >> pin & 1   # noqa: E731
    first = next(i for i, s in enumerate(samples) if not high(s, DAV) and high(s, ATN))        # its first data byte
    end = next(i for i in range(first, len(samples)) if not high(samples[i], EOI))
    bad = samples[:next(i for i in range(end, len(samples)) if not high(samples[i], ATN))]
    while not high(bad[first], DAV):
        bad[first] ^= 1 << DIO
        first += 1

    h = await start(dut)
    await h.load(LISTEN, execctrl=isa.execctrl(jmp_pin=WIRES[ATN], wrap_top=0, wrap_bottom=0),
                 shiftctrl=isa.shiftctrl(autopush=1, push_thresh=32), pinctrl=isa.pinctrl(set_count=0, in_base=0))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, WIRES))
        words = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
        return [b"".join(w.to_bytes(4, "little") for w in words[i:i + 2]) for i in range(0, len(words), 2)]

    def as_heard(message):
        return message[:4] + b"\0" + message[4:]
    assert await hear(samples) == [as_heard(m) for m in sent]
    flipped = bytes(b ^ (k == 3) for k, b in enumerate(sent[0]))
    assert await hear(bad) == [as_heard(flipped)]
    assert not await h.read_reg(isa.REG_FDEBUG), "the FIFO was full, or the host read an empty one"
