#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""one_answer.py DIR [--slow] [--every] [--wrong 28]: has each question in DIR/questions.txt only one right answer on a board? With --wrong: for the chip with this planted mistake
one_answer.py --nand 201-cuts                         the same for an experiment of ../nand/

Two things are never the same on a board. The chip's clock TS counts from the reset on, so each time it stands somewhere else when a script starts. And play.py looks at some moment or other whether the script
has ended. A program in the chip can read TS, and the pins of the host's SPI port. So here the chip is simulated, and these values are unknown. What depends on an unknown value is unknown, too. If no bit of
TRACE is unknown at the end, then no host and no start of the clock can change it. That is a proof and not a sample. It takes two minutes, and needs Yosys and Icarus Verilog.

In Verilog an `if` takes an unknown value for a no, and that could hide something. So Yosys makes multiplexers of every `if` and `case`, also of those in registers and memories, and a multiplexer says that it
does not know.

The few that are left are asked again, and less is unknown. --every does the last ones: each start of the clock from 0.16 to 0.26 seconds after the reset, one after the other, with the chip's RTL (Verilator).
That takes an hour. --slow: for a serial port at 115,200 baud. Exits with 0 if only the questions that do not count (experiments.py, CLOCK) have more than one answer, or are left.

--nand: with the flash at the chip's pins, and what the image does not write in the memory is unknown as well. 201-cuts takes five minutes, 2000-cuts an hour, and every-bit four. million-cuts is the program of
2000-cuts with six other numbers in it"""
import argparse
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "fpga"))
from board import LATE, WORDS  # noqa: E402
from experiments import CLOCK  # noqa: E402
from mistakes import plant  # noqa: E402

TOP, HERE, JOBS = "tt_um_jhongwe1_nandseq", Path(__file__).resolve().parent, os.cpu_count() or 1
CHIP = [f"{name}.v" for name in ("project", "nandseq_core", "nandseq_lane", "nandseq_host_spi", "nandseq_fifo", "nandseq_dp", "nandseq_feed", "nandseq_drain", "nandseq_sniff", "nandseq_script")]
YOSYS = ("read_verilog -lib {src}/sram_bb.v; read_verilog {files}; chparam -set LANES 4 -set BUF_AW 10 " + TOP + "; hierarchy -check -top " + TOP + "; proc; flatten; opt_expr; opt_clean; pmuxtree; "
         "memory -nomap; memory_map; bmuxmap; demuxmap; pmuxtree; dffunmap; opt_expr; opt_clean; write_verilog -noattr {out}")
# clock cycles from GO to CS# high; before which one play.py cannot have said anything more; and where TS can be when GO is written, for --every.
# At 1,000,000 baud a character takes 400 clock cycles. play.py waits for the whole answer to GO, which is three characters more, and its next byte needs two: 2,001 in the board's RTL, for a computer that needs
# no time at all. Python needs more than a microsecond. The image takes 6.5 million to get there and back, and play.py asks again if GO comes more than 3.9 million later than that
FAST = (LATE, 2050, (6_500_000, 10_500_000))
SLOW = (3408, 16500, (56_900_000, 60_900_000))
EDGE, SAMPLE = 8, 100_000                               # CS# may go high so many clock cycles sooner or later, as the two clocks are not the same. --every tries both with so many starts
EVERY = {"seed279", "seed680", "seed779", "seed1056", "seed1132"}        # --every has been done for these: one answer each, at both rates
OPEN = ("`verilator_config\n" + "".join(f'public_flat_rw -module "{module}*" -var "{var}"\n' for module, var in (
    ("nandseq_core", "ts_q"), ("nandseq_dp", "run"), ("nandseq_dp", "trace_q"), ("fpga_block_ram", "mem"))))


def run(*command):
    return subprocess.run([str(c) for c in command], capture_output=True, text=True, check=True).stdout


def build(work, src, *flash):
    """The chip, and what its programs see of the three pins of the host is an input of its own: `seen`. The SPI port itself is not unknown: a host that said anything could also stop the script. That one
    which only reads changes nothing is proven in formal/ (P8)"""
    text = (src / "project.v").read_text()
    for old, new in ((".ui_in(ui_in), .uio_in(uio_in)", ".ui_in({ui_in[7:3], seen}), .uio_in(uio_in)"), ("    input  wire [7:0] ui_in,", "    input  wire [2:0] seen,\n    input  wire [7:0] ui_in,")):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    (work / "project.v").write_text(text)
    run("yosys", "-q", "-p", YOSYS.format(src=src, files=" ".join(map(str, [work / "project.v", *(src / name for name in CHIP[1:])])), out=work / "chip.v"))
    run("iverilog", "-g2012", *["-DNAND"] * bool(flash), "-s", "one_answer", "-o", work / "sim", HERE / "one_answer.v", work / "chip.v", *flash)


def simulate(work, lines, *options):
    """What TRACE is, and after how many clock cycles: {question: [(TRACE or "unknown", cycles), ...]}"""
    parts = [lines[k::JOBS] for k in range(JOBS) if lines[k::JOBS]]
    for k, part in enumerate(parts):
        (work / f"part{k}").write_text("".join(part))
    said = {}
    with ThreadPoolExecutor(JOBS) as pool:
        for text in pool.map(lambda k: run("vvp", work / "sim", f"+questions={work}/part{k}", *options), range(len(parts))):
            for name, trace, cycles in map(str.split, text.splitlines()):
                said.setdefault(name, []).append((trace, int(cycles)))
    assert said.keys() == {line.split()[0] for line in lines}
    return said


def every(work, src, lines, late, first, end):
    """{question: {TRACE: how often}} with each start of the clock, and with some also if CS# goes high EDGE clock cycles sooner or later"""
    (work / "open.vlt").write_text(OPEN)
    run("verilator", "--cc", "--exe", "--build", "-j", "4", "-O3", "--x-assign", "fast", "--x-initial", "fast", "--no-assert", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", TOP, work / "open.vlt",
        "-GLANES=4", "-GBUF_AW=10", "-CFLAGS", "-O2", "-DSIM", "-Mdir", work / "every", "-o", "every", HERE / "every_start.cpp", ROOT / "fpga/sram.v", *(src / name for name in CHIP))
    said, step = {line.split()[0]: {} for line in lines}, (end - first) // 16
    for k, line in enumerate(lines):
        (work / f"one{k}").write_text(line)
    jobs = [(work / f"one{k}", *more) for k in range(len(lines)) for more in [*((late, a, a + step) for a in range(first, end, step)), *((late + edge, first, first + SAMPLE) for edge in (-EDGE, EDGE))]]
    with ThreadPoolExecutor(JOBS) as pool:
        for text in pool.map(lambda job: run(work / "every/every", *job), jobs):
            name, _, never, *traces = text.split()
            for trace, count, _ in (t.split(":") for t in [*traces, f"never:{never}:0"] if not t.startswith("never:0:")):
                said[name][trace] = said[name].get(trace, 0) + int(count)
    assert all(sum(s.values()) == end - first + 2 * SAMPLE for s in said.values())
    return said


