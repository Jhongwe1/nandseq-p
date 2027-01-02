#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Judge a published result once more. One to five minutes for each protocol.

  python3 heldout/results/again.py dali       one or more names; the logs are in heldout/build/again/<name>/

In a new clone, at the commit that the protocol was judged at, with nothing added but its published files:
1. The judge comes to the verdict that attempts.jsonl ends with, and the test makes the same files again. One of them is
   the recording of all pins, so it is the same byte for byte. Only in em4100 may one input be a sample early or late, see
   RACE: the test moves that one, and not the chip.
2. The listener hears the recorded wires and hands the host the same messages.
3. The chip that is submitted is a later version. On its RTL the same program and test give the same recording, with
   both sets of data. Only src/ is another one there, and the memory models that it needs.

It is a check, not an attempt: the published attempts.jsonl stays as it is. Needs a full clone of this repository and
what the judge needs: Icarus Verilog, the packages of test/requirements.txt, and sigrok-cli 0.7.2 (Ubuntu 26.04 has it).
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
from array import array
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SUBMITTED = "v2.0-rc1"
# The test of em4100 moves ui_in[3], pin 19 of the recording, at the falling edge of the clock: the field of the reader. tb.v takes its
# samples at the same edge, and which of the two comes first depends on the simulator. Icarus Verilog 14 made the published recording;
# 12, which Ubuntu 26.04 has, shows the field one sample earlier. The chip looks at the rising edge, so for it both are the same.
RACE = {"em4100": 19}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).exists() else "no file"


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout


def clone(folder, name, commit):
    """This repository at one commit, and the published files of the protocol but its log."""
    subprocess.run(["git", "clone", "-q", "--no-checkout", str(ROOT), str(folder)], check=True)
    git(folder, "checkout", "-q", "--detach", commit)
    to = folder / "heldout/results" / name
    to.mkdir(parents=True)
    for file in git(ROOT, "ls-files", "--", f"heldout/results/{name}").split():
        if not file.endswith("/attempts.jsonl"):
            shutil.copy(ROOT / file, to)
    return folder


def run(log, *command):
    with open(log, "w") as f:
        return subprocess.run([str(c) for c in command], stdout=f, stderr=subprocess.STDOUT).returncode == 0


def judge(out, name, commit):
    """The judge, and then the listener: (what the judge has logged, whether the listener's test passes)."""
    chip = clone(out / "judge", name, commit)
    folder = chip / "heldout/results" / name
    run(out / "judge.log", sys.executable, chip / "heldout/judge.py", folder)
    lines = (folder / "attempts.jsonl").read_text().splitlines() if (folder / "attempts.jsonl").exists() else ["{}"]
    heard = (folder / "test_listen.py").exists() and run(out / "listen.log", "make", "-C", chip / "heldout", "listen", f"P={name}")
    return json.loads(lines[-1]), heard


def submitted(out, name, commit, kind, randomness):
    """The same program and test on the RTL of the later chip: whether the test passes."""
    chip = clone(out / kind, name, commit)
    git(chip, "checkout", "-q", SUBMITTED, "--", "src", "test/sram_model")
    files = re.search(r"source_files:\s*\n((?:\s*- .*\n)+)", git(chip, "show", f"{SUBMITTED}:info.yaml"))[1]
    sources = [chip / "src" / f for f in re.findall(r'"(.+?)"', files)] + sorted(chip.glob("test/sram_model/*.v"))
    result = out / kind / "out"
    result.mkdir()
    return run(out / f"{kind}.log", "make", "-C", chip / "heldout", "-f", "sim.mk", f"TESTS=test_{name}", f"DIR=results/{name}",
               f"OUT={result}", f"RANDOMNESS={randomness}", "VERILOG_SOURCES=" + " ".join(map(str, [*sources, chip / "heldout/tb.v"])),
               f"COMPILE_ARGS=-I{chip / 'src'} -DSIM -DFUNCTIONAL") \
        and run(out / f"{kind}.check.log", sys.executable, "-m", "cocotb_tools.check_results", result / "results.xml")


def only_the_race(name, published, now):
    """Are these two recordings the same, but for the one input in RACE, which is one sample early or late from end to end?"""
    bit = 1 << RACE[name] if name in RACE else 0
    if not bit or len(published) != len(now) or any((a ^ b) & ~bit for a, b in zip(published, now)):
        return False
    return any(all((a ^ b) & bit == 0 for a, b in zip(early, late[1:])) for early, late in ((now, published), (published, now)))


def again(name):
    """Prints a line for each check. Returns how many failed."""
    log = [json.loads(line) for line in open(HERE / name / "attempts.jsonl")]
    commit, last = log[0]["commit"], [entry for entry in log if "ended" in entry][-1]
    out = HERE.parent / "build/again" / name
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    drawn = git(ROOT, "show", f"{commit}:heldout/randomness.txt").strip()
    other = hashlib.sha256(f"{drawn}:other data".encode()).hexdigest()
    with ThreadPoolExecutor() as pool:
        judged = pool.submit(judge, out, name, commit)
        later = [pool.submit(submitted, out, name, commit, kind, r) for kind, r in (("later", drawn), ("later-other", other))]
        now, heard = judged.result()
        later = [x.result() for x in later]
    folder = out / "judge/heldout/results" / name
    bad = 0

    def say(good, text):
        nonlocal bad
        bad += not good
        print(f"{name}: {'ok' if good else 'NO'}  {text}", flush=True)
    say(now.get("verdict") == last["verdict"], f"the judge says {now.get('verdict')} at {commit[:7]}; attempt {last['attempt']} was a {last['verdict']}")
    differ = [f for f, h in last["sha256"].items() if now.get("sha256", {}).get(f) != h]
    race = False
    if differ == ["samples.bin"] and name in RACE:
        from table import recording
        race = only_the_race(name, recording(name, last), array("I", (folder / "samples.bin").read_bytes()))
    if race:
        say(True, f"the files are the same as in that attempt. So is the recording, but for ui_in[{RACE[name] - 16}], which the test moves and not the chip: it is one sample off")
    else:
        say(not differ, f"{', '.join(differ)}: not as in that attempt" if differ else f"the files are the same as in that attempt, the recording too ({(folder / 'samples.bin').stat().st_size:,} bytes)")
    if (HERE / name / "test_listen.py").exists():
        say(heard, "the listener hears the same messages" if heard else f"the listener: see {out / 'listen.log'}")
    for passed, kind, there in zip(later, ("later", "later-other"), (folder, folder / "other-data")):
        same = passed and sha256(out / kind / "out/samples.bin") == sha256(there / "samples.bin")
        what = "the drawn data" if kind == "later" else "the other data"
        say(same, f"{SUBMITTED} gives the same recording with {what}" if same else f"{SUBMITTED}, {what}: not the same recording, see {out / kind}.log")
    return bad


if __name__ == "__main__":
    if len(sys.argv) < 2 or not all((HERE / n / "attempts.jsonl").exists() for n in sys.argv[1:]):
        sys.exit(__doc__)
    sys.exit(1 if sum(map(again, sys.argv[1:])) else 0)
