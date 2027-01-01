#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""read_back.py DIR REFERENCE.bit: is DIR/nandseq.bit what the routed design asks for? Simulation does not see what the tools write into this file. So here Project X-Ray reads
it, in the container of boards/acorn.mk, and it is compared

  - with the routed design, DIR/nandseq-N.fasm: each bit of it has to be there. More bits are allowed only where the database sets the low voltage of the clock's bank
  - with a bitstream that Vivado has made for the same card: how the PLL filters, locks and multiplies, how the clock comes in, and which serial pin drives

And no pin of the card's own flash may be in use. One line for each thing. Then something wrong is planted for each line, one at a time, and just that line has to say so. Exits with 1
if one of them is not as it should be.
The reference is uart_acorn-cle-215p_vivado-vivado_sqrl_acorn.bit of https://github.com/fpgas-online/fpgas.online-test-designs/releases/tag/vivado-bitstreams-v0.0-496-gf162f60"""
import csv
import os
import re
import subprocess
import sys
from pathlib import Path

import fasm
from prjxray import bitstream, fasm_disassembler
from prjxray.db import Database
from prjxray.fasm_assembler import FasmAssembler

XRAY_DB, PART = os.environ.get("XRAY_DB", "/nextpnr-xilinx/xilinx/external/prjxray-db/artix7"), "xc7a200tfbg484-3"
CLOCK, TO_THE_HOST, FROM_THE_HOST, FLASH = "J19", "K2", "J2", ("T19", "P22", "R22", "P21", "R21")          # CS#, DI, DO, WP#, HOLD#
FIXED = r"LKTABLE|\.TABLE\[|FILTREG|LOCKREG|CLKFBOUT_|DIVCLK_|COMPENSATION|ZINV_PWRDWN"                       # of the PLL, whatever it divides by
db = Database(XRAY_DB, PART)
TILE = {row["pin"]: row["tile"] for row in csv.DictReader(open(f"{XRAY_DB}/{PART}/package_pins.csv"))}


def read(path):
    """{frame: (how many, the numbers of the bits that are 1)}"""
    text = Path(path).with_suffix(".bits")
    subprocess.run(["bitread", "--part_file", f"{XRAY_DB}/{PART}/part.yaml", "-o", text, "-z", "-y", path], check=True, stdout=subprocess.DEVNULL)
    with open(text) as f:
        return bitstream.load_bitdata(f)


def bits(data):
    return {(frame, k) for frame, (_, ones) in data.items() for k in ones}


def asked_for(lines):
    """The bits that these lines of FASM ask for, and which lines the database does not know"""
    a, unknown = FasmAssembler(db), []
    for line in lines:
        a.add_fasm_line(line, unknown)
    return {(frame, 32 * w + b) for frame, words in a.get_frames(sparse=True).items() for w, word in enumerate(words) for b in range(32) if word >> b & 1}, unknown


def features(data):
    """What the bits mean: TILE.SETTING. It takes each bit that it understands out of `data`, so whoever wants to count them has to do that before"""
    found = fasm_disassembler.FasmDisassembler(db).find_features_in_bitstream(data, verbose=False)
    return {fasm.set_feature_to_str(line.set_feature) for line in found if line.set_feature}


def of(tiles, all_features, which=""):
    return {f.split(".", 1)[1] for f in all_features if f.split(".")[0] in tiles and re.search(which, f)}


def plls(all_features):
    return {f.split(".")[0] for f in all_features if f.endswith("PLLE2_ADV.IN_USE")}


