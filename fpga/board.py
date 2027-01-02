#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Talks to the board over its USB cable (text_host.v). It needs nothing but Python.

  board.py id                 finds the board, and asks the chip who it is. It disturbs nothing that is going on
  board.py random [N]         N random experiments, 1,000 if nothing is said: each runs on the chip and on the Python model, and TRACE has to be the
                              same. TRACE has every output pin on every clock cycle of the experiment in it. The sockets lose their supply, and
                              nothing has to be connected. A few programs read the chip's clock, and have more than one right answer. They do not count
  board.py O|N|S|I|L          who gets the chip's pins and a supply: nobody, the NAND, the SPI flash, the EEPROM, or the SPI flash of another
                              controller. It stays like that until the next letter, or until the board loses its power

--port /dev/... if there is more than one board."""
import argparse
import glob
import itertools
import multiprocessing
import random
import sys
import time
from pathlib import Path

from port import FAST, SLOW, Port

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from nandseq import host, isa, randimage  # noqa: E402
from nandseq.dataplane import Chip  # noqa: E402

ID, WORDS = 0x4E530200, 1024

class Board:
    """The chip behind a port, by frames (docs/info.md)"""

    def __init__(self, port):
        self.port = port

    def say(self, letters):
        self.port.exchange(letters, 0)

    def frame(self, data):
        """One frame. Returns what MISO said"""
        line = self.port.exchange(data.hex() + "\n", 1).strip()
        try:
            answer = bytes.fromhex(line)
        except ValueError:
            answer = b""
        if len(answer) != len(data):
            raise OSError(f"{len(data)} bytes were sent, and this came back: {line[:60]!r}")
        return answer

    def read(self, reg):
        return host.words_from_reply(self.frame(host.read_regs(reg)), 2)[0]

    def quiet(self):
        """Ends a line that somebody else has left open, and forgets what comes back. That changes nothing at the pins of the chip"""
        self.port.exchange("\n", 0)
        time.sleep(0.05)
        self.port.drop()

    def tune(self, seconds=0.5):
        """Finds the rate of the board. After X it stays fast until the board is reset, and whoever has talked to it before may have said X. In slow text a fast board
        hears nothing but bytes of 00h and 80h, and ignores them. So the slow rate comes first. True: somebody answers"""
        question = host.read_regs(isa.REG_ID).hex() + "\n"
        for baud in (SLOW, FAST):
            self.port.rate(baud)
            self.quiet()
            try:
                if len(self.port.exchange(question, 1, seconds).strip()) == len(question) - 1:
                    return True
            except TimeoutError:
                pass
        return False

    def begin(self):
        """Resets the chip, and takes its pins and all supplies away. Returns how many lanes the chip has"""
        self.say("OR")
        time.sleep(0.01)
        return 4 - (self.frame(host.read_regs(isa.REG_ID))[0] & 0xF).bit_count()        # the status: a lane that is not there reads as full

    def faster(self):
        self.say("X")
        time.sleep(0.05)                    # an adapter may still have it when the PC thinks that it is on its way
        self.port.rate(FAST)

    def trace(self, words, seconds=5):
        """Resets the chip, runs an image, and returns TRACE"""
        self.say("R")
        self.frame(host.buf_write(0, words))
        self.frame(host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO))
        end = time.monotonic() + seconds
        while self.read(isa.REG_SCRIPT_CTRL) & isa.SCRIPT_RUN:
            if time.monotonic() > end:
                raise TimeoutError("the script does not end")
        return self.read(isa.REG_TRACE)


# ------------------------------------------------------------------ random experiments
LIMIT = 20_000                              # clock cycles
LATE = 338                                  # clock cycles from GO to CS# high. A script starts with the last bit of GO, and text_host.v takes CS# high when the end of the line is there, one character later


def answer(words, lanes=isa.LANES, ts=0):
    """The TRACE that a board has to give, at 1,000,000 baud. A program can see that CS# is still low when it starts"""
    chip, levels = Chip(lanes=lanes), itertools.chain([(0, 0)] * LATE, itertools.repeat((4, 0)))
    chip.core.ts = ts
    chip.load(words)
    chip.run(pins=lambda chip: next(levels), limit=3 * LIMIT)
    return chip.dp.trace


def some_answers(words, lanes, n=200):
    """The TRACEs that come out if the clock TS of the chip starts somewhere else each time, as on a board"""
    return {answer(words, lanes, random.Random(k).randrange(6_000_000, 10_000_000)) for k in range(n)}


