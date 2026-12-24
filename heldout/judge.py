#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The judge: does sigrok's decoder read, from the chip's pins, exactly what was sent?

  python3 heldout/judge.py heldout/results/<decoder>     one attempt at a drawn protocol

An attempt simulates the folder's test_<decoder>.py itself, twice: with the data of the drawn round, and
then with other data, so a list of answers copied from the decoder fails. That takes as long as two times
`make run`: give it the time, because an attempt that is stopped halfway counts too. It does not start if
the RTL is not the frozen one, or if anything outside the folder differs from the commit.

attempts.jsonl gets one line when an attempt starts, before the first simulation, and one with its verdict.
If the second line is missing, the attempt was stopped, or the judge crashed.

The test leaves four files in the folder that harness.py calls OUT:
  plan.json     {"decoder": "can", "wires": {"can_rx": 8}, "options": {"nominal_bitrate": 1000000}, "clock_hz": 40000000}
                wires are lane pin numbers; clock_hz is the chip's clock, at most 40 MHz, and so also
                the sample rate
  expected.txt  what the decoder must say, computed from the test data: one annotation a line, its
                class and its text with a tab between, ordered by the first sample it covers, then by
                the last, then by its class in the order of pool.csv (see in_order)
  samples.bin   what the recorder in tb.v wrote; the judge turns it into samples.sr, a sigrok session
                file, which PulseView opens too
  host.json     what harness.py counted: the bits that the host put into the TX FIFOs, and the bits that
                it wrote anywhere else while recording

PASS needs all of this, with both sets of data:
- the simulation succeeds, and sigrok-cli runs without an error or a message;
- in the compared classes of pool.csv, taken together, the decoder says what expected.txt says, the same
  texts in the same order, nothing missing and nothing extra;
- the decoder reports no error, in an error class or with an error text of pool.csv;
- there are 16 annotations or more and 64 FIFO bits or more, the clock is at most 40 MHz, and the chip
  itself moves at least one of the wires;
- other data gives another expected.txt.
Everything else is FAIL.

