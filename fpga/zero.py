#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""zero.py [--port /dev/ttyAMA0]: question zero. Is the bitstream what it should be? It comes before all other questions, next to the board, and it knows the right answers:

  ID        the chip says who it is, and that it has 1,024 words of memory
  memory    all of them are written and read back: 55555555, then AAAAAAAA, then 1,024 random ones. So each bit has been 0 and 1, and no word can be another one's place
  END       the smallest script is this one command. It runs for four clock cycles and no pin moves, so TRACE is the fourth number of xorshift32 after 1 (docs/isa.md 14.8):
            42021, 4080601, 9dcca8c5, 1255994f. One can work that out by hand

If something is wrong here, then it is the bitstream or the tools that made it, and it says nothing about the chip. Exits with 1.
The wire may fail: if an answer is too short, or not the same bits are wrong each time, it is asked again, at most 20 times, and the line says how often."""
import argparse
import random
import sys

from play import GO, READ, SIZE, TRACE, WRITE, Lost, ask, calm, find, last, options, ready

ID, WORDS, END, FOURTH = "078000000000", 1024, 0, 0x1255994F             # END as a word is 00000000 (docs/isa.md 14.4)
r = random.Random("question zero")
PATTERNS = {"55555555": [0x55555555] * WORDS, "AAAAAAAA": [0xAAAAAAAA] * WORDS, "random": [r.getrandbits(32) for _ in range(WORDS)]}


def again(port, lines, right):
    """Asks until `right` likes the last answer. (how often, what is wrong each time)"""
    always = None
    for tries in range(1, 21):
        try:
            wrong = right([ask(port, line) for line in lines][-1])
        except Lost:
            calm(port)
            continue
        if not wrong:
            return tries, {}
        always = wrong if always is None else {k: always[k] & v for k, v in wrong.items() if always.get(k, 0) & v}
        if tries == 5 and always:
            break
    return tries, always


def main():
    p = options(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    a = p.parse_args()
    port = ready(a)
    find(port, not a.slow)
    port.exchange("OR", 0)
    good = True

    def say(what, lines, right):
        nonlocal good
        tries, wrong = again(port, lines, right)
        good &= wrong == {}
        bad = "never an answer" if wrong is None else "" if wrong == {} else f"{sum(v.bit_count() for v in wrong.values())} bits are wrong each time: " + ", ".join(
            f"{k} {v:08x}" for k, v in list(wrong.items())[:4])
        print(f"{what}: {bad or 'right'}{f', asked {tries} times' if tries > 1 else ''}", flush=True)

    def number(want):
        return lambda said: {"it says otherwise by": last(said) ^ want} if last(said) != want else {}

    say("ID 4e530200", [ID], number(0x4E530200))
    say("1,024 words of memory", [SIZE], number(WORDS))
    for name, words in PATTERNS.items():
        text = "".join(f"{w:08x}" for w in words)
        say(f"memory, {name}", [WRITE + text, READ + "0" * len(text)], lambda said: {
            f"word {k}": x for k, w in enumerate(words) if (x := int(said[len(READ) + 8 * k:][:8], 16) ^ w)})
    say("TRACE after END", [f"090000{END:08x}", GO, TRACE], number(FOURTH))
    port.exchange("OR", 0)
    print("question zero:", "PASS" if good else "FAIL. This bitstream is not what it should be")
    return not good


if __name__ == "__main__":
    sys.exit(main())
