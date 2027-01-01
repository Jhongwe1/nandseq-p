#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Who checks the check: puts one mistake at a time into the flash (nand.v), and runs the comparison with the model in C (random.cpp). Each one has to be noticed.

    python3 test/mistakes.py [-j JOBS] [words of a name ...]"""
import argparse
import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
RTL = (HERE / "nand.v").read_text()
FLASHES = 300

# What is wrong then, the text, and what becomes of it
MISTAKES = [
    ("a cell that is just at the limit has changed, too", "{1'b0, b[63:40]} < limit;", "{1'b0, b[63:40]} <= limit;"),
    ("the limit is rounded down, and not up", "far_q + (rest_q != 20'd0)", "far_q"),
    ("what is left over of each clock cycle is forgotten", ": PART / T_PROG) + carry;", ": PART / T_PROG);"),
    ("the power goes one clock cycle later than it does", "PART_1 = (FIRST * CLK - T_WB) << 24", "PART_1 = ((FIRST + 1) * CLK - T_WB) << 24"),
    ("the cells begin to move with the command, and not when R/B# goes low", "PART_1 = (FIRST * CLK - T_WB) << 24", "PART_1 = (FIRST * CLK) << 24"),
    ("a cut before the cells begin to move uses up the page", "(stops && begun)", "stops"),
    ("an erase has the moments of a program", "(erase ? ERASE : PROGRAM) ^ which", "PROGRAM ^ which"),
    ("of two erases that are cut the last one counts, and not the one that came furthest", "else if (far > harm)  harm_q", "else                  harm_q"),
    ("a reset does not stop a program", "wire        stops = off || reset; ", "wire        stops = off; "),
    ("R/B# is high one clock cycle too soon", "seen_next <= ends_at(op_q) / CLK", "seen_next < ends_at(op_q) / CLK"),
    ("R/B# is low one clock cycle too late", "seen_next >= FIRST)", "seen_next > FIRST)"),
    ("R/B# does not go high for a moment when a reset comes", "(!low_q || reset)", "!low_q"),
    ("the bytes of the page before it", "assign get_at = page_read_q + at;", "assign get_at = page_read_q - PAGE + at;"),
    ("the cells of the page before it", "{blank, harm, row_q, page_at_q}", "{blank, harm, row_q - 1'b1, page_at_q}"),
    ("the byte before it", "wire [9:0]         at    = in_q - 2'd3;", "wire [9:0]         at    = in_q - 3'd4;"),
    ("the last byte of a page is an old one", "if (comes && at == PAGE - 1)", "if (comes && at == PAGE - 2)"),
    ("a byte that was not written is what was there before", "at >= begin_read_q && at < end_read_q ? ", "at >= begin_read_q ? "),
    ("a page is not blank after an erase", "{next_q[place], harm_q[place]} <= 0;", "harm_q[place] <= 0;"),
    ("the high four bits of a byte and the low ones change places", "~moved_q[7:0]", "~{moved_q[3:0], moved_q[7:4]}"),
    ("the byte is there as soon as RE# is low", "chosen_q == T_CEA ? now : now ^ 8'hA5;", "chosen_q == T_CEA ? now : now ^ (read_begins ? 8'h00 : 8'hA5);"),
    ("the byte does not wait for CE#", "reading && reading_q && chosen_q == T_CEA ?", "reading && reading_q ?"),
    ("DQ is let go one clock cycle too soon after RE#", "T_RHZ = 200 / CLK - 1", "T_RHZ = 200 / CLK - 2"),
    ("DQ is let go one clock cycle too late after CE#", "T_CHZ = 100 / CLK - 1", "T_CHZ = 100 / CLK"),
    ("a write protected page is written", "(to_program || to_erase) && exists && wp_n_q);", "(to_program || to_erase) && exists);"),
]
# And each thing that sets `wrong`, left out
body = RTL[RTL.index("    else if ((latch && (dq_en_q"):RTL.index("      wrong <= 1'b1;")]
for line in body.splitlines():
    code = re.sub(r"\s*//.*", "", line)
    at = code.index("((") + 1 if "else if" in code else code.index("|| ") + 3
    term = code[at:]
    if term.count("(") < term.count(")"):                                      # the last one closes the `if` as well
        term = term[:-1]
    MISTAKES.append((f"`wrong` does not know {term}", line, line.replace(term, "1'b0")))

# And a fault in one of the 66 block RAMs with the pages. Question zero (zero.txt) has to find it: (what, which RAM, what happens when a byte is written)
FAULTS = [
    ("bit 4 of byte 258 of a block RAM stays 0", 17, "mem[wa] <= wa == 258 ? wd & 8'hEF : wd;"),
    ("bit 0 of byte 1998 of a block RAM stays 1", 12, "mem[wa] <= wa == 1998 ? wd | 8'h01 : wd;"),
    ("line 10 of the address of a block RAM stays 0 for writing", 3, "mem[wa & 11'h3FF] <= wd;"),
]
RAM, PAGES = "module fpga_nand_ram (", "fpga_nand_ram ram (.clk(clk), .we(put_q && put_at_q[BYTES_W-1:11] == i)"


def try_a_fault(fault):
    name, which, line = fault
    text = RTL
    for old, new in ((RAM, "module fpga_nand_ram #(parameter integer FAULT = 0) ("), (PAGES, PAGES.replace("fpga_nand_ram ram", f"fpga_nand_ram #(.FAULT(i == {which})) ram")),
                     ("    if (we) mem[wa] <= wd;\n", f"    if (we && FAULT != 0) {line}\n    else if (we) mem[wa] <= wd;\n")):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "nand.v").write_text(text)
        subprocess.run(["make", "-C", str(HERE), "run", "NAME=every-bit", f"NAND={folder}/nand.v", f"B={folder}"], capture_output=True)
        subprocess.run([f"{folder}/image/image", "zero.txt", "every-bit", f"{folder}/said.txt", "wrong-flash"], cwd=HERE, capture_output=True, check=True)
        count = int((Path(folder) / "said.txt").read_text().split()[3][:8], 16)
    return name, count != 0, f"question zero counts {(count & 0xFFFF) + (count >> 16)} wrong bits"


def try_one(mistake):
    if mistake in FAULTS:
        return try_a_fault(mistake)
    name, old, new = mistake
    if RTL.count(old) != 1:
        return name, None, f"the text is in nand.v {RTL.count(old)} times"
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "nand.v").write_text(RTL.replace(old, new))
        run = subprocess.run(["make", "-C", str(HERE), "random", f"NAND={folder}/nand.v", f"R={folder}/r", f"FLASHES={FLASHES}"], capture_output=True, text=True)
    said = [x for x in run.stdout.splitlines() if re.match(r"flash \d|.*`wrong` (is|comes)", x)]
    if "%Error" in run.stdout + run.stderr or (run.returncode and not said):
        return name, None, (run.stdout + run.stderr)[-600:]
    return name, run.returncode != 0, said[0] if said else ""


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-j", type=int, default=min(6, os.cpu_count() or 1))
    p.add_argument("words", nargs="*")
    a = p.parse_args()
    todo = [m for m in MISTAKES + FAULTS if all(w in m[0] for w in a.words)]
    subprocess.run(["make", "-C", str(HERE), "random", "FLASHES=1"], check=True, capture_output=True)
    missed = 0
    with concurrent.futures.ThreadPoolExecutor(a.j) as pool:
        for name, found, said in pool.map(try_one, todo):
            if found is None:
                print(f"{name}: this is no test. {said}")
            elif found:
                print(f"{name}: {said}")
            else:
                print(f"{name}: NOBODY NOTICES")
            missed += not found
    print(f"{len(todo)} mistakes, {len(todo) - missed} of them noticed")
    return missed != 0


if __name__ == "__main__":
    sys.exit(main())