sigrok-cli 0.7.2 with libsigrokdecode 0.5.3 (Ubuntu 26.04: apt-get install sigrok-cli). SIGROK_CLI and
SIGROKDECODE_DIR name another copy; the decoder files must be the pinned ones either way.
"""
import csv
import datetime
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pool import DECODERS_SHA256, decoders_hash  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CLI = os.environ.get("SIGROK_CLI", "sigrok-cli")
FOLDERS = [os.environ.get("SIGROKDECODE_DIR"), "/usr/share/libsigrokdecode/decoders",
           "/usr/local/share/libsigrokdecode/decoders", "/opt/homebrew/share/libsigrokdecode/decoders"]
ATTEMPTS = 10
LEAST_ANNOTATIONS, LEAST_BITS = 16, 64
# sigrok brings its own Python: it must not get ours, nor print what Python 3.14 thinks of some decoders' escapes
QUIET = {**{k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}, "PYTHONWARNINGS": "ignore"}


def check_tools():
    out = subprocess.run([CLI, "--version"], capture_output=True, text=True).stdout
    folder = next(Path(f) for f in FOLDERS if f and Path(f).is_dir())
    assert out.startswith("sigrok-cli 0.7.2") and "libsigrokdecode 0.5.3/" in out, out.splitlines()[:1]
    assert decoders_hash(folder) == DECODERS_SHA256, f"{folder} does not hold the pinned decoders"


def pool_row(decoder):
    with open(HERE / "pool.csv", newline="") as f:
        return next(r for r in csv.DictReader(f) if r["decoder"] == decoder)


def classes(decoder):
    """From pool.csv: the compared classes, the error classes, and the texts that report an error."""
    row = pool_row(decoder)
    return row["compared classes"].split(), row["error classes"].split(), [t for t in row["error texts"].split("|") if t]


def run(*args):
    out = subprocess.run([CLI, *map(str, args)], capture_output=True, text=True, env=QUIET)
    if out.returncode or out.stderr.strip():
        raise RuntimeError(f"sigrok-cli: exit {out.returncode}, {out.stderr.strip()[:300]}")
    return out.stdout


def convert(plan, samples):
    """The recording as a sigrok session file next to it, which PulseView opens too."""
    session = Path(samples).with_suffix(".sr")
    session.unlink(missing_ok=True)
    run("-i", samples, "-I", f"binary:numchannels=32:samplerate={plan['clock_hz']}", "-o", session)
    return session


def arguments(plan, session, cls):
    decoder = ":".join([plan["decoder"], *(f"{k}={v}" for k, v in {**plan["wires"], **plan.get("options", {})}.items())])
    return ["-i", session, "-P", decoder, "-A", f"{plan['decoder']}={cls}", "--protocol-decoder-samplenum"]


def annotations(plan, session, cls):
    """What the decoder says in one class: [(first sample, last sample, text)]."""
    out = []
    for line in run(*arguments(plan, session, cls)).splitlines():
        span, text = line.split(" ", 1)
        first, last = span.split("-")
        out.append((int(first), int(last), text.split(": ", 1)[1]))
    return out


def decode(plan, samples):
    """Everything the judge looks at: {class: [(first sample, last sample, text)]}."""
    compared, errors, _ = classes(plan["decoder"])
    session = convert(plan, samples)
    return {c: annotations(plan, session, c) for c in compared + errors}


def in_order(said, compared):
    """The annotations of the compared classes as one list, [(first sample, last sample, class, text)]. The
    order is fixed, so that one recording always gives one list: by first sample, then by last sample, then
    by class in the order of pool.csv; within one class, as the decoder gave them."""
    return sorted(((a, b, c, t) for c in compared for a, b, t in said[c]), key=lambda x: (x[0], x[1], compared.index(x[2])))


def difference(plan, expected, said):
    """Where what the decoder said is not what was expected, or None. `expected` is [(class, text)] in order."""
    got = [(c, t) for _, _, c, t in in_order(said, classes(plan["decoder"])[0])]
    if got == expected:
        return None
    at = next((i for i, (g, w) in enumerate(zip(got, expected)) if g != w), min(len(got), len(expected)))
    show = lambda x: " ".join(x[at]) if at < len(x) else "nothing"   # noqa: E731
    return f"{len(got)} decoded, {len(expected)} expected; number {at + 1} is <{show(got)}>, not <{show(expected)}>"


def reported(plan, said):
    """The errors that the decoder reports: a list of texts."""
    compared, errors, texts = classes(plan["decoder"])
    found = [(c, [t for _, _, t in said[c]]) for c in errors]
    found += [(c, [t for _, _, t in said[c] if any(e in t for e in texts)]) for c in compared]
    return [f"{c}: {len(t)} times, first {t[0]!r}" for c, t in found if t]


def verdict(plan, expected, said):
    """Why this is not a PASS: a list of reasons, empty for a PASS."""
    why = [] if expected else ["nothing expected"]
    if plan["clock_hz"] > 40_000_000:
        why.append("the chip is timed for 40 MHz, not more")
    wrong = difference(plan, expected, said)
    return why + ([wrong] if wrong else []) + reported(plan, said)


def judge(plan, expected, samples):
    """(PASS or not, the reasons, what the decoder said)."""
    try:
        said = decode(plan, samples)
    except RuntimeError as e:
        return False, [str(e)], {}
    why = verdict(plan, expected, said)
    return not why, why, said


def read_expected(path):
    return [tuple(line.split("\t", 1)) for line in Path(path).read_text().splitlines()]


def movers(plan, samples):
    """Who changes the level of each wire: {wire: [times by the chip, times by the test bench]}. A change is the
    chip's if it drives the wire before or after it, so letting go of a wire with a pull-up counts too."""
    count = {name: [0, 0] for name in plan["wires"]}
    last = None
    for sample in array("I", Path(samples).read_bytes()):
        if sample != last and last is not None:
            for name, wire in plan["wires"].items():
                if (sample ^ last) >> wire & 1:
                    chip = 8 <= wire <= 14 or wire < 8 and (sample | last) >> (24 + wire) & 1
                    count[name][0 if chip else 1] += 1
        last = sample
    return count


def frozen(name):
    """The commit that is checked out. Stops if the RTL is not the registered one, or if anything but the
    protocol's own folder differs from the commit."""
    for line in (HERE / "rtl.sha256").read_text().splitlines():
        digest, file = line.split()
        if hashlib.sha256((ROOT / file).read_bytes()).hexdigest() != digest:
            sys.exit(f"{file} is not the frozen one")

    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout.strip()
    changed = git("status", "--porcelain", "--untracked-files=all", "--", "src", "sw", "programs", "test", "docs", "heldout",
                  f":(exclude)heldout/results/{name}")
    if changed:
        sys.exit(f"these differ from the commit, and only heldout/results/{name}/ may:\n{changed}")
    return git("rev-parse", "HEAD")


