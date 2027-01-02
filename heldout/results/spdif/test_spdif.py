# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""S/PDIF: the chip sends 200 stereo frames at 48 kHz, which is one whole block of 192 and the start of the next.

A message is a subframe: a preamble, 4 auxiliary and 20 audio bits, and the bits V (validity), U (user data),
C (channel status) and P (parity). The standard is IEC 60958-3. ITU-R BS.647-3 describes the same wire, and is free.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ValueChange

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
import test as chip  # noqa: E402  test/test.py
from nandseq import asm, isa  # noqa: E402

PROGRAM = asm.assemble_file(Path(__file__).with_name("spdif.pio"))[0]
CLOCK_HZ = 36_864_000                   # 768 * 48 kHz: what an audio crystal gives
UI = 6                                  # clock cycles: 3 lane ticks of 2. A subframe is 64 UI
WIRE, WORD_CLOCK = 8, 9                 # uo_out[0], uo_out[1]
FRAMES, BLOCK = 200, 192
# The preambles, one level per UI, when the line was 0 before (BS.647-3 table 2, which calls them Z, X and Y)
PREAMBLES = {"B": "11101000", "M": "11100010", "W": "11100100"}

# The channel status says what the audio is: 192 bits for each of the two channels, bit n in frame n of the block.
# IEC 60958-3:2003, 5.2: {first bit: (bits, the values that it may have)}, lowest bit first. All other bits are 0:
# consumer use, linear PCM, mode 0, category "general", and what the standard does not define.
STATUS = {
    2: (1, (0, 1)),                                     # copyright: asserted or not
    3: (3, (0, 1)),                                     # pre-emphasis: none, or 50/15 us
    16: (4, range(16)),                                 # source number
    20: (4, range(16)),                                 # channel number, the one field that differs between the channels
    24: (4, (2,)),                                      # sampling frequency: 48 kHz
    28: (2, (0, 1, 2)),                                 # clock accuracy; 3 would say that the frame rate is not 48 kHz
    32: (4, (11,)),                                     # word length: 24 bits, as the auxiliary bits are in use
    36: (4, [n for n in range(16) if n not in (4, 14)]),        # original sampling frequency; 4 and 14 are reserved
}


class Fields:
    """The payload, taken field by field as heldout/prompt.md says."""

    def __init__(self, count):
        self.data = payload(RANDOMNESS, "spdif", count)

    def take(self, bits, allowed=None):
        size = (bits + 7) // 8
        while len(self.data) >= size:
            value = int.from_bytes(self.data[:size], "big") & ((1 << bits) - 1)
            self.data = self.data[size:]
            if allowed is None or value in allowed:
                return value
        raise ValueError("the payload is too short")


def messages():
    """[(preamble, auxiliary bits, audio, V, U, C)], every open field from the payload, in the order of the wire."""
    fields, out = Fields(16 * FRAMES), []
    value, rest = 0, [0, 0]             # the channel status field that is on the wire, and its bits still to come
    for n in range(2 * FRAMES):
        frame, second = n // 2 % BLOCK, n % 2
        aux, audio, v, u = [fields.take(bits) for bits in (4, 20, 1, 1)]
        if frame in STATUS:
            bits, allowed = STATUS[frame]
            if not second:
                value = fields.take(bits, allowed) if len(allowed) > 1 else allowed[0]
            elif frame == 20 and value:                 # the channel numbers may differ, unless they are 0
                value = fields.take(bits, range(1, 16))
            rest[second] = value
        c, rest[second] = rest[second] & 1, rest[second] >> 1
        out.append(("W" if second else "M" if frame else "B", aux, audio, v, u, c))
    return out


def word(aux, audio, v, u, c):
    """What the host sends for a subframe: the 27 bits, lowest first on the wire."""
    return aux | audio << 4 | v << 24 | u << 25 | c << 26


def parity(w):
    return w.bit_count() % 2


def levels(preamble, w):
    """What the standard wants on the line, UI by UI, when it was 0 before: BS.647-3, part 4."""
    line = [int(level) for level in PREAMBLES[preamble]]
    for bit in [*(w >> k & 1 for k in range(27)), parity(w)]:
        first = 1 - line[-1]
        line += [first, first ^ bit]
    return line


def said(preamble, aux, audio, v, u, c):
    """What the decoder must say about a subframe. It prints all 24 bits of the sample three times: "Audio" is the number
    that they are, and "Aux" and "Sample" both take the first bit on the wire for the highest."""
    sample = audio << 4 | aux
    mirrored = int(f"{sample:024b}"[::-1], 2)
    return [("preamble", f"Preamble {preamble}"), ("aux", f"Aux 0x{mirrored:x}"), ("samples", f"Audio 0x{sample:x}"),
            ("aux", f"Sample 0x{mirrored:x}"), ("validity", "E" if v else "V"), ("subcode", f"S: {u}"),
            ("chan_stat", f"C: {c}"), ("parity", f"P: {parity(word(aux, audio, v, u, c))}")]


async def record_from_word_clock(dut, h):
    """A logic analyzer that is triggered by the word clock, one lane tick before the line rises. sigrok's decoder has no
    option for the bit rate, so it measures the first pulses, and it takes idle line before them for a part of the first
    one. A real S/PDIF line is never idle."""
    while not int(dut.uo_out.value) >> (WORD_CLOCK - 8) & 1:
        await ValueChange(dut.uo_out)
    await h.record(1)


@cocotb.test()
async def spdif(dut):
    sent = messages()
    words = [word(*fields) for _, *fields in sent]
    h = await start(dut)
    await h.load(PROGRAM, clkdiv=UI // 3, execctrl=isa.execctrl(jmp_pin=WORD_CLOCK, wrap_top=0),     # 0: keep the program's wrap
                 pinctrl=isa.pinctrl(out_count=1, out_base=WIRE, set_count=2, set_base=WIRE, in_base=WIRE))
    await h.push32(words[:3])
    cocotb.start_soon(record_from_word_clock(dut, h))
    line = cocotb.start_soon(chip.capture(dut, 600 + (len(words) + 2) * 64 * UI))
    await h.start()
    await h.push32(words[3:])           # one frame, at SCK = clk / 12: a word in 384 cycles, as fast as the lane takes them
    line = [pins & 1 for pins in await line]
    await h.stop_recording()
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << 24, "the lane waits for more (TXSTALL), and no word was lost"

    # Every level, every cycle, against the standard: the lane's own first subframe, the messages, and the change that ends the last bit
    want = [level for p, w in [("W", 0), *((m[0], w) for m, w in zip(sent, words))] for level in levels(p, w) for _ in range(UI)]
    begin = line.index(1)
    assert line[begin:begin + len(want)] == want and set(line[begin + len(want):]) == {1}, "the line is not as the standard says"

    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "spdif", "wires": {"data": WIRE}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for m in sent for c, t in said(*m)))
