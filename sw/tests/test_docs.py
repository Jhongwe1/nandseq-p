# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The datasheet's demo frames (docs/info.md, "How to test") are what host.py builds for the clock
in info.yaml, so changing the clock or the frame format cannot leave the datasheet behind."""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, host, isa  # noqa: E402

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