def once(name, randomness, out, log):
    """Simulate and judge with one set of data: (the reasons against a PASS, what to log, what the decoder said)."""
    out.mkdir(exist_ok=True)
    for f in ("plan.json", "expected.txt", "samples.bin", "samples.sr", "host.json", "results.xml"):
        (out / f).unlink(missing_ok=True)                    # nothing from an earlier run
    # it gets the locked log too: if the judge alone is killed, no other attempt starts on top of this simulation
    sim = subprocess.run(["make", "-C", str(HERE), "run", f"P={name}", f"OUT={out}", f"RANDOMNESS={randomness}"],
                         capture_output=True, text=True, pass_fds=[log.fileno()])
    (out / "sim.log").write_text(sim.stdout + sim.stderr)
    if sim.returncode:
        return [f"the simulation failed: see {out / 'sim.log'}"], {}, {}
    try:
        plan, host = (json.loads((out / f).read_text()) for f in ("plan.json", "host.json"))
        expected = read_expected(out / "expected.txt")
        if plan["decoder"] != name:
            return [f"plan.json is for {plan['decoder']}"], {"plan": plan}, {}
        _, why, said = judge(plan, expected, out / "samples.bin")
        moved = movers(plan, out / "samples.bin")
    except Exception as e:                                   # whatever the test wrote: a FAIL, not a crash
        return [f"the test's files: {type(e).__name__}: {e}"], {}, {}
    if len(expected) < LEAST_ANNOTATIONS:
        why.append(f"{len(expected)} annotations expected: 16 messages have {LEAST_ANNOTATIONS} or more")
    if host["tx_fifo_bits"] < LEAST_BITS:
        why.append(f"the host fed the chip {host['tx_fifo_bits']} bits, not {LEAST_BITS} or more")
    if not any(chip for chip, _ in moved.values()):
        why.append("the chip moves none of the wires")
    # sigrok calls some wires optional that a protocol needs: whoever reads the log shall see which are not there
    absent = [w for w in pool_row(name)["optional wires"].split() if w not in plan["wires"]]
    return why, {"plan": plan, "optional wires not connected": absent, "annotations": len(expected), "host": host,
                 "moved by the chip, by the bench": moved}, said


def attempt(name, folder, log):
    """One attempt, in the log from before its first simulation. Returns the exit code."""
    try:
        fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("an attempt is still running in this folder: wait for it")
    log.seek(0)
    number = sum("started" in json.loads(line) for line in log) + 1
    if number > ATTEMPTS:
        sys.exit(f"{ATTEMPTS} attempts already: that was the last one")
    check_tools()
    commit = frozen(name)
    drawn = (HERE / "randomness.txt").read_text().strip()
    assert re.fullmatch("[0-9a-f]{64}", drawn), "heldout/randomness.txt is not a round's randomness"

    def write(entry):
        log.write(json.dumps({"attempt": number, **entry}) + "\n")
        log.flush()

    def now():
        return f"{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d %H:%M:%S}"
    write({"started": now(), "commit": commit})
    print(f"attempt {number} of {ATTEMPTS} starts; it counts, also if it is stopped", flush=True)

    why, logged, said = once(name, drawn, folder, log)
    entry = {"ended": "", "verdict": "", "why": why, **logged}
    if said:
        print(" ".join(map(str, [CLI, *arguments(logged["plan"], folder / "samples.sr", "<class>")])))
        for a, b, c, t in in_order(said, classes(name)[0]):
            print(f"{a}-{b}\t{c}\t{t}")
    if not why:                                              # and now with data that nobody has seen
        other = folder / "other-data"
        why, entry["other data"], _ = once(name, hashlib.sha256(f"{drawn}:other data".encode()).hexdigest(), other, log)
        if not why and (other / "expected.txt").read_text() == (folder / "expected.txt").read_text():
            why = ["expected.txt does not change with the data"]
        entry["why"] = [f"with other data (see {other.name}/): {w}" for w in why]
    entry["ended"], entry["verdict"] = now(), "FAIL" if entry["why"] else "PASS"
    entry["sha256"] = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(folder.iterdir())
                       if f.suffix in (".pio", ".py", ".json", ".txt", ".bin")}
    write(entry)
    print(f"attempt {number} of {ATTEMPTS}: {entry['verdict']}" + "".join(f"\n  {w}" for w in entry["why"]))
    return 1 if entry["why"] else 0


def main():
    folder = Path(sys.argv[1]).resolve()
    name = folder.name
    if folder.parent != HERE / "results" or not (folder / f"test_{name}.py").exists():
        sys.exit(f"no {folder / f'test_{name}.py'}")
    with open(folder / "attempts.jsonl", "a+") as log:
        return attempt(name, folder, log)


if __name__ == "__main__":
    sys.exit(main())