def with_the_flash(name):
    """True if TRACE of this experiment is known, and if it is the one in nand/answers.txt"""
    nand = ROOT / "fpga/nand"
    image, = (line.split()[2] for file in ("zero.txt", "questions.txt") for line in open(nand / file) if line.split()[0] == name)
    want, = (line.split()[2] for file in ("answers-zero.txt", "answers.txt") for line in open(nand / file) if line.split()[0] == name)
    with tempfile.TemporaryDirectory() as work:
        build(Path(work), ROOT / "src", nand / "nand.v")
        (trace, cycles), = simulate(Path(work), [f"{name} 0 {image.ljust(8 * WORDS, 'x')}\n"], "+limit=100000000")[name]
    print(f"{name}: with any host, any start of the clock, and anything in the rest of the memory TRACE is {trace} after {cycles:,} clock cycles. " + ("That is the answer" if trace == want else f"NOT {want}"))
    return trace == want


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder", type=Path, nargs="?")
    p.add_argument("--nand", metavar="NAME")
    p.add_argument("--slow", action="store_true")
    p.add_argument("--every", action="store_true")
    p.add_argument("--wrong", type=int, metavar="K")
    a = p.parse_args()
    if a.nand:
        return not with_the_flash(a.nand)
    if not a.folder:
        p.error("which folder?")
    late, soon, starts = SLOW if a.slow else FAST
    edges = [f"+early={late - EDGE}", f"+late={late + EDGE}"]
    left = {line.split()[0]: line for line in open(a.folder / "questions.txt")}
    key = a.folder / "expected.txt" if a.wrong is None else a.folder / f"wrong-{a.wrong}/expected.txt"
    expected = {name: (trace, mark) for name, trace, *mark in map(str.split, open(key))}
    good, shown = True, 0

    def done(answers, how):
        """These have one answer only. Is it the right one? (Another one, if the question is a spoiled one)"""
        nonlocal good, shown
        wrong = [name for name, trace in answers.items() if (trace == expected[name][0]) == ("planted" in expected[name][1])]
        good &= not wrong
        shown += len(answers)
        for name in answers:
            del left[name]
        print(f"{len(answers):5d}  {how}" + (f". NOT THE RIGHT ANSWER: {wrong}" if wrong else ""), flush=True)

    def known(*options):
        """Those for which the simulation knows TRACE"""
        return {name: trace for name, ((trace, _),) in simulate(work, list(left.values()), *edges, *options).items() if trace != "unknown"}

    with tempfile.TemporaryDirectory() as work:
        work, src = Path(work), ROOT / "src"
        if a.wrong is not None:
            src = work / "src"
            plant(a.wrong, src)
        build(work, src)
        # is it awake? If nobody knew the pins from the first clock cycle on, seed151 could have two answers
        if "seed151" in left and simulate(work, [left["seed151"]], "+early=1")["seed151"][0][0] != "unknown":
            sys.exit("seed151 looks at the pins of the host, and this has not noticed it")
        print("questions with one answer only, and for what:")
        done(known(), f"any host from clock cycle {late - EDGE:,} on, so also one that takes CS# high a little sooner or later. Any start of the clock")
        done(known(f"+look={soon}"), f"any host that waits for the answer to GO, as play.py does: before clock cycle {soon:,} it can say nothing. Any start of the clock")
        quiet = simulate(work, list(left.values()), *edges, "+look=1000000") if left else {}
        one = {}
        for name, ((trace, cycles),) in quiet.items():
            if trace != "unknown" and cycles > soon:            # only the host matters, and it can say something before the end. Each clock cycle on which its first look can begin, in pieces
                size = (cycles - soon) // JOBS + 1
                with ThreadPoolExecutor(JOBS) as pool:
                    (work / "one").write_text(left[name])
                    said = "".join(pool.map(lambda at: run("vvp", work / "sim", f"+questions={work}/one", *edges, "+frame", f"+look={at}", f"+last={at + size - 1}"), range(soon, cycles + 1, size)))
                if {line.split()[1] for line in said.splitlines()} == {trace}:
                    one[name] = trace
        done(one, "each clock cycle on which the first look of play.py can begin, one after the other, and any start of the clock")
        if a.every:
            said = every(work, src, list(left.values()), late, *starts) if left else {}
            done({name: next(iter(t)) for name, t in said.items() if len(t) == 1}, f"each start of the clock from {starts[0]:,} to {starts[1] - 1:,}, one after the other, before the host can say anything")
            for name in left:
                most = sorted(said[name].items(), key=lambda t: -t[1])
                print(f"{name} has {len(most)} answers: {most[0][0]} in {100 * most[0][1] / sum(said[name].values()):.4f} % of the starts, {', '.join(t for t, _ in most[1:4])} ...")
    print(f"{shown} of {len(expected)} have one answer only. " + (f"Left: {' '.join(sorted(left))}" if left else "None is left"))
    if not a.every and left.keys() & EVERY:
        print(f"{' '.join(sorted(left.keys() & EVERY))}: one answer, too, if each start of the clock is tried: --every")
    return not good or not left.keys() <= CLOCK | (set() if a.every else EVERY)


if __name__ == "__main__":
    sys.exit(main())
