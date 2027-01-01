#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""judge.py FILE ...: are these, which play.py has brought from a board, the answers in answers.txt? Exits with 0 if every one of them is right, TRACE and all results, and if
none is missing. The name of an experiment as the last argument, 2000-cuts for example: only this one counts."""
import sys
from pathlib import Path


def main():
    want = {name: more for name, _, *more in map(str.split, open(Path(__file__).with_name("answers.txt")))}
    only = [sys.argv.pop()] if sys.argv[-1] in want else list(want)
    good = len(sys.argv) > 1
    for path in sys.argv[1:]:
        said = {name: (tries, more) for name, tries, *more in map(str.split, open(path))}
        for name in only:
            tries, (trace, *results) = said.get(name, (0, ["nothing"]))
            right = sum(results[0][k:k + 8] == want[name][1][k:k + 8] for k in range(0, len(want[name][1]), 8)) if results else 0
            fine = [trace, *results] == want[name]
            good &= fine
            print(f"{path}: {name}: TRACE {trace}{'' if trace == want[name][0] else ' and not ' + want[name][0]}, {right} of {len(want[name][1]) // 8} results are right, "
                  f"asked {tries} times. {'PASS' if fine else 'FAIL'}")
    return not good


if __name__ == "__main__":
    sys.exit(main())
