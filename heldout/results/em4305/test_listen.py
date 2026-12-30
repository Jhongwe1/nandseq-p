# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded coil and hands the host the same commands.

make -C heldout listen P=em4305 plays the recording of the last run, results/em4305/samples.bin, into ui_in[3],
at one sample a clock cycle: the lane's clock is the recording's, 250 kHz. The host must get the fields that the
sender's host sent, all of them and nothing else, and from a copy with two bits swapped it must get those.
"""
import sys
from itertools import groupby
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_em4305 import COIL, ONE, READ, WRITE, ZERO_OFF, ZERO_ON, Payload, fields, lsb_first, message  # noqa: E402

PIN = 19                                    # ui_in[3]
LONGEST_STOP = 40                           # periods: a field stop in a command takes 23, a first field stop 55


def first_stops(samples):
    """Where the first field stops begin, in samples: one for each command. A sample is half a period."""
    at, out = 0, []
    for level, run in groupby(samples, lambda s: s >> COIL & 1):
        n = sum(1 for _ in run)
        if not level and n > 2 * LONGEST_STOP:
            out.append(at)
        at += n
    return out


def until_high(samples):
    """The recording up to its last high sample: after it the pin stays high, as if the field were on."""
    last = next(i for i in range(len(samples) - 1, -1, -1) if samples[i] >> COIL & 1)
    return samples[:last + 1]


def swap(samples, stops, messages):
    """A copy with two bits swapped in the first command that has a 1 and then a 0 after its command code, cut after
    the command that follows. Returns it and the commands that it holds. A "10" and a "01" take the same time."""
    for k, m in enumerate(messages):
        bits = [0, *fields(*m)]
        i = next((i for i in range(5, len(bits) - 1) if bits[i:i + 2] == [1, 0]), None)
        if i is not None:
            break
    copy = samples[:stops[k + 2] if k + 2 < len(stops) else len(samples)]
    begin = next(j for j in range(stops[k], len(copy)) if copy[j] >> COIL & 1)        # the first field stop ends
    begin += sum(2 * (ONE if b else ZERO_ON + ZERO_OFF) for b in bits[:i])
    zero = [t % 2 == 0 for t in range(2 * ZERO_ON)] + [False] * 2 * ZERO_OFF          # carrier, then nothing
    one = [t % 2 == 0 for t in range(2 * ONE)]
    for t, high in enumerate(zero + one):
        copy[begin + t] = copy[begin + t] & ~(1 << COIL) | high << COIL
    bits[i:i + 2] = [0, 1]
    return until_high(copy), [bits[1:], *(fields(*m) for m in messages[k + 1:k + 2])], k


def commands(heard):
    """The fields of each command, first bit first, out of the bytes that the lane pushed (listen.pio)."""
    out = []
    while heard:
        code = heard[0] >> 1 & 7
        size, count = {READ: (3, 11), WRITE: (9, 55)}.get(code, (8, 48))
        out.append(sum((lsb_first(b, 8) for b in heard[:size]), [])[1:1 + count])
        heard = heard[size:]
    return out


@cocotb.test()
async def listen(dut):
    samples = until_high(read_samples(OUT.parent / "samples.bin"))
    stops = first_stops(samples)
    source = Payload()
    messages = [message(source) for _ in stops]
    h = await start(dut)
    h.set_ui(PIN - 16, 1)
    prog, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
    await h.load(prog, clkdiv=1, execctrl=isa.execctrl(jmp_pin=PIN, wrap_top=0),      # the loader ORs wrap_top
                 pinctrl=isa.pinctrl(set_count=0, in_base=PIN))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {COIL: PIN}))
        heard = bytearray()
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0] >> 24)
        return commands(heard)

    assert await hear(samples) == [fields(*m) for m in messages]
    damaged, expected, k = swap(samples, stops, messages)
    heard = await hear(damaged)
    assert heard[k:] == expected and heard[:k] == [fields(*m) for m in messages[:k]]
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    dut._log.info(f"{len(messages)} commands heard; in the damaged copy command {k} is not the one sent")
