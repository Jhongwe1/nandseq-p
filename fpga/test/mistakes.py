#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The planted mistakes of test/mutation/run_rtl_mutants.py, and the questions for a board: would a board whose chip has such a mistake be found out?

  mistakes.py plant K DIR              the chip's RTL with mistake K goes to DIR (the Makefile's WRONG=K)
  mistakes.py ask DIR [K ...]          for each mistake, or for these: how many of the questions in DIR get another TRACE from the RTL with this mistake (Verilator). DIR is
                                       what experiments.py make has written. DIR/wrong-K/expected.txt is then what a board with this chip has to say. About a minute for each"""
import argparse
import concurrent.futures
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "test" / "mutation"))
from run_rtl_mutants import MUTANTS  # noqa: E402


def plant(k, folder):
    rule, name, file, right, wrong, *_ = MUTANTS[k]
    shutil.copytree(ROOT / "src", folder, dirs_exist_ok=True, copy_function=shutil.copyfile)
    text = (folder / file).read_text()
    assert text.count(right) == 1, name
    (folder / file).write_text(text.replace(right, wrong))


def ask(folder, k):
    """What the chip with mistake k answers, as experiments.py wants it: {question: TRACE}. None if the compiler refuses it"""
    with tempfile.TemporaryDirectory() as build:
        made = subprocess.run(["make", "-s", "-C", str(ROOT / "fpga"), "BOARD=acorn", f"WRONG={k}", f"BUILD={build}", f"{build}/ask/ask"], capture_output=True, text=True)
        if made.returncode:
            return None
        said = subprocess.run([f"{build}/ask/ask", str(folder / "questions.txt")], capture_output=True, text=True, check=True).stdout
    return {name: trace for name, _, trace, *_ in map(str.split, said.splitlines())}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["plant", "ask"])
    p.add_argument("more", nargs="+")
    a = p.parse_args()
    if a.what == "plant":
        return plant(int(a.more[0]), Path(a.more[1]))
    folder, which = Path(a.more[0]), [int(k) for k in a.more[1:]] or range(len(MUTANTS))
    right = {name: trace for name, trace, *planted in map(str.split, open(folder / "expected.txt")) if not planted}
    with concurrent.futures.ThreadPoolExecutor(max(1, (os.cpu_count() or 1) // 2)) as pool:
        for k, said in zip(which, pool.map(lambda k: ask(folder, k), which)):
            what = "the compiler refuses it"
            if said:
                seen = [name for name in right if said[name] != right[name]]
                what = f"{len(seen)} of {len(right)} questions see it" + (f", {sum(t == 'busy' for t in said.values())} do not end" if "busy" in said.values() else "")
                (folder / f"wrong-{k}").mkdir(exist_ok=True)
                (folder / f"wrong-{k}" / "expected.txt").write_text("".join(f"{name} {trace}\n" for name, trace in said.items()))
            print(f"{k}: {what}: {MUTANTS[k][1]}{': ' + ' '.join(seen) if said and len(seen) < 10 else ''}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
