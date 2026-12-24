# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Check the checker: put one known bug at a time into a copy of the model and run the differential
test against the unchanged RTL. Every mutant must be caught.

Each mutant runs in its own temporary copy of src/, sw/ and test/lane/, so the real test directory
and its results.xml are never touched. A run that neither passes nor reports a mismatch is an ERROR,
not a miss, and its output is printed.

Usage: python run_mutants.py [seeds] [name filter]
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MUTANTS = [
    ("wrap uses WRAP_BOTTOM", 'elif lane.pc == c["wrap_top"]:', 'elif lane.pc == c["wrap_bottom"]:'),
    ("side-set on every stalled tick", "if first and ss_on and ss_n:", "if ss_on and ss_n:"),
    ("no autopull refill on delay ticks", "            out.delay = lane.delay - 1\n            self._refill(lane, c, out)",
     "            out.delay = lane.delay - 1"),
    ("IRQ clear wins over set", "self.irq = ((self.irq & ~irq_clr) | irq_set) & 0xFF",
     "self.irq = ((self.irq | irq_set) & ~irq_clr) & 0xFF"),
    ("JMP X-- decrements only when X != 0", "            if a == 2:\n                out.x",
     "            if a == 2 and x:\n                out.x"),
    ("ISR count saturates at 31", "new_cnt = min(lane.isr_count + n, 32)", "new_cnt = min(lane.isr_count + n, 31)"),
    ("PULL fence on count 1", 'elif c["autopull"] and lane.osr_count == 0:',
     'elif c["autopull"] and lane.osr_count == 1:'),
    ("STATUS uses <=", "hit = len(lane.txf) < n", "hit = len(lane.txf) <= n"),
    ("EXEC keeps the delay", "out.delay = 0 if (is_exec or forced) else delay_val", "out.delay = delay_val"),
    ("pads ignore the lane's own drive", "uio_pad = ((oe & self.pins) | (~oe & uio_ext)) & 0xFF",
     "uio_pad = uio_ext & 0xFF"),
    # several lanes (v1.1)
    ("the lowest lane wins a pin", "        for k, lane in enumerate(self.lanes):\n            out, div_n = outs[k]",
     "        for k, lane in reversed(list(enumerate(self.lanes))):\n            out, div_n = outs[k]"),
    ("IRQ rel ignores the lane number", "i = (i & 4) | ((i + lane.index) & 3)", "i = (i & 4) | (i & 3)"),
    ("RESTART restarts every lane", "            if (restart_mask >> k) & 1:\n                lane.restart()",
     "            if restart_mask:\n                lane.restart()"),
    ("PAD_OEINV ignored", "return (self.dirs ^ self.oeinv) & 0xFF", "return self.dirs & 0xFF"),
    ("TX FIFO takes a fifth word", "if len(lane.txf) < FIFO_DEPTH:", "if len(lane.txf) <= FIFO_DEPTH:"),
    # storage extensions (v1.2, docs/isa.md section 9)
    ("TS read after the edge", "src = [self._in_pins(c), x, y, 0, self.ts,", "src = [self._in_pins(c), x, y, 0, self.ts + 1,"),
    ("WAIT timeout does not spend X",
     'for k in ("y", "isr", "isr_count", "osr", "osr_count") + (() if keep_x else ("x",)):',
     'for k in ("x", "y", "isr", "isr_count", "osr", "osr_count"):'),
    ("WAIT timeout never gives up", "stall = False                              # timed out",
     "stall = True                               # timed out"),
    ("every lane uses lane 0's timeout bit", "if stall and (self.nsctrl >> lane.index) & 1:",
     "if stall and self.nsctrl & 1:"),
    ("trigger delay one cycle short", "            if cnt == 0:\n                st, cnt = isa.TRIG_PULSE",
     "            if cnt <= 1:\n                st, cnt = isa.TRIG_PULSE"),
    ("trigger keeps its flag", "                irq_clr |= 1 << flag\n", "                pass\n"),
    ("trigger pin ignores INVERT",
     "level = int(self.trig_state == isa.TRIG_PULSE) ^ ((self.trig_ctrl >> 11) & 1)",
     "level = int(self.trig_state == isa.TRIG_PULSE)"),
    ("match on both edges", "edge = strobe != self.match_last and strobe == (0 if (m >> 9) & 1 else 1)",
     "edge = strobe != self.match_last"),
    ("match ignores the qualifier", "if m & 1 and edge and qual and data:", "if m & 1 and edge and data:"),
    ("CRC takes bits most significant first",
     "isa.crc32c_byte(self.crc_state, self.crc_byte) if self.crc_valid",
     "isa.crc32c_byte(self.crc_state, int(f'{self.crc_byte:08b}'[::-1], 2)) if self.crc_valid"),
    # what the host reads, and chips with fewer lanes (v2 draft, 14.2)
    ("FLEVEL has the two FIFOs the wrong way round", "(len(l.txf) << (8 * k)) | (len(l.rxf) << (8 * k + 4))",
     "(len(l.rxf) << (8 * k)) | (len(l.txf) << (8 * k + 4))"),
    ("a lane that is not there has room", "v = sum(0x01010100 << k", "v = sum(0x01000100 << k", 3),
    ("CFGINFO always says four lanes", "return isa.cfginfo(self.nlanes)", "return isa.cfginfo()", 3),
]


