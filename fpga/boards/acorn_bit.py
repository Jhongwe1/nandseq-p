#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""acorn_bit.py PART DATABASE routed.fasm file.bit: the bitstream of a routed design, with fasm2frames and xc7frames2bit of Project X-Ray. Runs in the container of acorn.mk.
Two things are different:

- The fasm2frames there has a rule for a Virtex-7: if a constant 0 takes a certain way (GFAN0) through a tile of column 62, it sets one bit more ten tiles above. The database of an
  Artix-7 does not know that bit, so here the rule does nothing, except in the ten tiles at the upper edge: above them is no tile, and the program stops with a KeyError. So whether
  a design had a bitstream was a matter of the seed. Here the rule is left out.
- xc7frames2bit writes a name, the date and the time into the header. Here they are always the same, so that whoever builds the same design has the same file."""
import contextlib
import subprocess
import sys
from pathlib import Path

from prjxray.fasm_assembler import FasmAssembler
from utils.fasm2frames import run

HEADER = {b"a": b"nandseq;Generator=xc7frames2bit", b"c": b"2026/12/11", b"d": b"00:00:00"}       # the other fields are the part, and how long the rest is
add = FasmAssembler.add_fasm_line


def add_but_for_one(self, line, missing):
    if not (line.set_feature and line.set_feature.feature.endswith(".GFAN_TIE_ROOT_GLUE")):
        add(self, line, missing)


def same_header(bit):
    at, out = 13, bit[:13]                                                # two bytes for a length, nine more, and two
    while bit[at:at + 1] != b"e":
        key, n = bit[at:at + 1], int.from_bytes(bit[at + 1:at + 3], "big")
        text = HEADER[key] + b"\0" if key in HEADER else bit[at + 3:at + 3 + n]
        out, at = out + key + len(text).to_bytes(2, "big") + text, at + 3 + n
    return out + bit[at:]


def main():
    part, database, fasm, bit = sys.argv[1:]
    FasmAssembler.add_fasm_line = add_but_for_one
    frames = Path(bit).with_suffix(".frames")
    with open(frames, "w") as f, contextlib.redirect_stdout(sys.stderr):
        run(database, part, fasm, f)
    subprocess.run(["xc7frames2bit", "--part_file", f"{database}/{part}/part.yaml", "--part_name", part, "--frm_file", str(frames), "--output_file", bit + ".new"],
                   check=True, stdout=subprocess.DEVNULL)
    Path(bit).write_bytes(same_header(Path(bit + ".new").read_bytes()))
    Path(bit + ".new").unlink()


if __name__ == "__main__":
    main()
