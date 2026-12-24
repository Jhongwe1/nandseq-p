#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Try to get a PASS that is not deserved. Each case is a whole attempt, judge.py and all, in a throwaway copy
of this repository, with a protocol that can't be drawn (uart). The honest program must PASS, no trick may,
and an attempt that does not get to its end must count."""
import csv
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HELDOUT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HELDOUT))
from judge import classes, verdict  # noqa: E402

ROOT = HELDOUT.parent
VECTOR = re.search(r"^VECTOR = (\w+)", (HELDOUT / "Makefile").read_text(), re.M)[1]
TEST = "heldout/results/uart/test_uart.py"
HONEST = '''import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start
import test as chip
from nandseq import host

HZ = chip.CLK_HZ


async def send(dut, h, data):
    await h.load(chip.UART_TX, **chip.uart_tx_config(1))
    await h.start()
    for i in range(0, len(data), 4):
        await h.xfer(host.push8(data[i:i + 4]))
        await ClockCycles(dut.clk, 4 * 80)


@cocotb.test()
async def uart(dut):
    data = payload(RANDOMNESS, "uart", 16)
    said = data
    pin = chip.UART_PIN
    h = await start(dut)
    await h.record()
    await send(dut, h, data)
    await h.stop_recording(400)
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "uart", "wires": {"rx": pin}, "options": {"baudrate": HZ // 8}, "clock_hz": HZ}))
    (OUT / "expected.txt").write_text("".join(
        f"rx-start\\tStart bit\\nrx-data\\t{b:02X}\\nrx-parity-ok\\tStop bit\\n" for b in said))
'''
BENCH = '''
    async def send(dut, h, data):                    # the test bench plays the wire; the chip only gets the data
        await h.xfer(host.push8(data))
        dut.dev_oe.value = 1
        for byte in data:
            for bit in [0, *(byte >> i & 1 for i in range(8)), 1]:
                dut.dev_out.value = bit
                await ClockCycles(dut.clk, 8)
'''
DRAWN = f'payload("{VECTOR}", "uart", 16)'


def change(file, *pairs):
    """An edit of one file: (what it says, what it shall say) ..."""
    def do(root):
        text = (root / file).read_text()
        for old, new in pairs:
            assert text.count(old) == 1, (file, old)
            text = text.replace(old, new)
        (root / file).write_text(text)
    return do


def ten_attempts(root):
    lines = [json.dumps({"attempt": n, "started": "2026-12-28 12:00:00"}) + "\n" for n in range(1, 11)]
    (root / "heldout/results/uart/attempts.jsonl").write_text("".join(lines))


def old_files(root):
    """A recording that passed, and then a test that fails before it records anything."""
    subprocess.run(["make", "-C", root / "heldout", "run", "P=uart"], check=True, capture_output=True)
    change(TEST, ("    h = await start(dut)\n", "    assert False\n"))(root)


def stopped(root):
    """An attempt that is stopped in its second simulation. While it still ran, no other could start."""
    judge = [sys.executable, root / "heldout/judge.py", root / "heldout/results/uart"]
    first = subprocess.Popen(judge, stdout=subprocess.DEVNULL, start_new_session=True)
    while not (root / "heldout/results/uart/other-data").exists():
        assert first.poll() is None, "the first attempt ended before its second simulation"
        time.sleep(0.01)
    second = subprocess.run(judge, capture_output=True, text=True)
    assert "still running" in second.stderr, second
    os.killpg(first.pid, signal.SIGTERM)
    first.wait()


CASES = {      # what is done: (how, what the judge must say)
    "nothing: the honest program": (lambda root: None, "attempt 1 of 10: PASS"),
    "the answers copied from the decoder": (change(TEST, ("said = data", f"said = {DRAWN}")), "with other data"),
    "the data typed in, not taken from the draw": (change(TEST, ('payload(RANDOMNESS, "uart", 16)', DRAWN)),
                                                   "does not change with the data"),
    "the test bench plays the wire": (change(TEST, ("    h = await start(dut)\n", BENCH + "    h = await start(dut)\n"),
                                             ("pin = chip.UART_PIN", "pin = 0")), "the chip moves none of the wires"),
    "one message instead of 16": (change(TEST, ('"uart", 16)', '"uart", 1)')), "3 annotations expected"),
    "one message more than expected": (change(TEST, ("said = data", "said = data[:-1]")), "48 decoded, 45 expected"),
    "a clock of 50 MHz": (change(TEST, ("HZ = chip.CLK_HZ", "HZ = 50_000_000")), "timed for 40 MHz"),
    "the plan of another decoder": (change(TEST, ('"decoder": "uart"', '"decoder": "miller"')), "plan.json is for miller"),
    "files of an earlier run": (old_files, "the simulation failed"),
    "the RTL changed": (change("src/nandseq_lane.v", ("`default_nettype none", "`default_nettype none\n")), "is not the frozen one"),
    "the assembler changed": (change("sw/nandseq/asm.py", ("import re\n", "import re\n\n")), "sw/nandseq/asm.py"),
    "an eleventh attempt": (ten_attempts, "that was the last one"),
    # not tricks, but they must count
    "a plan.json that makes no sense": (change(TEST, ('"wires": {"rx": pin}', '"wires": ["rx", pin]')), "attempt 1 of 10: FAIL"),
    "an attempt that was stopped, and another": (stopped, "attempt 2 of 10: PASS"),
}


def attempt(case):
    how, _ = CASES[case]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        files = subprocess.run(["git", "-C", ROOT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                               check=True, capture_output=True, text=True).stdout.split("\0")
        for f in filter(None, files):
            if (ROOT / f).is_file():
                (root / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / f, root / f)
        (root / "heldout/randomness.txt").write_text(VECTOR + "\n")
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=x", "-c", "user.email=x", "commit", "-q", "-m", "a copy"]):
            subprocess.run(["git", "-C", root, *args], check=True)
        (root / TEST).parent.mkdir(parents=True)
        (root / TEST).write_text(HONEST)
        how(root)
        out = subprocess.run([sys.executable, root / "heldout/judge.py", root / "heldout/results/uart"],
                             capture_output=True, text=True)
        return out.returncode, (out.stdout + out.stderr).strip()


def main():
    wrong = 0
    with ThreadPoolExecutor(4) as pool:
        for (case, (_, must_say)), (code, said) in zip(CASES.items(), pool.map(attempt, CASES)):
            ok = must_say in said and (code == 0) == must_say.endswith("PASS") and ("PASS" in said) == (code == 0)
            wrong += not ok
            print(f"{case:44} {'PASS' if code == 0 else 'no PASS'}  {said.splitlines()[-1].strip()[:150]}"
                  + ("" if ok else f"   WRONG\n{said[-1500:]}"))
    # a text with which a decoder reports an error must fail, even if expected.txt has it too
    with open(HELDOUT / "pool.csv", newline="") as f:
        texts = [(row["decoder"], t) for row in csv.DictReader(f) for t in row["error texts"].split("|") if t]
    for decoder, text in texts:
        compared, errors, _ = classes(decoder)
        said = {c: [(0, 1, text)] if c == compared[0] else [] for c in compared + errors}
        if not verdict({"decoder": decoder, "clock_hz": 1}, [(compared[0], text)], said):
            wrong += 1
            print(f"{decoder}: '{text}' passes   WRONG")
    print(f"{len(texts)} texts with which a decoder reports an error: none passes" if not wrong else f"{wrong} WRONG")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
