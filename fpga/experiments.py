#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Experiments for a board that somebody else has, and the verdict. play.py is at the board; it gets the questions, and never what would be right.

  experiments.py make DIR [-n 1000]           DIR/questions.txt, and DIR/expected.txt: the TRACE of each one on the Python model of the chip. In 20 of the questions one
                                              bit of the image is another one than in the image that the model got. The board has to say so: expected.txt knows which
  experiments.py long DIR --rtl ask_the_rtl   the same for long ones, of 30 to 160 million clock cycles each: random images that begin again where they end. Of the first 200 these are 17, and the
                                              others stop too soon or too late. The model would take an hour for each, so the TRACE is that of the chip's RTL in simulation (test/ask_the_rtl.cpp)
  experiments.py judge DIR answers.txt ...    exits with 0 if every answer is the expected one, and if just those 20 are not

TRACE has every output pin of the chip on every clock cycle of the experiment in it (docs/isa.md 14.8). The images are the random ones of the chip's lockstep test. test/one_answer.py says whether
each of them has only one right answer."""
import argparse
import hashlib
import multiprocessing
import multiprocessing.pool
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from board import LIMIT, WORDS, Chip, some
from nandseq import script  # noqa: E402 - board.py knows where it is

PLANTED = 20
CLOCK = {"seed68", "seed575", "seed1155"}   # their program reads the chip's clock TS, and for some starts of it another TRACE is the right one. They are asked, but they do not count
SECONDS = 4                                 # for a long one


def spoil(seed, words, trace):
    """The same image with one wrong bit that changes TRACE, as the model says, and with which the script still ends"""
    r = random.Random(f"planted {seed}")
    while True:
        other = list(words)
        other[r.randrange(WORDS)] ^= 1 << r.randrange(32)
        chip = Chip()
        chip.load(other)
        try:
            chip.run(pins=lambda chip: (4, 0), limit=LIMIT)
        except TimeoutError:
            continue
        if chip.dp.trace != trace:
            return other


def make(folder, n):
    with multiprocessing.Pool() as pool:
        good = list(some(n, 4, pool))
        planted = set(random.Random("which").sample(range(n), PLANTED if n >= 100 else 1))
        spoiled = dict(zip(sorted(planted), pool.starmap(spoil, [good[k] for k in sorted(planted)])))
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "questions.txt", "w") as q, open(folder / "expected.txt", "w") as e:
        for k, (seed, words, trace) in enumerate(good):
            print(f"seed{seed}", LIMIT / 40_000, "".join(f"{w:08x}" for w in spoiled.get(k, words)), file=q)
            print(f"seed{seed}", f"{trace:08x}", "planted" if k in planted else "clock" if f"seed{seed}" in CLOCK else "", file=e)
    hashes(folder, "questions.txt", "expected.txt")


def again_and_again(seed, words, trace):
    """The same image, but where it ends it begins again: as often as it takes to get to 100 million clock cycles, if each round is as long as the first. (seed, words)"""
    chip = Chip()
    chip.load(words)
    cycles = chip.run(pins=lambda chip: (4, 0), limit=LIMIT)
    end, tail = next((pc for pc in (chip.dp.pc, chip.dp.pc - 1) if words[pc] >> 28 == script.END), None), WORDS - 3
    if end is None:                         # the script has changed its own last word
        return None
    other = list(words)
    other[end] = script.JUMP << 28 | tail << 10
    other[tail:] = script.DJNZ << 28 | 0 << 10 | tail + 2, script.END << 28, 100_000_000 // cycles
    return seed, other


def ask_the_rtl(program, seed, words):
    """(seed, words, TRACE) if the RTL gives the same TRACE two times, with another clock and another host, after more than 30 million clock cycles"""
    with tempfile.NamedTemporaryFile("w") as f:
        print(f"long{seed}", SECONDS * 1000, "".join(f"{w:08x}" for w in words), file=f, flush=True)
        one, two = (subprocess.run([program, f.name, later], capture_output=True, text=True, check=True).stdout.split() for later in ("0", "7777"))
    return (seed, words, one[2], int(one[3])) if one[2] == two[2] != "busy" and int(one[3]) > 30_000_000 else None


def long(folder, program):
    with multiprocessing.Pool() as pool:
        images = filter(None, pool.starmap(again_and_again, list(some(200, 4, pool))))
    kept = [a for a in multiprocessing.pool.ThreadPool().imap(lambda image: ask_the_rtl(program, *image), images) if a]
    with open(folder / "long.txt", "w") as q, open(folder / "long-expected.txt", "w") as e:
        for seed, words, trace, _ in kept:
            print(f"long{seed}", SECONDS * 1000, "".join(f"{w:08x}" for w in words), file=q)
            print(f"long{seed}", trace, file=e)
    print(len(kept), "long ones,", sum(k[3] for k in kept), "clock cycles")
    hashes(folder, "long.txt", "long-expected.txt")


def hashes(folder, *names):
    for name in names:
        print(hashlib.sha256((folder / name).read_bytes()).hexdigest(), name)


def judge(folder, files):
    fine = True
    for path in files:
        got = {name: (int(tries), trace) for name, tries, trace, *_ in map(str.split, open(path))}
        expected = folder / ("long-expected.txt" if next(iter(got), "").startswith("long") else "expected.txt")
        want = {name: (trace, *mark) for name, trace, *mark in map(str.split, open(expected))}
        planted, clock = ({name for name in want if mark in want[name]} for mark in ("planted", "clock"))
        other = {name for name in want if name in got and got[name][1] != want[name][0]} - clock
        missing = len(want) - len(got.keys() & want.keys())
        ok = not missing and other == planted and not any(t in ("busy", "lost") for _, t in got.values())
        fine &= ok
        print(f"{path}: {len(got)} answers, {len(got.keys() - planted - clock - other)} with the right TRACE; planted mistakes found: {len(planted & other)} of {len(planted)}; "
              f"other differences: {len(other - planted)} {sorted(other - planted)[:10] or ''}; missing: {missing}; asked again: {sum(t - 1 for t, _ in got.values())}"
              f"  {'PASS' if ok else 'FAIL'}")
    sys.exit(not fine)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["make", "long", "judge"])
    p.add_argument("folder", type=Path)
    p.add_argument("answers", nargs="*")
    p.add_argument("-n", type=int, default=1000)
    p.add_argument("--rtl", help="test/ask_the_rtl.cpp, built")
    a = p.parse_args()
    if a.what == "make":
        make(a.folder, a.n)
    elif a.what == "long":
        long(a.folder, a.rtl)
    else:
        judge(a.folder, a.answers)


if __name__ == "__main__":
    main()