def run_one(name, old, new, seeds, lanes=4):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        shutil.copytree(ROOT / "src", tmp / "src")
        shutil.copytree(ROOT / "sw", tmp / "sw", ignore=shutil.ignore_patterns("__pycache__"))
        lane = tmp / "test" / "lane"
        shutil.copytree(ROOT / "test" / "lane", lane,
                        ignore=shutil.ignore_patterns("sim_build", "results.xml", "diff_*", "__pycache__"))
        f = tmp / "sw" / "nandseq" / "iss.py"
        src = f.read_text()
        if src.count(old) != 1:
            return "ERROR", f"pattern for mutant '{name}' not found exactly once"
        f.write_text(src.replace(old, new))
        # PWD too: a child process keeps the parent's PWD even with a different cwd
        env = dict(os.environ, PWD=str(lane))
        env.pop("NANDSEQ_SW", None)
        r = subprocess.run(["make", f"SEEDS={seeds}", "CYCLES=1500", f"LANES={lanes}"], cwd=lane, env=env,
                           capture_output=True, text=True)
        out = r.stdout + r.stderr
        if "first mismatch" in out:
            seed = next(ln.split("seed ")[1].split(":")[0] for ln in out.splitlines() if "first mismatch" in ln)
            return "CAUGHT", f"first failing seed {seed}"
        if "FAIL=0" in out and "PASS=1" in out:
            return "MISSED", "the differential test passed"
        return "ERROR", "\n".join(out.splitlines()[-25:])


def main():
    seeds = sys.argv[1] if len(sys.argv) > 1 else "40"
    only = sys.argv[2] if len(sys.argv) > 2 else ""
    mutants = [m for m in MUTANTS if only in m[0]]
    counts = {"CAUGHT": 0, "MISSED": 0, "ERROR": 0}
    for name, old, new, *lanes in mutants:                      # lanes: how many the chip has, if not four
        verdict, detail = run_one(name, old, new, seeds, *lanes)
        counts[verdict] += 1
        if verdict == "ERROR":
            print(f"ERROR   {name}\n{detail}", flush=True)
        else:
            print(f"{verdict}  {name}  ({detail})", flush=True)
    print(f"{counts['CAUGHT']}/{len(mutants)} mutants caught, {counts['MISSED']} missed, {counts['ERROR']} errors")
    return 0 if counts["CAUGHT"] == len(mutants) else 1


if __name__ == "__main__":
    sys.exit(main())
