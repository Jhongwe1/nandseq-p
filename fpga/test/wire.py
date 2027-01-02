#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""wire.py: what if the wire to the board gets a character wrong that nobody reads back? These are the 17 that reset the chip and start the script. On a whole board in simulation each bit of each of them is wrong once,
and each of them gets lost once: 153 ways. Does play.py notice it and ask again, does nothing happen, or does a chip that is right give another TRACE? Three minutes on ten cores.

The question is seed174. It is short, and its TRACE is another one if the chip was not reset after the question before it, seed0. Exits with 0 if a wrong place for the script to start, in GO, is all that play.py does not
notice"""
import argparse
import collections
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "fpga"))
import play  # noqa: E402
from board import experiment  # noqa: E402

LETTERS, GO = "ORO\n", play.GO + "\n"
WAYS = [(k, bit) for k in range(len(LETTERS + GO)) for bit in [*range(8), None]]       # which character, and which of its bits. None: it gets lost
START = range(len(LETTERS + GO) - 4, len(LETTERS + GO) - 1)                             # the last three digits of GO say where the script starts
JOBS = os.cpu_count() or 1


class Raw(str):
    """Goes over the wire as it is, also if it is no character"""

    def encode(self, *_):
        return str.encode(self, "latin-1")


class Wire(play.Port):
    """A serial port that gets one of these characters wrong, the first time that it is sent"""
    way, seen = None, 0

    def exchange(self, text, lines, seconds=5):
        if self.way and text in (LETTERS, GO):
            k, self.seen = self.way[0] - self.seen, self.seen + len(text)
            if 0 <= k < len(text):
                text = Raw(text[:k] + ("" if self.way[1] is None else chr(ord(text[k]) ^ 1 << self.way[1])) + text[k + 1:])
        return super().exchange(text, lines, seconds)


def ask(port, image, want):
    for tries in range(1, 21):
        try:
            return "another TRACE" if play.question(port, image, 0.5) != want else "asked again" if tries > 1 else "nothing happens"
        except play.Lost:
            play.calm(port)
    return "never an answer"


def board(build, k):
    """One of the boards, and its part of the ways"""
    path, said = f"{build}/port{k}", {}
    it = subprocess.Popen([f"{build}/sim-rtl/board", path], stdout=subprocess.DEVNULL)
    try:
        while not Path(path).exists():
            time.sleep(0.1)
        port = play.ready(argparse.Namespace(port=path, patience=40, mhz=40))
        play.find(port, True)
        for way in WAYS[k::JOBS]:
            port.way = None
            assert ask(port, *FIRST) == "nothing happens"
            port.way, port.seen = way, 0
            said[way] = ask(port, *QUESTION)
    finally:
        it.terminate()
        it.wait()
    return said


def main():
    said = {}
    with tempfile.TemporaryDirectory() as build:
        subprocess.run(["make", "-s", "-C", str(ROOT / "fpga"), "BOARD=acorn", f"BUILD={build}", f"{build}/sim-rtl/board"], capture_output=True, check=True)
        with ThreadPoolExecutor(JOBS) as pool:
            for some in pool.map(lambda k: board(build, k), range(JOBS)):
                said |= some
    for k, character in enumerate(LETTERS + GO):
        what = collections.defaultdict(list)
        for bit in [*range(8), None]:
            what[said[k, bit]].append("lost" if bit is None else str(bit))
        print(f"{'GO   ' if k >= len(LETTERS) else 'reset'} {character!r:5} " + "; ".join(f"{how}: {' '.join(bits)}" for how, bits in what.items()))
    print(f"{len(WAYS)} ways: " + ", ".join(f"{n} {how}" for how, n in collections.Counter(said.values()).most_common()))
    return not {k for (k, _), how in said.items() if how not in ("nothing happens", "asked again")} <= set(START)


play.Port = Wire
FIRST, QUESTION = (("".join(f"{w:08x}" for w in words), f"{trace:08x}") for _, words, trace in map(experiment, (0, 174)))
if __name__ == "__main__":
    sys.exit(main())