def compare(asked, unknown, got, ours, theirs, divide):
    """(is it right, what was looked at)"""
    yield not unknown, f"{len(unknown)} settings of the design are not in the database"
    yield asked <= got, f"{len(asked):,} bits are asked for, and {len(asked - got)} of them are not in the file"
    voltage, _ = asked_for(fasm.parse_fasm_string("\n".join(f for f in ours if "STEPDOWN" in f)))
    yield got - asked <= voltage, f"{len(got - asked)} bits more, and {len(got - asked - voltage)} of them are not the low voltage of the clock's bank"
    a, b = of(plls(ours), ours, FIXED), of(plls(theirs), theirs, FIXED)
    yield len(plls(ours)) == 1 and a == b, f"the PLL has {len(a)} settings for filter, lock and multiplier, and {len(a ^ b)} are not as in the reference"
    time = sum(1 << int(re.search(r"_TIME\[(\d+)\]", f)[1]) for f in of(plls(ours), ours, r"CLKOUT0_CLKOUT1_(HIGH|LOW)_TIME\["))
    yield time == divide, f"it divides 1,600 MHz by {time}, and that has to be {divide}"
    a, b = (of({TILE[CLOCK]}, x) for x in (ours, theirs))
    yield b and b <= a and all("STEPDOWN" in f for f in a - b), f"the clock's pins have {len(a & b)} of the {len(b)} settings of the reference, and {len(a - b)} more for the low voltage"
    pins = of({TILE[TO_THE_HOST]}, ours), of({TILE[TO_THE_HOST]}, theirs)          # both serial pins are in one tile, Y0 and Y1
    roles = [tuple(sorted({f[:6] for f in x if re.search(what, f)}) for what in (r"\.DRIVE\.", r"\.IN$")) for x in pins]
    yield TILE[TO_THE_HOST] == TILE[FROM_THE_HOST] and roles == [(["IOB_Y0"], ["IOB_Y1"])] * 2, f"{TO_THE_HOST} drives and {FROM_THE_HOST} listens, as in the reference: {roles[0]}"
    used = of({TILE[pin] for pin in FLASH}, ours)
    yield not used, f"the five pins of the card's flash have {len(used)} settings"
    taken = [f for f in ours if "CASCOUT_" in f and f.endswith("_ACTIVE")]
    yield not taken, f"{len(taken)} addresses go from one block RAM to the next (acorn_wires.py)"


def planted(asked, got, ours, divide):
    """(what is wrong then, the line that has to say so, what is different)"""
    frame, bit = min(asked)
    free = next(k for k in range(3232) if (frame, k) not in got)                # a frame has 101 words
    first = lambda tiles, which: {min(f for f in ours if f.split(".")[0] in tiles and re.search(which, f))}
    yield "a setting that nobody knows", 0, {"unknown": ["?"]}
    yield "a bit is missing", 1, {"got": got - {(frame, bit)}}
    yield "a bit is there that nobody has asked for", 2, {"got": got | {(frame, free)}}
    yield "the PLL has another filter", 3, {"ours": ours - first(plls(ours), "FILTREG")}
    yield "the clock has another speed", 4, {"divide": divide + 2}
    yield "the clock's pins are set otherwise", 5, {"ours": ours - first({TILE[CLOCK]}, "^(?!.*STEPDOWN)")}
    yield "no serial pin drives", 6, {"ours": {f for f in ours if not (f.startswith(TILE[TO_THE_HOST] + ".") and ".DRIVE." in f)}}
    yield "a pin of the card's flash is in use", 7, {"ours": ours | {TILE[FLASH[0]] + ".IOB_Y0.LVCMOS33.DRIVE.I12"}}
    yield "an address goes from one block RAM to the next", 8, {"ours": ours | {"BRAM_L_X6Y0.RAMB36.CASCOUT_ARD_ACTIVE"}}


def main():
    folder, reference = Path(sys.argv[1]), sys.argv[2]
    design, = folder.glob("nandseq-4[04].fasm")
    asked, unknown = asked_for(fasm.parse_fasm_filename(str(design)))
    mine = read(folder / "nandseq.bit")
    got = bits(mine)
    facts = {"asked": asked, "unknown": unknown, "got": got, "ours": features(mine), "theirs": features(read(reference)), "divide": int(design.stem.split("-")[1])}
    good = True
    for right, text in compare(**facts):
        good &= bool(right)
        print("right" if right else "WRONG", text)
    for name, line, other in planted(asked, got, facts["ours"], facts["divide"]) if good else ():
        wrong = [k for k, (right, _) in enumerate(compare(**{**facts, **other})) if not right]
        good &= wrong == [line]
        print(f"planted: {name}: {'found' if wrong == [line] else f'NOT FOUND AS IT SHOULD BE, lines {wrong}'}")
    print("all of it is right, and each planted mistake is found" if good else "SOMETHING IS WRONG")
    return not good


if __name__ == "__main__":
    sys.exit(main())
