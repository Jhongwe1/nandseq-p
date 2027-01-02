#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The planted mistakes of test/mutation/run_rtl_mutants.py, and the questions for a board: would a board whose chip has such a mistake be found out?

  mistakes.py plant K DIR              the chip's RTL with mistake K goes to DIR (the Makefile's WRONG=K)
  mistakes.py ask DIR [K ...]          for each mistake, or for these: how many of the questions in DIR get another TRACE from the RTL with this mistake (Verilator). DIR is
                                       what experiments.py make has written. DIR/wrong-K/expected.txt is then what a board with this chip has to say. About a minute for each
  mistakes.py zero                     a fault in the block RAMs of the chip's memory, one at a time, on a whole board in simulation: does question zero find it? Two minutes"""
import argparse
import concurrent.futures
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    """What the chip with mistake k answers, as experiments.py wants it: {question: TRACE}. None if the compiler refuses the Verilog with the mistake in it"""
    with tempfile.TemporaryDirectory() as build:
        made = subprocess.run(["make", "-s", "-C", str(ROOT / "fpga"), "BOARD=acorn", f"WRONG={k}", f"BUILD={build}", f"{build}/ask/ask"], capture_output=True, text=True)
        if made.returncode:
            if re.search(r"%Error[^:]*: \S*/src/\w+\.v:\d+:", made.stdout + made.stderr):
                return None
            sys.exit(f"mistake {k}: nothing is wrong with the Verilog, and it was not built. Is there too little memory for so many at a time?\n" + (made.stdout + made.stderr)[-1500:])
        said = subprocess.run([f"{build}/ask/ask", str(folder / "questions.txt")], capture_output=True, text=True, check=True).stdout
    return {name: trace for name, _, trace, *_ in map(str.split, said.splitlines())}


# What happens in the memory (sram.v) when a word is written
FAULTS = {"bit 5 of word 777 stays 0": "mem[addr] <= addr == 777 ? din & ~32'h20 : din;",
          "line 9 of the address stays 0 for writing": "mem[addr & 10'h1FF] <= din;",
          "bit 31 stays 1": "mem[addr] <= din | 32'h80000000;",
          "nothing is wrong": "mem[addr] <= din;"}


def zero():
    """True if question zero finds each fault, and nothing where there is none"""
    fine, text, place = True, (ROOT / "fpga" / "sram.v").read_text(), "      if (wen)      mem[addr] <= din;"
    assert text.count(place) == 1
    for name, line in FAULTS.items():
        with tempfile.TemporaryDirectory() as build:
            (Path(build) / "sram.v").write_text(text.replace(place, "      if (wen)      " + line))
            subprocess.run(["make", "-s", "-C", str(ROOT / "fpga"), "BOARD=acorn", f"BUILD={build}", f"SRAM={build}/sram.v", f"{build}/sim-rtl/board"], capture_output=True, check=True)
            board = subprocess.Popen([f"{build}/sim-rtl/board", f"{build}/port"], stdout=subprocess.DEVNULL)
            while not Path(f"{build}/port").exists():
                time.sleep(0.1)
            said = subprocess.run([sys.executable, str(ROOT / "fpga" / "zero.py"), "--port", f"{build}/port", "--patience", "40"], capture_output=True, text=True)
            board.terminate()
            board.wait()
        fine &= (said.returncode == 0) == (name == "nothing is wrong")
        print(f"{name}: " + "; ".join(x for x in said.stdout.splitlines() if not x.endswith(": right")), flush=True)
    return fine


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["plant", "ask", "zero"])
    p.add_argument("more", nargs="*")
    a = p.parse_args()
    if a.what == "zero":
        return not zero()
    if a.what == "plant":
        return plant(int(a.more[0]), Path(a.more[1]))
    folder, which = Path(a.more[0]), [int(k) for k in a.more[1:]] or range(len(MUTANTS))
    expected = [line.split() for line in open(folder / "expected.txt")]
    right, clock = {name: trace for name, trace, *mark in expected if not mark}, {name for name, *more in expected if "clock" in more}
    with concurrent.futures.ThreadPoolExecutor(max(1, (os.cpu_count() or 1) // 2)) as pool:
        for k, said in zip(which, pool.map(lambda k: ask(folder, k), which)):
            what = "the compiler refuses it"
            if said:
                seen = [name for name in right if said[name] != right[name]]
                what = f"{len(seen)} of {len(right)} questions see it" + (f", {sum(t == 'busy' for t in said.values())} do not end" if "busy" in said.values() else "")
                (folder / f"wrong-{k}").mkdir(exist_ok=True)
                (folder / f"wrong-{k}" / "expected.txt").write_text("".join(f"{name} {trace}{' clock' if name in clock else ''}\n" for name, trace in said.items()))
            print(f"{k}: {what}: {MUTANTS[k][1]}{': ' + ' '.join(seen) if said and len(seen) < 10 else ''}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
