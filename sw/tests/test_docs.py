# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The documents cannot drift from the code. The datasheet's demo frames (docs/info.md, "How to test") are
what host.py and script.py build, for the clock in info.yaml, and the image in them does what the text says. Its
lanes and words are those of this chip. The ID in the documents is the one in the RTL. In docs/isa.md
section 14 the example frames, the rules and their tests, the registers and the commands agree with the files
they talk about."""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, host, isa, script  # noqa: E402
from nandseq.buf import Buf  # noqa: E402
from nandseq.dataplane import Chip  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
UART_PIN = 8      # uo_out[0], as in test/test.py


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def clock_hz():
    return int(re.search(r"^\s*clock_hz:\s*(\d+)", read("info.yaml"), re.M).group(1))


def demo_steps(title):
    """The part of "How to test" under a title, and the last hex frame in each step of its numbered list."""
    section = read("docs/info.md").split("\n## How to test", 1)[1].split("\n## ", 1)[0]
    clock, section = section.split("\n### ", 1)[0], section.split(f"\n### {title}\n", 1)[1].split("\n### ", 1)[0]
    steps = {}
    for number, body in re.findall(r"^(\d+)\. (.*?)(?=^\d+\. |\Z)", section, re.M | re.S):
        frames = re.findall(r"`((?:[0-9a-f]{2} )*[0-9a-f]{2})`", body)
        if frames:
            steps[int(number)] = [bytes.fromhex(f) for f in frames]
    return clock + section, steps


def test_uart_demo_frames_match_host_py():
    clkdiv = round(clock_hz() / (8 * 115200))
    uart_tx = next(p for p in asm.assemble_file(os.path.join(ROOT, "programs", "uart_tx.pio"))
                   if p.name == "uart_tx")
    frames = host.load_frames(uart_tx, lane=0, clkdiv=clkdiv,
                              shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                              pinctrl=isa.pinctrl(set_count=1, out_count=1, sideset_base=UART_PIN,
                                                  set_base=UART_PIN, out_base=UART_PIN))
    section, steps = demo_steps("A program on a lane")
    assert [steps[k] for k in (1, 2, 3, 4)] == [[f] for f in frames]
    assert steps[5] == [host.push8(b"Hi")]
    assert steps[6] == [host.write_regs(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))]
    assert f"CLKDIV {clkdiv}," in section
    assert f"{clock_hz() // 1_000_000} MHz" in section


def shape():
    """LANES and the words of BUF of this chip: the defaults in src/project.v"""
    lanes, aw = (int(re.search(rf"parameter integer {n}\s*=\s*(\d+)", read("src/project.v")).group(1)) for n in ("LANES", "BUF_AW"))
    return lanes, 1 << aw


def test_the_datasheet_is_about_this_chip():
    text = " ".join(read("docs/info.md").split())
    lanes, words = shape()
    assert re.search(r"Its (\w+) lanes are", text).group(1) == {3: "three", 4: "four"}[lanes]
    assert int(re.search(r"BUF, a memory of (\d+) words", text).group(1)) == words


def test_the_image_in_the_datasheet():
    section, steps = demo_steps("An image")
    lanes, words = shape()
    img = script.Image(words)
    img.label("again")
    img.add("sum", 5)
    img.djnz("rounds", "again")
    img.end()
    img.data("rounds", [2])
    img.data("sum", [0])
    n = img.address("sum")
    assert steps == {1: [host.read_regs(isa.REG_DP_INFO), words.to_bytes(4, "big")], 2: [host.buf_write(0, img.build())],
                     3: [host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO)], 4: [host.buf_read(n, 1), (5 + 5).to_bytes(4, "big")]}
    assert f"`{words.to_bytes(4, 'big').hex(' ')}`, {words}." in section
    chip = Chip(lanes, words)
    chip.load(img.build())
    assert f"The script takes {chip.run()} clock cycles" in section and chip.dp.mem[n] == 10


def test_the_id_in_the_documents_is_the_one_in_the_rtl():
    rtl = re.search(r"ID_VALUE = 32'h(4E53)_(\w{4});", read("src/nandseq_core.v"))
    ours, v12 = "0x" + "".join(rtl.groups()), "0x4E530102"
    assert int(ours, 16) == isa.ID_VALUE
    for path in ("docs/isa.md", "docs/info.md", "docs/writeup.md"):
        named = re.findall(r"`(0x4E53\w{4})`", read(path))
        assert ours in named and set(named) <= {ours, v12}, path
    assert f"ISA v{int(ours[-4:-2], 16)}.{int(ours[-2:], 16)}" in read("docs/isa.md").split("\n")[0]


# ------------------------------------------------ docs/isa.md section 14, the data plane (v2)
def data_plane():
    return read("docs/isa.md").split("\n## 14. ", 1)[1]


def cocotb_tests(*paths):
    """Name -> docstring of the tests in these files."""
    return dict(t for path in paths for t in
                re.findall(r'@cocotb\.test\(\)\nasync def (\w+)\(dut\):\n    """(.*?)"""', read(path), re.S))


RULES = dict(B=10, L=4, S=8, F=5, R=4, C=4, N=3, T=2, H=5)


def test_buf_example_frames_match_host_py():
    text = data_plane()
    frames = [bytes.fromhex(f) for f in re.findall(r"`((?:[0-9a-f]{2} ){7,}[0-9a-f]{2})`", text)]
    words = [0x11223344, 0x55667788]
    assert frames == [host.buf_write(1023, words), host.buf_read(1023, 2),
                      b"".join(w.to_bytes(4, "big") for w in words)]
    b = Buf(1024)
    b.frame(frames[0])
    assert bytes(b.frame(frames[1])[4:]) == frames[2] and b.mem[1023] == words[0] and b.mem[0] == words[1]


def test_every_rule_of_the_data_plane_has_a_test():
    text = data_plane()
    rules = re.findall(r"^- \*\*([A-Z]\d+)\b", text, re.M)
    assert rules == [f"{unit}{k}" for unit, n in RULES.items() for k in range(1, n + 1)]
    checks = text.split("### 14.11", 1)[1]
    # BUF and the missing lanes: a row for each rule, and the tests say which rules they are for
    tests = cocotb_tests("test/test_buf.py", "test/test_nobuf.py")
    tests |= {n: d for n, d in cocotb_tests("test/test.py").items() if d.startswith("L1")}
    rows, named = dict(re.findall(r"^\| ([BL]\d+) \| (.*)$", checks, re.M)), set()
    assert list(rows) == [r for r in rules if r[0] in "BL"]
    for rule, row in rows.items():
        here = re.findall(r"`(test_\w+)`", row.split("|")[0])
        assert here, f"no test for {rule}"
        for name in here:
            assert re.search(rf"\b{rule}\b", tests[name].split(":")[0]), f"{name} does not say that it is for {rule}"
        named |= set(here)
    assert set(tests) - named == {"test_buf_random_frames"}
    # the units: tests on the model that have the rule in their name, and a table of the tests on the chip
    on_model = {r.upper() for name in re.findall(r"^def test_((?:[a-z]\d_)+)", read("sw/tests/test_dataplane.py"), re.M)
                for r in name.strip("_").split("_")}
    on_chip = cocotb_tests("test/test_dp.py")
    assert on_model | {"H5"} == {r for r in rules if r[0] not in "BL"} and any(d.startswith("H5:") for d in on_chip.values())
    assert set(re.findall(r"`(test_dp_\w+)`", checks)) == set(on_chip)


def test_the_number_of_bugs_in_the_docs_is_the_number_in_the_script():
    script = read("test/mutation/run_rtl_mutants.py")
    n = {r: len(re.findall(rf'^    \("{r}\d+", "', script, re.M)) for r in RULES}
    units = sum(n.values()) - n["B"] - n["L"]
    match = len(re.findall(r'^    \("9\.4", "', script, re.M))
    total = sum(n.values()) + match
    assert (f"puts {total} bugs into the RTL, one at a time: {n['B']} for BUF, {n['L']} for missing lanes, "
            f"{units} for the units and {match} for the match unit (9.4)") in " ".join(data_plane().split())
    assert f"must catch {total} bugs in the RTL" in read(".github/workflows/test.yaml")
    assert all(n.values()) and match


def test_the_number_of_mistakes_in_the_proofs_page_is_the_number_in_the_scripts():
    lane = len(re.findall(r'^    \("', read("formal/lane_v12.py").split("\nBUGS = [", 1)[1].split("\n]\n", 1)[0], re.M))
    core = len(re.findall(r'^bug "', read("formal/core_v12_bugs.sh"), re.M))
    page = " ".join(read("formal/README.md").split())
    assert f"puts {lane} mistakes into the lane" in page and f"`{lane} of {lane} caught` and `{core} of {core} caught`" in page
    assert f"{lane} mistakes in the lane" in read("formal/lane_v12.py")


# ------------------------------------------- 14.3 and 14.4, against isa.py, script.py and the RTL
def fields(text):
    """'1:0 LANE; 4 GEN' -> {'LANE': (1, 0), 'GEN': (4, 4)}"""
    return {name: (int(a), int(b or a)) for a, b, name in re.findall(r"\b(\d+)(?::(\d+))? ([A-Z][A-Z_]*)\b", text)}


def mask(field):
    return (1 << field[0] + 1) - (1 << field[1])


def test_the_register_map():
    text = data_plane().split("### 14.3", 1)[1].split("### 14.4", 1)[0]
    rows = {name: (int(index, 16), what) for index, name, what in re.findall(r"^\| (0x[0-9A-F]{2}) \| `(\w+)` \| (.*) \|$", text, re.M)}
    ours = {name[4:]: value for name, value in vars(isa).items() if name.startswith("REG_") and 0xB0 <= value <= 0xFF}
    assert {name: index for name, (index, _) in rows.items()} == ours and sorted(ours.values()) == list(range(0xB0, 0xC0))
    rtl = dict(re.findall(r"\bR_(\w+) = 4'h([0-9A-F])", read("src/nandseq_dp.v")))
    assert {name: 0xB0 + int(k, 16) for name, k in rtl.items()} == ours
    feed, drain, sniff = (fields(rows[n][1]) for n in ("FEED_CTRL", "DRAIN_CTRL", "SNIFF_CTRL"))
    for made, f in ((isa.feed_ctrl, feed), (isa.drain_ctrl, drain)):
        assert made(lane=3) == mask(f["LANE"]) and made(flag=7) == mask(f["FLAG"]) | mask(f["FLAG_EN"])
        for name in set(f) - {"LANE", "FLAG", "FLAG_EN"}:
            assert made(**{name.lower(): 1}) == mask(f[name]), name
    assert (isa.sniff_ctrl(lsb_first=1), isa.sniff_ctrl(high_first=1)) == (mask(sniff["LSB_FIRST"]), mask(sniff["HIGH_FIRST"]))
    area = fields(rows["FEED_AREA"][1])
    assert isa.area(0x3FF, 0) == mask(area["PTR"]) and isa.area(0, 0xFFFF) == mask(area["COUNT"]) and fields(rows["DRAIN_AREA"][1]) == area
    status, ctrl = fields(rows["DP_STATUS"][1]), fields(rows["SCRIPT_CTRL"][1])
    assert [getattr(isa, f"DP_{n}") for n in status] == [mask(f) for f in status.values()] and len(status) == 7
    assert (isa.SCRIPT_GO, isa.SCRIPT_STOP, isa.SCRIPT_RUN) == (mask(ctrl["GO"]), mask(ctrl["STOP"]), mask(ctrl["RUN"]))


def test_the_commands():
    text = data_plane().split("### 14.4", 1)[1].split("**Rules**", 1)[0]
    rows = re.findall(r"^\| (\d) \| ([A-Z]+) \| (.*?) \| ", text, re.M)
    assert [(int(k), name) for k, name, _ in rows] == [(getattr(script, name), name) for _, name, _ in rows] and len(rows) == 8
    f = {name: fields(what) for _, name, what in rows}

    def word(build):
        img = script.Image()
        img.label("start")
        build(img)
        img.data("last", [])
        return img.build()[0]

    def at(name, **values):
        return getattr(script, name) << 28 | sum(v << f[name][k][1] for k, v in values.items())

    assert word(lambda i: i.end(0xA5)) == at("END", MASK=0xA5)
    assert word(lambda i: i.write(0x86, 1, 2)) == at("WRITE", REG=0x86, N=2)
    assert word(lambda i: i.write_same(4, [1])) == at("WRITE", REG=4, N=1, SAME=1)
    assert word(lambda i: i.write_packed(18, [1, 2, 3])) == at("WRITE", REG=18, N=3, PACK=1)
    assert word(lambda i: i.store(0xBC, 4)) == at("STORE", REG=0xBC, N=4)
    assert word(lambda i: i.wait(6, 9)) == at("WAIT", FLAG=6, CLEAR=1) and word(lambda i: i.pause(9)) == at("WAIT", NONE=1)
    assert word(lambda i: i.load(700, 0x86)) == at("LOAD", VAR=700, REG=0x86)
    assert word(lambda i: i.add(700, -1)) == at("ADD", VAR=700, IMM=(1 << 18) - 1)
    assert word(lambda i: i.djnz(700, 300)) == at("DJNZ", VAR=700, TARGET=300)
    conds = re.search(r"COND 0: always; 1: CHECK has counted a wrong bit; 2: it has not; 3: TIMEOUT is set; 4: it is not", text)
    assert conds and script.CONDS == ["always", "errors", "no errors", "timed out", "not timed out"]
    assert word(lambda i: i.jump(300, "timed out")) == at("JUMP", COND=3, TARGET=300)
