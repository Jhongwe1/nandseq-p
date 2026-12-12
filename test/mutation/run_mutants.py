# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Check the checker: put one known bug at a time into a copy of the model and run the differential
test against the unchanged RTL. Every mutant must be caught. Usage: python run_mutants.py [seeds]"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MUTANTS = [
    ("wrap uses WRAP_BOTTOM", 'elif self.pc == c["wrap_top"]:', 'elif self.pc == c["wrap_bottom"]:'),
    ("side-set on every stalled tick", "if first and ss_on and ss_n:", "if ss_on and ss_n:"),
    ("no autopull refill on delay ticks", "            out.delay = self.delay - 1\n            self._refill(c, out)",
     "            out.delay = self.delay - 1"),
    ("IRQ clear wins over set", "self.irq = ((self.irq & ~irq_clr) | irq_set) & 0xFF",
     "self.irq = ((self.irq | irq_set) & ~irq_clr) & 0xFF"),
    ("JMP X-- decrements only when X != 0", "            if a == 2:\n                out.x", "            if a == 2 and x:\n                out.x"),
    ("ISR count saturates at 31", "new_cnt = min(self.isr_count + n, 32)", "new_cnt = min(self.isr_count + n, 31)"),
    ("PULL fence on count 1", 'elif c["autopull"] and self.osr_count == 0:', 'elif c["autopull"] and self.osr_count == 1:'),
    ("STATUS uses <=", "hit = len(self.txf) < n", "hit = len(self.txf) <= n"),
    ("EXEC keeps the delay", "out.delay = 0 if (is_exec or forced) else delay_val", "out.delay = delay_val"),
    ("pads ignore the lane's own drive", "uio_pad = ((self.dirs & self.pins) | (~self.dirs & uio_ext)) & 0xFF",
     "uio_pad = uio_ext & 0xFF"),
]


def main():
    seeds = sys.argv[1] if len(sys.argv) > 1 else "40"
    caught = 0
    for name, old, new in MUTANTS:
        with tempfile.TemporaryDirectory() as tmp:
            sw = Path(tmp) / "sw"
            shutil.copytree(ROOT / "sw", sw)
            f = sw / "nandseq" / "iss.py"
            src = f.read_text()
            assert src.count(old) == 1, f"mutant '{name}': pattern not found exactly once"
            f.write_text(src.replace(old, new))
            env = dict(os.environ, NANDSEQ_SW=str(sw), SEEDS=seeds, CYCLES="1500")
            r = subprocess.run(["make", "-s"], cwd=ROOT / "test" / "lane", env=env, capture_output=True, text=True)
            out = r.stdout + r.stderr
            hit = "first mismatch" in out
            seed = next((ln.split("seed ")[1].split(":")[0] for ln in out.splitlines() if "first mismatch" in ln), "-")
            caught += hit
            print(f"{'CAUGHT' if hit else 'MISSED'}  {name}  (first failing seed {seed})", flush=True)
    for p in (ROOT / "test" / "lane").glob("diff_*.jsonl"):
        p.unlink()
    print(f"{caught}/{len(MUTANTS)} mutants caught")
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main())
