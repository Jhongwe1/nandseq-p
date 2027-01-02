# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded wires and hands the host the characters and points that
seven_segment.pio was sent. It must hear the same ones, something else from a copy with one segment inverted, and
every one of the 16 characters: the drawn payload has no A."""
from array import array
from pathlib import Path

import cocotb
from harness import OUT, read_samples, replay, start
from nandseq import asm, isa
from test_seven_segment import DARK, FONT, LIT, WIRES, messages

LISTEN = asm.assemble_one(Path(__file__).with_name("listen.pio").read_text(), "listen.pio")
HEARS = {"a": 0, "dp": 1, "c": 2, "e": 3, "g": 4, "f": 5, "b": 6, "d": 7}          # lane pins
SCRATCH = 8                                                     # lane pins 8-11
SLOT = LIT + DARK
DISPLAY = sum(1 << pin for pin in WIRES.values())               # the display's wires in a sample


def damaged(samples, sent):
    """The first messages, the last of them with one segment inverted, which makes it another character: (the
    recording, what to hear)."""
    n, segment, other = next((n, s, d) for n, (c, _) in enumerate(sent) for s in "abcdefg"
                             for d, font in enumerate(FONT) if set(font) == set(FONT[c]) ^ {s})
    begins = next(i for i, sample in enumerate(samples) if sample & DISPLAY) + n * SLOT
    bad = samples[:begins + SLOT]
    for i in range(begins, len(bad)):
        if bad[i] & DISPLAY:
            bad[i] ^= 1 << WIRES[segment]
    return bad, [*sent[:n], (other, sent[n][1])]


def drawn(sent):
    """A recording of these messages, made from the font instead of by the chip."""
    wires = [sum(1 << WIRES[s] for s in FONT[c]) | p << WIRES["dp"] for c, p in sent]
    return array("I", [level for w in wires for level in [0] * DARK + [w] * LIT] + [0] * SLOT)


@cocotb.test()
async def listen(dut):
    sent = messages()
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut, pull=0)                                # a wire that nobody drives is dark
    await h.load(LISTEN, clkdiv=8, execctrl=isa.execctrl(jmp_pin=HEARS["a"], wrap_top=0, wrap_bottom=0),
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, in_shiftdir=0, autopush=1, push_thresh=5),
                 pinctrl=isa.pinctrl(set_count=0, in_base=SCRATCH, sideset_base=SCRATCH))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {WIRES[w]: pin for w, pin in HEARS.items()}))
        words = []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                words += await h.pop(1)
        return [(word & 15, word >> 4) for word in words]

    assert await hear(samples) == sent
    bad, other = damaged(samples, sent)
    assert other != sent[:len(other)] and await hear(bad) == other
    every = [(c, c & 1) for c in range(16)]
    assert await hear(drawn(every)) == every
    assert not await h.read_reg(isa.REG_FDEBUG) & 1, "the host was too slow: a word had to wait"
    dut._log.info("heard all %d messages; %s in the damaged copy, where %s was sent; and all 16 characters",
                  len(sent), other, sent[:len(other)])
