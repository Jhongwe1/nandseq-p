# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded wire of test_am230x.py, and hands the host the same readings.

  make -C heldout listen P=am230x     after the judge, or `make -C heldout run P=am230x`, has left samples.bin
"""
from array import array
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

from harness import OUT, read_samples, replay, start
from nandseq import asm, isa
from test_am230x import CLKDIV, SDA, readings

LISTENER = asm.assemble_file(Path(__file__).resolve().parent / "listen.pio")[0]


def one_bit_changed(samples):
    """The first reading alone, with the last bit of its humidity changed: the wire is high for 26 us where it
    was high for 70, or the other way round."""
    edges = [i for i in range(1, 300_000) if (samples[i] ^ samples[i - 1]) >> SDA & 1]
    # edges 0 to 3 are the start signal and the response; bit n of 40 is high from edge 3 + 2n to edge 4 + 2n
    up, down, end = edges[3 + 2 * 16], edges[4 + 2 * 16], edges[5 + 2 * 40]
    other = (26 + 70) * 40 - (down - up)
    return samples[:up] + array("I", [samples[up]]) * other + samples[down:end + 4000]


@cocotb.test()
async def listen(dut):
    """It must hear all readings, and from a copy with one bit changed, that bit changed."""
    samples, sent = read_samples(OUT.parent / "samples.bin"), list(readings())
    h = await start(dut)
    await h.load(LISTENER, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=SDA, wrap_top=0),
                 shiftctrl=isa.shiftctrl(in_shiftdir=0, autopush=1, push_thresh=8),
                 pinctrl=isa.pinctrl(set_count=0, in_base=SDA))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {SDA: SDA}))
        heard = bytearray()
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0])
            else:
                await Timer(100, "us")                      # a byte takes 608 us or more
        return bytes(heard)

    first = sent[0]
    changed = first[:1] + bytes([first[1] ^ 1]) + first[2:]
    assert await hear(one_bit_changed(samples)) == changed
    assert sum(changed[:4]) & 0xFF != changed[4], "and the check byte tells the host"
    assert await hear(samples) == b"".join(sent)
    assert int(dut.uio_oe.value) == 0, "it only listens"
    assert not await h.read_reg(isa.REG_FDEBUG) & 15, "it waited for the host"
