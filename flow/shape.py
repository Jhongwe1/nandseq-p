# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The shape of the chip: how many lanes, and how many words BUF has.

Two files decide it, and both have to say the same: the defaults of LANES and BUF_AW in src/project.v, and the
SRAM macro in src/config.json with the settings that go with it. The datasheet, docs/info.md, names both numbers.
This script writes them, and checks them.

  python3 flow/shape.py                                which shape is this, and do the files agree?
  python3 flow/shape.py 4 1024                         make it four lanes and 1024 words
  python3 flow/shape.py --check <config_merged.json>   is this what LibreLane got in that run? Every variable is
                                                       compared, and every difference printed

Another shape is not another chip to the documents and the tests: docs/isa.md 14.2 and test/build.py. What is left
to do by hand after a change is where the README and the write-up name the number of lanes or words.
"""
import json
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
CONFIG, TOP, INFO = SRC / "config.json", SRC / "project.v", SRC.parent / "docs" / "info.md"

# (lanes, words): the LibreLane variables that only this shape has. The layouts that these were found with had them
# as a file beside the commit; a commit that is submitted has them itself.
CTS = {"CTS_DISTANCE_BETWEEN_BUFFERS": 200}
SHAPES = {(4, 1024): CTS, (4, 512): CTS, (3, 1024): {}, (3, 512): {}}
EVERY = {"RUN_POST_GRT_DESIGN_REPAIR": True, "DRT_SAVE_DRC_REPORT_ITERS": 1}

BEGIN = '  "//": "NANDseq-P: the shape. flow/shape.py writes this block, and the two defaults in src/project.v.",\n'
END = '  "//": "NANDseq-P: end of the shape.",\n'
WORDS = {3: "Three", 4: "Four"}


def comment(*lines):
    return "".join(f'  "//": "{line}",\n' for line in lines)


def block(lanes, words):
    """The part of src/config.json that depends on the shape."""
    macro, sram = f"RM_IHPSG13_1P_{words}x32_c2_bm_bist", "pdk_dir::libs.ref/sg13cmos5l_sram"
    corners = {"typ": "typ_1p20V_25C", "fast": "fast_1p32V_m55C", "slow": "slow_1p08V_125C"}
    text = BEGIN + comment(f"{WORDS[lanes]} lanes, and {words} words of BUF.")
    text += comment("Repair slew once more after global routing, when the wires are known. The last line only makes the",
                    "detailed router write down where its violations are.")
    text += "".join(f'  "{k}": {json.dumps(v)},\n' for k, v in EVERY.items())
    if "CTS_DISTANCE_BETWEEN_BUFFERS" in SHAPES[lanes, words]:
        text += comment("A buffer every 200 um while the clock tree is built, so every branch gets the same ones: with four",
                        "lanes the tree's long wires cross crowded Metal3, and some were slower than any estimate said.")
    text += "".join(f'  "{k}": {json.dumps(v)},\n' for k, v in SHAPES[lanes, words].items())
    text += comment("The SRAM sits at the bottom right, away from the tile's pins, which are on its top edge near the left.",
                    "It is flipped (FS), so that its own pins face up, towards the logic. The instance name is the one that",
                    "yosys gives it after flattening (src/nandseq_dp.v).")
    libs = ",\n".join(f'        "*_{c}_*": ["{sram}/lib/{macro}_{name}.lib"]' for c, name in corners.items())
    return text + f'''  "MACROS": {{
    "{macro}": {{
      "instances": {{
        "dp.g_buf.g_mem.sram": {{ "location": [1303.68, 3.78], "orientation": "FS" }}
      }},
      "gds": ["{sram}/gds/{macro}.gds"],
      "lef": ["{sram}/lef/{macro}.lef"],
      "lib": {{
{libs}
      }}
    }}
  }},
''' + END


def datasheet(text, lanes, words):
    """docs/info.md for this shape: the three places that name it"""
    for pattern, new in ((r"(Its )\w+( lanes are)", WORDS[lanes].lower()), (r"(BUF, a\s+memory\s+of )\d+( words)", str(words)),
                         (r"(on MISO are `)00 00 0\d 00`, \d+(\.)", f"{words.to_bytes(4, 'big').hex(' ')}`, {words}")):
        text, n = re.subn(pattern, rf"\g<1>{new}\g<2>", text)
        assert n == 1, f"docs/info.md has {n} places like {pattern}"
    return text


def without_block(text):
    """src/config.json cut in two, where the block goes. The first time that is where MACROS is, with its comment."""
    if BEGIN in text:
        before, rest = text.split(BEGIN)
        return before, rest.split(END)[1]
    found = re.search(r'(?:^  "//": .*\n)*^  "MACROS": \{\n(?:^    .*\n)*^  \},\n', text, re.M)
    assert found, "src/config.json has no MACROS"
    before, after = text[:found.start()], text[found.end():]
    for name in [*EVERY, *(k for s in SHAPES.values() for k in s)]:
        assert f'"{name}"' not in before + after, f"src/config.json sets {name} outside the block"
    return before, after


def settings(text):
    """The LibreLane variables of a configuration. The comments are entries, too, all with the name "//"."""
    pairs = json.loads(text, object_pairs_hook=list)
    names = [k for k, _ in pairs if k != "//"]
    twice = {k for k in names if names.count(k) > 1}
    assert not twice, f"set twice: {twice}"
    return {k: v for k, v in json.loads(text).items() if k != "//"}


def defaults():
    """(LANES, BUF_AW) in src/project.v"""
    return tuple(int(re.search(rf"parameter integer {n}\s*=\s*(\d+)", TOP.read_text()).group(1)) for n in ("LANES", "BUF_AW"))


def shape():
    """(lanes, words) of these two files, and stop if they do not agree"""
    lanes, aw = defaults()
    macros = settings(CONFIG.read_text())["MACROS"]
    words = [int(re.fullmatch(r"RM_IHPSG13_1P_(\d+)x32_c2_bm_bist", m).group(1)) for m in macros]
    if words != [1 << aw]:
        sys.exit(f"NO: src/project.v has {1 << aw} words of BUF, and src/config.json an SRAM of {words}")
    text = CONFIG.read_text()
    if BEGIN not in text:
        sys.exit(f"NO: src/config.json has no block for its shape yet: python3 flow/shape.py {lanes} {1 << aw}")
    if (before := without_block(text))[0] + block(lanes, 1 << aw) + before[1] != text:
        sys.exit(f"NO: the block in src/config.json is not the one for {lanes} lanes and {1 << aw} words")
    if datasheet(INFO.read_text(), lanes, 1 << aw) != INFO.read_text():
        sys.exit(f"NO: docs/info.md is about another shape than {lanes} lanes and {1 << aw} words")
    return lanes, 1 << aw


def write(lanes, words):
    before, after = without_block(CONFIG.read_text())
    new = before + block(lanes, words) + after
    settings(new)
    CONFIG.write_text(new)
    text = TOP.read_text()
    for name, value in (("LANES", lanes), ("BUF_AW", words.bit_length() - 1)):
        text, n = re.subn(rf"(parameter integer {name}\s*=\s*)\d+", rf"\g<1>{value}", text)
        assert n == 1, name
    TOP.write_text(text)
    INFO.write_text(datasheet(INFO.read_text(), lanes, words))


def check(path):
    """Compare what this commit gives LibreLane with the configuration of a run. 0 if they are the same."""
    theirs, info = json.loads(Path(path).read_text()), (SRC.parent / "info.yaml").read_text()
    files = re.findall(r'^    - "(.*)"', info.split("source_files:")[1].split("\npinout:")[0], re.M)
    ours = settings(CONFIG.read_text()) | {"DESIGN_NAME": re.search(r'^  top_module:\s*"(.*?)"', info, re.M).group(1),
                                           "VERILOG_FILES": [f"dir::{f}" for f in files]}
    # A run that got its shape from outside names the parameters. Here they are the defaults of the top module
    lanes, aw = defaults()
    given = theirs.pop("SYNTH_PARAMETERS", [f"LANES={lanes}", f"BUF_AW={aw}"])
    ok = sorted(given) == sorted([f"LANES={lanes}", f"BUF_AW={aw}"])
    if not ok:
        print(f"NO  SYNTH_PARAMETERS\n      this commit: LANES={lanes}, BUF_AW={aw} in src/project.v\n      that run:    {given}")
    tile = [k for k in ("DIE_AREA", "FP_DEF_TEMPLATE", "VDD_PIN", "GND_PIN", "RT_MAX_LAYER") if theirs.pop(k, None) is not None]
    names = {**theirs, **ours}
    differ = [k for k in names if ours.get(k) != theirs.get(k)]
    for k in differ:
        print(f"NO  {k}\n      this commit: {json.dumps(ours.get(k, 'not set'))}\n      that run:    {json.dumps(theirs.get(k, 'not set'))}")
    print(f"{len(names) - len(differ)} of {len(names)} variables are the same. Not compared, as Tiny Tapeout's tools set them: {', '.join(tile)}")
    return 0 if ok and not differ else 1


def main(args):
    if not args:
        lanes, words = shape()
        print(f"{lanes} lanes and {words} words of BUF: src/project.v, src/config.json and docs/info.md agree")
        return 0
    if args[0] == "--check" and len(args) == 2:
        return check(args[1])
    if len(args) != 2 or tuple(map(int, args)) not in SHAPES:
        sys.exit(f"usage: shape.py [<lanes> <words> | --check <config_merged.json>]; the shapes: {', '.join(f'{a} {b}' for a, b in SHAPES)}")
    write(*map(int, args))
    return main([])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
