#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Judge the control recordings: as recorded they must PASS, and with anything damaged they must FAIL."""
import json
import sys
import tempfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from judge import check_tools, judge, read_expected  # noqa: E402


def invert(samples, wire, first, last):
    for i in range(first, last):
        samples[i] ^= 1 << wire


def changes(name, plan, said, good):
    """(what was done, plan, samples) for each damaged recording, placed by where the good one was decoded."""
    def edit(change):
        copy = array("I", good)
        change(copy)
        return copy

    if name == "uart":
        rx, bit = plan["wires"]["rx"], 8
        first, last, _ = said["rx-data"][20]
        yield "one data bit inverted", plan, edit(lambda s: invert(s, rx, first + 3 * bit, first + 4 * bit))
        yield "one stop bit low, data intact", plan, edit(lambda s: invert(s, rx, last, last + bit))
        yield "last byte cut off", plan, good[:said["rx-data"][-1][0]]
        yield "one byte sent twice", plan, good[:last + bit] + good[first - bit:last + bit] + good[last + bit:]
        yield "line dead", plan, edit(lambda s: [s.__setitem__(i, s[i] | 1 << rx) for i in range(len(s))])
        yield "decoder on another wire", {**plan, "wires": {"rx": rx + 1}}, good
        yield "option the decoder does not have", {**plan, "options": {"baud": 5000000}}, good
    if name == "spi":
        first, last, _ = said["mosi-data"][9]
        bit = (last - first) // 8
        yield "one MOSI bit inverted", plan, edit(lambda s: invert(s, plan["wires"]["mosi"], first + 2 * bit, first + 3 * bit))
        yield "one MISO bit inverted", plan, edit(lambda s: invert(s, plan["wires"]["miso"], first + 5 * bit, first + 6 * bit))

        def drop_pulse(s):
            clk = plan["wires"]["clk"]
            i = next(i for i in range(first + bit, last) if s[i] >> clk & 1 and not s[i - 1] >> clk & 1)
            while s[i] >> clk & 1:
                s[i] ^= 1 << clk
                i += 1
        yield "one clock pulse missing", plan, edit(drop_pulse)
    if name == "i2c":
        scl, sda = plan["wires"]["scl"], plan["wires"]["sda"]

        def around_high(s, near):
            """The samples around the SCL high phase at or after `near`, from the middle of one low to the next."""
            up = next(i for i in range(near, len(s)) if s[i] >> scl & 1 and not s[i - 1] >> scl & 1)
            down = next(i for i in range(up, len(s)) if not s[i] >> scl & 1)
            return up - 8, down + 8
        first, _, _ = said["data-write"][3]
        yield "one SDA bit inverted", plan, edit(lambda s: invert(s, sda, *around_high(s, first + 40)))
        ack, _, _ = said["ack"][5]
        yield "one ACK turned into a NACK", plan, edit(lambda s: invert(s, sda, *around_high(s, ack - 30)))
        yield "last STOP cut off", plan, good[:said["stop"][-1][0] - 20]


def damaged(name, plan, said, good, expected):
    """(what was done, plan, samples, what is expected): the damaged recordings, and one damaged list."""
    for what, bad_plan, samples in changes(name, plan, said, good):
        yield what, bad_plan, samples, expected
    if name == "i2c":
        i = next(i for i, (c, _) in enumerate(expected) if c == "data-write")
        yield "two events of the list swapped", plan, good, [*expected[:i], expected[i + 1], expected[i], *expected[i + 2:]]


def main():
    check_tools()
    wrong = 0
    for folder in map(Path, sys.argv[1:]):
        plan = json.loads((folder / "plan.json").read_text())
        expected = read_expected(folder / "expected.txt")
        good = array("I", (folder / "samples.bin").read_bytes())
        ok, why, said = judge(plan, expected, folder / "samples.bin")
        wrong += not ok
        count = ", ".join(f"{len(v)} {c}" for c, v in said.items() if v)
        print(f"{folder.name:5} {'as recorded':34} {'PASS' if ok else 'FAIL'}  {count}{' '.join(why)}")
        if not ok:
            continue
        for what, bad_plan, samples, wanted in damaged(folder.name, plan, said, good, expected):
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "samples.bin").write_bytes(samples.tobytes())
                ok, why, _ = judge(bad_plan, wanted, Path(tmp) / "samples.bin")
            wrong += ok
            print(f"{folder.name:5} {what:34} {'PASS' if ok else 'FAIL'}  {why[0] if why else ''}")
    print("the judge works: the recordings pass, every damaged copy fails" if not wrong else f"{wrong} verdicts are WRONG")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
