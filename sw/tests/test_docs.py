# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The documents cannot drift from the code. The datasheet's demo frames (docs/info.md, "How to test") are
what host.py builds for the clock in info.yaml. In docs/isa.md section 14 the example frames, the rules and
their tests, and the register map agree with the files they talk about."""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, host, isa  # noqa: E402
from nandseq.buf import Buf  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
UART_PIN = 8      # uo_out[0], as in test/test.py


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def clock_hz():
    return int(re.search(r"^\s*clock_hz:\s*(\d+)", read("info.yaml"), re.M).group(1))


def demo_steps():
    """Step number -> the hex frame of that step, from the numbered list under "How to test"."""
    section = read("docs/info.md").split("## How to test", 1)[1].split("\n## ", 1)[0]
    steps = {}
    for number, body in re.findall(r"^(\d+)\. (.*?)(?=^\d+\. |\Z)", section, re.M | re.S):
        frames = re.findall(r"`((?:[0-9a-f]{2} )*[0-9a-f]{2})`", body)
        if frames:
            steps[int(number)] = bytes.fromhex(frames[-1])
    return section, steps


def test_uart_demo_frames_match_host_py():
    clkdiv = round(clock_hz() / (8 * 115200))
    uart_tx = next(p for p in asm.assemble_file(os.path.join(ROOT, "programs", "uart_tx.pio"))
                   if p.name == "uart_tx")
    frames = host.load_frames(uart_tx, lane=0, clkdiv=clkdiv,
                              shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                              pinctrl=isa.pinctrl(set_count=1, out_count=1, sideset_base=UART_PIN,
                                                  set_base=UART_PIN, out_base=UART_PIN))
    section, steps = demo_steps()
    assert [steps[k] for k in (1, 2, 3, 4)] == frames
    assert steps[5] == host.push8(b"Hi")
    assert steps[6] == host.write_regs(isa.REG_CTRL, isa.ctrl(enable=1, clkdiv_restart=1))
    assert f"CLKDIV {clkdiv}," in section
    assert f"{clock_hz() // 1_000_000} MHz" in section


# ------------------------------------------------ docs/isa.md section 14, the data plane (v2 draft)
def data_plane():
    return read("docs/isa.md").split("\n## 14. ", 1)[1]


def cocotb_tests():
    """Name -> docstring of every test that is there for a rule of section 14."""
    tests = {}
    for path in ("test/test.py", "test/test_buf.py", "test/test_nobuf.py"):
        for name, doc in re.findall(r'@cocotb\.test\(\)\nasync def (\w+)\(dut\):\n    """(.*?)"""', read(path), re.S):
            if path != "test/test.py" or doc.startswith("L1"):
                tests[name] = doc
    return tests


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
    """The table in 14.5 has a row for each rule, names tests that exist, and leaves none out; the tests
    say which rules they are for."""
    text = data_plane()
    rules = re.findall(r"^- \*\*([BL]\d+)\b", text, re.M)
    assert rules == [f"B{k}" for k in range(1, 11)] + [f"L{k}" for k in range(1, 5)]
    rows = dict(re.findall(r"^\| ([BL]\d+) \| (.*)$", text.split("### 14.5", 1)[1], re.M))
    assert list(rows) == rules
    tests, named = cocotb_tests(), set()
    for rule, row in rows.items():
        here = re.findall(r"`(test_\w+)`", row.split("|")[0])
        assert here, f"no test for {rule}"
        for name in here:
            assert re.search(rf"\b{rule}\b", tests[name].split(":")[0]), f"{name} does not say that it is for {rule}"
        named |= set(here)
    assert set(tests) - named == {"test_buf_random_frames"}


def test_the_number_of_bugs_in_the_docs_is_the_number_in_the_script():
    script = read("test/mutation/run_rtl_mutants.py")
    buf, lanes = (len(re.findall(rf'^    \("{r}\d+", "', script, re.M)) for r in "BL")
    assert f"puts {buf + lanes} bugs into the RTL, one at a time, {buf} for BUF and {lanes} for missing lanes" in data_plane()


def test_the_register_map_has_no_two_units_at_one_index():
    text = data_plane().split("### 14.3", 1)[1].split("### 14.4", 1)[0]
    assert f"| {isa.REG_DP_INFO:#04X} | all | `DP_INFO`".replace("0X", "0x") in text
    used = {}
    for first, last, unit, names in re.findall(r"^\| 0x([0-9A-F]{2})(?:-0x([0-9A-F]{2}))? \| (\w+) \| (.*?) \|", text, re.M):
        first, last = int(first, 16), int(last or first, 16)
        listed = re.findall(r"`([A-Z]+_[A-Z]+|TSET\d)`", names)
        count = 8 if unit == "TSET" else len(listed)                   # TSET1 to TSET7 are written as a range
        assert last - first + 1 == count, f"{unit}: {count} registers in {last - first + 1} indexes"
        for index in range(first, last + 1):
            assert index not in used, f"{unit} and {used.get(index)} both have {index:#04x}"
            assert index >= 0xB0 > isa.reg_lane_dbg(isa.LANES - 1, isa.LANE_DBG_STRIDE - 1)
            used[index] = unit
    assert len(used) == 1 + 1 + 3 + 3 + 2 + 8 + 8 + 3
