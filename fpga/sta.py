#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""sta.py <file.sdf> [MHz] [-v] [routed.json]: the longest path between two flip-flops, from the delays that nextpnr writes (--sdf).

nextpnr times a path through a flip-flop from its asynchronous reset to its output, and on through logic to the next one,
and has no way to be told that it does not matter (its SDC reader takes set_false_path and ignores it). All flip-flops
of the chip have such a reset (src/project.v), so its report for a Gowin part is a few ns too long. While the reset is on, for
64 cycles, no flip-flop takes anything in. So here a path begins at a clock pin and never at a reset pin. It may end at
one: the end of the reset has to reach every flip-flop within one cycle, or they would not all start on the same one.
The second line says how long that takes.

nextpnr-xilinx has no reset in its paths, but no times for a block RAM either: in its report no path begins or ends at one. Here they do, with the times of RAM_TIMES.
Two of its LUTs can share one place and its pins, and then the delays have paths through a LUT from pins that only the other one looks at. The routed netlist
(--write) says which ones it has itself.

Exits with 1 if the design does not reach the given frequency."""
import json
import re
import sys

EDGE = re.compile(r'\((INTERCONNECT|IOPATH) (\S+) (\S+) \([\d.]+:[\d.]+:([\d.]+)\) \([\d.]+:[\d.]+:([\d.]+)\)')
SETUP = re.compile(r'\(SETUPHOLD \((?:pos|neg)edge (\S+)\) \((?:pos|neg)edge \S+\) \([\d.]+:[\d.]+:([\d.]+)\)')
RESETS = {"CLEAR", "PRESET", "SR"}
CLOCK = re.compile(r"CLK[AB]?$|CK$")
RAM = "RAMB18E1_RAMB18E1"
RAM_TIMES = 2500, 800                   # ps from the clock to an output, and that an input has to be there before the clock. Xilinx' data sheet has 2.46 ns and at most
                                        # 0.74 for the slowest grade of an Artix-7 (DS181, block RAM switching characteristics)


def own_pins(routed):
    """{LUT: the pins that it looks at}"""
    cells = {name: c for m in json.load(open(routed))["modules"].values() for name, c in m["cells"].items() if c["type"] == "SLICE_LUTX"}
    return {name: {a[12:] for a in c["attributes"] if a.startswith("X_ORIG_PORT_")} for name, c in cells.items()}


def read(path, own={}):
    """The edges into each pin, and where a path ends (pin: setup time), in ps. The clock is the pin ""."""
    into, ends, inst, kind_of, last, wires = {}, {}, "", {}, "", []
    for line in open(path):
        if "(CELLTYPE" in line:
            last = line.split('"')[1]
        elif "(INSTANCE" in line:
            inst = line.split("(INSTANCE", 1)[1].strip()[:-1].strip()
            kind_of[inst], mine = last, own.get(inst.replace("\\", ""))
        elif m := EDGE.search(line):
            kind, a, b, rise, fall = m.groups()
            delay = max(float(rise), float(fall))
            if kind == "INTERCONNECT":
                into.setdefault(b, []).append((a, delay))
                wires.append((a, b))
            elif CLOCK.match(a):
                into.setdefault(f"{inst}/{b}", []).append(("", delay))
            elif a not in RESETS and (mine is None or a in mine):
                into.setdefault(f"{inst}/{b}", []).append((f"{inst}/{a}", delay))
        elif m := SETUP.search(line):
            pin = f"{inst}/{m.group(1)}"
            ends[pin] = max(ends.get(pin, 0), float(m.group(2)))
    for a, b in wires:
        if kind_of.get(a.rsplit("/", 1)[0]) == RAM:
            into[a] = [("", RAM_TIMES[0])]
        if kind_of.get(b.rsplit("/", 1)[0]) == RAM and "CLK" not in b.rsplit("/", 1)[1]:
            ends[b] = RAM_TIMES[1]
    return into, ends


def longest(into, ends):
    """The time of the longest path to one of `ends`, and the pins on it."""
    at, way = {"": 0.0}, {}
    for end in ends:
        stack = [end]
        while stack:
            pin = stack[-1]
            if pin in at:
                stack.pop()
                continue
            missing = [a for a, _ in into.get(pin, []) if a not in at]
            if missing:
                stack.extend(missing)
                continue
            # a pin that nothing timed drives is an input of the FPGA or a constant: no path begins there
            best = max(((at[a] + d, a) for a, d in into.get(pin, []) if at[a] is not None), default=(None, None))
            at[pin], way[pin] = best
            stack.pop()
    end = max((e for e in ends if at[e] is not None), key=lambda e: at[e] + ends[e])
    path = [end]
    while way.get(path[-1]):
        path.append(way[path[-1]])
    return at[end] + ends[end], path[::-1]


def main():
    options = [a for a in sys.argv[2:] if a != "-v" and not a.endswith(".json")]
    into, ends = read(sys.argv[1], *(own_pins(a) for a in sys.argv[2:] if a.endswith(".json")))
    ps, path = longest(into, ends)
    levels = sum(1 for p in path if re.search(r"/(F|O|O5|O6|SUM|COUT)$", p))
    print(f"{1e6 / ps:.2f} MHz: {ps / 1000:.2f} ns, {levels} LUTs")
    resets = {pin: t for pin, t in ends.items() if pin.rsplit("/", 1)[1] in RESETS}
    print(f"the end of the reset reaches {len(resets)} flip-flops within {longest(into, resets)[0] / 1000:.2f} ns")
    if "-v" in sys.argv:
        print("\n".join(path))
    if options and 1e6 / ps < float(options[0]):
        sys.exit(1)


if __name__ == "__main__":
    main()
