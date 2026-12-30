#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The table of README.md, from the published files. Python 3.9 or newer, standard library only.

  python3 heldout/results/table.py            print the table
  python3 heldout/results/table.py --check    does README.md have exactly this table?
  python3 heldout/results/table.py --names    the protocols that have a result, as a JSON list, for the CI

Verdict and attempt come from the last line of attempts.jsonl, the clock from plan.json, the number of instructions
from the .pio file, assembled, and the minutes from sessions.csv: when session.sh began and ended each session. Each
program of a .pio file runs on a lane of its own.

What the host sends for a message is counted, not copied: `sizes` below reads the messages from expected.txt, which is
what sigrok read from the pins, and says how many bits the host has to send for each. Together that must be the number
of bits that the host did send, as harness.py has logged it. Only the words in WHAT are written by hand.
"""
import csv
import datetime
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "sw"), str(HERE.parent)]
from draw import draw  # noqa: E402
from nandseq import asm  # noqa: E402

# what it is; what one message is; how the listener heard the recording
WHAT = {
    "stepper_motor": ("stepper motor drivers", "steps", "yes"),
    "wiegand": ("card readers at doors", "cards", "yes"),
    "aud": ("the trace port of SuperH chips", "jumps", "at 1/3 speed"),
    "dali": ("lamps in buildings", "commands", "yes"),
    "em4305": ("RFID tags in pets: the reader", "commands", "yes"),
    "jtag": ("the debug port of most chips", "scans", "at 1/8 speed"),
    "usb_signalling": ("USB at low speed: keyboards, mice", "packets", "at 1/4 speed"),
    "ieee488": ("GPIB: laboratory instruments", "transfers", "yes"),
}


def sizes(name, said):
    """How many bits the host sends for each message, from what sigrok said about it: [(class, text)]."""
    def count(cls, start=""):
        return sum(c == cls and t.startswith(start) for c, t in said)
    if name == "stepper_motor":                     # sigrok reports a step when the next one comes: all but the last
        return [1] * (count("position") + 1)
    if name == "wiegand":                           # 26 bits, in a FIFO word of 32
        return [32] * count("state", "26 bits ")
    if name == "aud":                               # the address; the chip finds out how many bits of it to send
        return [32] * count("dest")
    if name == "dali":                              # two bytes; the lamps' answers are "Reply: .."
        return [16] * (count("raw", "Raw data: ") // 2)
    if name == "em4305":                            # the bits after the first "0" name the command: Read Word, Write Word, others
        commands = "".join({"first_field_stop": "|", "bit_value": t}.get(c, "") for c, t in said).split("|")[1:]
        return [{"0100": 16, "0010": 56}.get(c[:4], 48) for c in commands]
    if name == "ieee488":                           # three addresses and four data bytes
        return [56] * count("eoi")
    if name == "usb_signalling":                    # all bits of the packet but the 8 of SYNC
        packets = "".join({"sop": "|", "bit": "."}.get(c, "") for c, _ in said).split("|")[1:]
        return [len(p) - 8 for p in packets]
    if name == "jtag":                              # a header, the bits in whole bytes, and a byte to end a scan that rests in Pause
        out = []
        for c, t in said:
            if c == "bitstring-tdi":
                out.append(8 + (int(re.search(r"(\d+) bits$", t)[1]) + 7) // 8 * 8)
            elif c.startswith("pause-"):
                out[-1] += 8
        return out
    raise KeyError(name)


def minutes(name, attempts):
    """How long the session took. Every attempt must lie in it."""
    with open(HERE / "sessions.csv", newline="") as f:
        times = [r[1:] for r in csv.reader(f) if r[0] == name]
    assert len(times) == 1, f"{name}: {len(times)} sessions"
    begins, ends = map(datetime.datetime.fromisoformat, times[0])
    for a in attempts:
        assert begins <= datetime.datetime.fromisoformat(a.get("ended") or a["started"]) <= ends, f"{name}: an attempt outside its session"
    return round((ends - begins).total_seconds() / 60)


def row(name):
    folder = HERE / name
    what, unit, heard = WHAT[name]
    log = [json.loads(line) for line in open(folder / "attempts.jsonl")]
    last = [o for o in log if "ended" in o][-1]
    host, clock = (json.loads((folder / f).read_text()) for f in ("host.json", "plan.json"))
    programs = asm.assemble_file(folder / f"{name}.pio")
    bits = sizes(name, [tuple(line.split("\t", 1)) for line in (folder / "expected.txt").read_text().splitlines()])
    assert sum(bits) == host["tx_fifo_bits"] == last["host"]["tx_fifo_bits"], f"{name}: {sum(bits)} bits counted, {host} logged"
    hz = clock["clock_hz"]
    lanes = "" if len(programs) == 1 else f", {len(programs)} lanes"
    each = f"{bits[0]} bit{'s' * (bits[0] > 1)}" if len(set(bits)) == 1 else f"{min(bits)} to {max(bits)} bits"
    return (f"| [`{name}`]({name}/notes.md) | {what} | {last['attempt'] if last['verdict'] == 'PASS' else '**failed**'} | {minutes(name, log)} "
            f"| [{sum(len(p.words) for p in programs)}]({name}/{name}.pio){lanes} | {f'{hz // 10**6} MHz' if hz >= 10**6 else f'{hz // 1000} kHz'} "
            f"| {len(bits)} {unit} of {each} | {heard} |")


def names():
    """The protocols that have a result, in the order of the draw."""
    pool = (HERE.parent / "pool.txt").read_text().split()
    drawn = draw((HERE.parent / "randomness.txt").read_text().strip(), pool)
    done = {f.parent.name for f in HERE.glob("*/attempts.jsonl")}
    return [n for n in drawn if n in done] + sorted(done - set(drawn))


def main():
    if "--names" in sys.argv:
        return print(json.dumps(names()))
    table = "\n".join(["| Protocol | What it is | Passed at attempt | Minutes | Instructions | Clock | The host sends | Heard back |",
                       "|---|---|---|---|---|---|---|---|", *map(row, names())])
    if "--check" not in sys.argv:
        return print(table)
    if table not in (HERE / "README.md").read_text():
        sys.exit("README.md has another table than the files give: python3 heldout/results/table.py")
    print(f"README.md has the table that the files give, {len(names())} protocols")


if __name__ == "__main__":
    main()
