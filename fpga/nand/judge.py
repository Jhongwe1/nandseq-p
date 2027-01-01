#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""judge.py FILE ...: are these, which play.py has brought from a board, the answers in answers.txt? Exits with 0 if every one of them is right, TRACE and all results, and if
none is missing. The question of zero.txt comes first, and it is judged with --zero."""
import argparse
import sys
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+")
    p.add_argument("--zero", action="store_true", help="it is the question of zero.txt: answers-zero.txt")
    p.add_argument("--wrong-flash", action="store_true", help="the flash in the bitstream had the planted mistake. So they have to be those in answers-wrong-flash.txt")
    p.add_argument("--only", action="append", help="the name of an experiment, 2000-cuts for example. The others may be missing")
    a = p.parse_args()
    answers = Path(__file__).with_name("answers-zero.txt" if a.zero else "answers-wrong-flash.txt" if a.wrong_flash else "answers.txt")
    want = {name: more for name, _, *more in map(str.split, open(answers))}
    good = True
    for path in a.files:
        said = {name: (tries, more) for name, tries, *more in map(str.split, open(path))}
        for name in a.only or want:
            tries, more = said.get(name, (0, ["nothing"]))             # "busy" and "lost" come without results
            trace, results = [*more, ""][:2]
            words = range(0, len(want[name][1]), 8)
            right = sum(results[k:k + 8] == want[name][1][k:k + 8] for k in words)
            fine = [trace, results] == want[name]
            good &= fine
            print(f"{path}: {name}: TRACE {trace}{'' if trace == want[name][0] else ' and not ' + want[name][0]}, {right} of {len(words)} results are right, asked {tries} times. "
                  f"{'PASS' if fine else 'FAIL'}")
    return not good


if __name__ == "__main__":
    sys.exit(main())
