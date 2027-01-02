# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction, not counted: the chip hears the recorded wire and hands the host the messages (listen.pio).

`make -C heldout listen P=swim`, after `make -C heldout run P=swim` has made the recording.
"""
import sys
from array import array
from itertools import takewhile
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_swim import ROTF, SRST, WIRE, WOTF, Message, messages  # noqa: E402

LISTEN, = asm.assemble_file(Path(__file__).with_name("listen.pio"))
EAR = 19                                                    # ui_in[3], which is only an input
COMMANDS, LOWS, BYTES = range(3)                            # the lanes


# ----------------------------------------------------------------------------------------- the recording
SENT = messages(RANDOMNESS)
RECORDING = read_samples(OUT.parent / "samples.bin")
FALLS = [i for i in range(1, len(RECORDING)) if RECORDING[i - 1] >> WIRE & 1 > RECORDING[i] >> WIRE & 1]
ANSWER = FALLS[9]                                           # ten lows wake the device up; the last is its answer


def frames():
    """For each message, its frames; for each frame, the samples at which its bits begin."""
    falls = iter(FALLS[10:])
    lengths = ([6] + [11] * (4 + m.count if m.command != SRST else 0) for m in SENT)
    found = [[[next(falls) for _ in range(bits)] for bits in message] for message in lengths]
    assert next(falls, None) is None
    return found


def level(high, samples):
    return array("I", [high << WIRE]) * samples


# ---------------------------------------------------------------------------------------------- the host
async def hear(dut, recording):
    """Play a recording to the chip. Returns the messages that the host gets, and how many parities are wrong."""
    h = await start(dut)
    h.set_ui(EAR - 16, 1)
    for lane, entry, clkdiv, bits in ((COMMANDS, "commands", 2, 6), (LOWS, "lows", 3, 32), (BYTES, "bytes", 2, 11)):
        await h.load(LISTEN, lane, entry=entry, clkdiv=clkdiv, pinctrl=isa.pinctrl(set_count=0, in_base=EAR),
                     execctrl=isa.execctrl(jmp_pin=EAR, wrap_top=0, status_sel=2, status_n=4),     # STATUS: flag 4
                     shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=0, pull_thresh=bits))
    await h.start(1 << COMMANDS | 1 << LOWS | 1 << BYTES)

    playing = cocotb.start_soon(replay(dut, h, recording, {WIRE: EAR}))
    words, more = {COMMANDS: [], BYTES: []}, True
    while more:
        more = not playing.done()
        levels = await h.read_reg(isa.REG_FLEVEL)
        for lane in words:
            if waiting := levels >> 8 * lane + 4 & 15:
                words[lane] += await h.pop(waiting, lane)
                more = True
    assert await h.read_reg(isa.REG_FDEBUG) & 0xF == 0, "a word was lost"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    return understand(words[COMMANDS], words[BYTES])


def understand(commands, rest):
    """A word is a header, 3 or 8 bits, their parity and a 1. In the lane of the bytes, a 0 at the end of a word is the
    end of a message."""
    heard, wrong, rest = [], 0, iter(rest)
    for word in commands:
        command, body = word >> 2, []
        if command != SRST:
            body = list(takewhile(lambda w: w & 1, rest))
        assert [w >> 10 for w in body] == [int(command == ROTF and i > 3) for i in range(len(body))], "the headers"
        wrong += sum((w >> 1 & 0x1FF).bit_count() % 2 for w in [word, *body])
        values = bytes(w >> 2 & 0xFF for w in body)
        heard.append(Message(command, values[0], int.from_bytes(values[1:4], "big"), values[4:]) if body
                     else Message(command))
    assert next(rest, None) is None, "bytes without a command"
    return heard, wrong


# --------------------------------------------------------------------------------------------- the tests
@cocotb.test()
async def listen(dut):
    """The recording as it is, at full speed, with the entry sequence: the host gets the messages that were sent."""
    assert await hear(dut, RECORDING) == (SENT, 0)


@cocotb.test()
async def inverted_bit(dut):
    """The start of the recording, with bit 0 of the first byte of the first write inverted. The host gets that byte
    wrong and everything else right, and one parity tells it so."""
    where, k = frames(), next(k for k, m in enumerate(SENT) if m.command == WOTF)
    begin, low = where[k][5][8], 100 if SENT[k].data[0] & 1 else 10
    copy = RECORDING[:]
    copy[begin:begin + 110] = level(0, low) + level(1, 110 - low)
    wrong = SENT[k]._replace(data=bytes([SENT[k].data[0] ^ 1]) + SENT[k].data[1:])
    assert await hear(dut, copy[ANSWER - 100:where[k + 1][0][0]]) == (SENT[:k] + [wrong], 1)


@cocotb.test()
async def refused_and_reset(dut):
    """What the recording doesn't have. In a copy of its start, every third frame is refused first and comes twice,
    and a communication reset cuts the second read off in the middle of its tenth byte. The host gets every message
    once, that one with nine bytes."""
    where, k = frames(), [k for k, m in enumerate(SENT) if m.command == ROTF][1]
    starts = [bits[0] for message in where for bits in message]
    end = dict(zip(starts, starts[1:]))
    copy, number = RECORDING[ANSWER - 100:starts[0]], 0
    for message, these in enumerate(where[:k + 2]):
        for i, bits in enumerate(these):
            if (message, i) == (k, 5 + 9):
                copy += RECORDING[bits[0]:bits[6]]
                copy += level(0, 640) + level(1, 800) + level(0, 640) + level(1, 40)      # the reset, the answer
                break
            frame, number = RECORDING[bits[0]:end[bits[0]]], number + 1
            if number % 3 == 0:
                refused, at = frame[:], bits[-1] - bits[0]
                refused[at:at + 100] = level(0, 100)
                copy += refused
            copy += frame
    cut = SENT[k]._replace(data=SENT[k].data[:9])
    assert await hear(dut, copy) == (SENT[:k] + [cut, SENT[k + 1]], 0)


@cocotb.test()
@cocotb.parametrize(length=[0.8, 1.2])
async def another_clock(dut, length):
    """The first four messages with every bit 20 % shorter or longer: the clocks on the wire need not be the chip's."""
    part = RECORDING[ANSWER - 100:frames()[4][0][0]]
    copy = array("I", (part[int(i / length)] for i in range(int(len(part) * length))))
    assert await hear(dut, copy) == (SENT[:4], 0)