def wires(r, hold):
    """The levels of the host's SPI port for each clock cycle, as noise: each level stays for so many cycles"""
    while True:
        level = r.getrandbits(3), 0
        for _ in range(r.randint(*hold)):
            yield level


def frames(r):
    """The same as they are when somebody asks again and again whether the script is still at work (text_host.v: SCK is clk/8)"""
    yield from [(4, 0)] * r.randrange(600)
    while True:
        for byte in host.read_regs(isa.REG_SCRIPT_CTRL):
            for k in range(7, -1, -1):
                for sck in (0, 1):
                    yield from [((byte >> k & 1) << 1 | sck, 0)] * 4
        yield from [(4, 0)] * r.randrange(20, 4000)


def experiment(seed, lanes=isa.LANES):
    """The image of a seed and the TRACE that a board has to give: (seed, words, trace). None if it takes too long, or if TRACE is not the same for six hosts: the
    program of a lane can read the clock (TS) and the pins of the host's SPI port, and on a board both depend on the PC. Six are not all: see test/one_answer.py"""
    words = randimage.random_image(random.Random(seed), WORDS, lanes)
    r, traces = random.Random(~seed), set()
    for ts, levels in ((0, itertools.repeat((4, 0))), (r.getrandbits(31) | 1 << 31, frames(r)), (r.getrandbits(31), frames(r)), (r.getrandbits(23), wires(r, (4, 4))),
                       (r.getrandbits(32), wires(r, (3, 40))), (r.getrandbits(32), wires(r, (1, 1)))):
        chip = Chip(lanes=lanes)
        chip.core.ts = ts
        chip.load(words)
        try:
            chip.run(pins=lambda chip: next(levels), limit=LIMIT)
        except TimeoutError:
            return None
        traces.add(chip.dp.trace)
        if len(traces) > 1:
            return None
    return seed, words, answer(words, lanes)


def compare(board, experiments, say=print, lanes=isa.LANES):
    """Runs them. Returns how many there were, and the seeds whose TRACE was another one, if they have only one right answer"""
    n, wrong = 0, []
    for seed, words, want in experiments:
        got, n = board.trace(words), n + 1
        if got != want and len(some_answers(words, lanes)) > 1:
            say(f"seed {seed}: its program reads the clock, and it has more than one right answer. So it does not count")
        elif got != want:
            wrong.append(seed)
            say(f"seed {seed}: TRACE is {got:08x} on the board, and {want:08x} on the model")
        if n % 100 == 0:
            say(f"{n} experiments, {len(wrong)} wrong")
    return n, wrong


def some(count, lanes, pool):
    """So many experiments, from the seed 0 on"""
    seeds = ((seed, lanes) for seed in range(1 << 30))
    while count > 0:
        for e in pool.starmap(experiment, [next(seeds) for _ in range(64)]):
            if e and count > 0:
                count -= 1
                yield e


# ------------------------------------------------------------------ the command line
def find(path=None):
    """The board: the one serial port behind which a chip says who it is"""
    paths = [path] if path else sorted(glob.glob("/dev/cu.usb*") + glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyAMA0"))
    for path in paths:
        try:
            board = Board(Port(path))
            if board.tune() and board.read(isa.REG_ID) == ID:
                return board
        except (OSError, TimeoutError):
            pass
    sys.exit(f"no chip answers at {', '.join(paths) or 'any serial port: none is there'}. Is the bitstream in the FPGA? Then LED 0 is on")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["id", "random", *"ONSIL"], metavar="id|random|O|N|S|I|L")
    p.add_argument("n", type=int, nargs="?", default=1000)
    p.add_argument("--port")
    a = p.parse_args()
    board = find(a.port)
    if a.what == "id":
        print(f"{board.port.path}: ID {ID:08x}, BUF has {board.read(isa.REG_DP_INFO)} words")
    elif a.what == "random":
        lanes = board.begin()
        board.faster()
        with multiprocessing.Pool() as pool:
            n, wrong = compare(board, some(a.n, lanes, pool), lanes=lanes)
        print(f"{n} random experiments, {n - len(wrong)} with the same TRACE as on the model" + (f". Not these seeds: {wrong[:20]}" if wrong else ""))
        board.say("R")
        sys.exit(bool(wrong))
    else:
        board.say(a.what)


if __name__ == "__main__":
    main()
