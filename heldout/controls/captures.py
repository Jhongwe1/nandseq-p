#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Does the judge work for every decoder of the pool, and not only for the three controls?

  python3 heldout/controls/captures.py [--write] [decoder ...]

sigrok keeps captures of real devices, and what its decoders should say about them. This script fetches
both, in the versions of December 2019, when libsigrokdecode 0.5.3 came out (about 300 MB, into
heldout/build/), and puts each capture through judge.py:

- the judge must read what sigrok expects, in every class that it looks at, and say PASS, or FAIL if the
  device made real errors on the wire (or if there is nothing to read: one of the swd captures);
- with that list damaged, it must see the difference: two neighbours swapped (of one class, and of two),
  one entry missing, one twice, one text changed.

The counts are in sigrok-tests.csv; --write puts them there. It takes about five minutes on four cores, plus
the download; PROCESSES sets how many run at once.
"""
import csv
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from array import array
from collections import Counter
from pathlib import Path

HELDOUT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HELDOUT))
from judge import check_tools, classes, decode, difference, in_order, reported, verdict  # noqa: E402

SOURCES = {"sigrok-test": "b5a39370cde7486b80e76d4e6372cbbcadc94067", "sigrok-dumps": "37b5193ae56f60ee5413d0cc0b6f56a7a8f3e7f2"}
UNIT = {"Hz": 1, "kHz": 10**3, "MHz": 10**6, "GHz": 10**9}
MOST = 90_000_000                      # a longer capture is thinned to fewer samples than this
PROCESSES = int(os.environ.get("PROCESSES", 4))


def fetch(name):
    """One of sigrok's repositories at its pinned commit."""
    folder = HELDOUT / "build" / name
    if not (folder / ".git").is_dir():
        for args in (["init", "-q", folder],
                     ["-C", folder, "fetch", "-q", "--depth", "1", f"https://github.com/sigrokproject/{name}.git", SOURCES[name]],
                     ["-C", folder, "-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"]):
            subprocess.run(["git", *map(str, args)], check=True)
    at = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    assert at == SOURCES[name], f"{folder} is at {at}"
    return folder


def tests(folder, name):
    """sigrok's tests of one decoder that run it alone and compare its annotations."""
    found = []
    for line in (folder / name / "test.conf").read_text().splitlines():
        word = line.split() or ["#"]
        if word[0] == "test":
            found.append({"name": word[1], "decoders": []})
        elif word[0] == "protocol-decoder":
            pairs = list(zip(word[2::2], word[3::2]))
            found[-1]["decoders"].append(word[1])
            found[-1]["wires"] = {k: int(v) for k, v in (p.split("=") for kind, p in pairs if kind == "channel")}
            found[-1]["options"] = dict(p.split("=") for kind, p in pairs if kind == "option")
            found[-1]["before"] = {k: int(v) for k, v in (p.split("=") for kind, p in pairs if kind == "initial_pin")}
        elif word[0] == "input":
            found[-1]["input"] = word[1]
        elif word[0] == "output" and word[1:3] == [name, "annotation"] and "match" in word and "class" not in word:
            found[-1]["expected"] = word[word.index("match") + 1]
    return [t for t in found if "expected" in t and t["decoders"] == [name]]


def capture(path, wires):
    """(sample rate, samples with the decoder's wires on bits 0, 1, 2 ...), thinned if it is very long."""
    def ours(sample):
        return sum((sample >> bit & 1) << n for n, bit in enumerate(wires.values()))
    out, levels = array("I"), {}       # levels: what a sample of the capture is as one of ours
    with zipfile.ZipFile(path) as z:
        meta = z.read("metadata").decode()
        size = int(re.search(r"unitsize\s*=\s*(\d+)", meta)[1])
        rate = re.search(r"samplerate\s*=\s*([\d.]+)\s*(\w+)", meta)
        parts = sorted((n for n in z.namelist() if n.startswith("logic-1")), key=lambda n: [int(x) for x in re.findall(r"\d+", n)])
        step = sum(z.getinfo(n).file_size for n in parts) // size // MOST + 1
        rest, skip = b"", 0            # what is left of a part: bytes of a cut sample, samples to pass over
        for part in parts:
            raw = rest + z.read(part)
            whole = len(raw) // size
            rest = raw[whole * size:]
            if size == 1:
                out.extend(raw[skip:whole:step].translate(bytes(map(ours, range(256)))))
            else:
                for i in range(skip * size, whole * size, size * step):
                    sample = raw[i:i + size]
                    if sample not in levels:
                        levels[sample] = ours(int.from_bytes(sample, "little"))
                    out.append(levels[sample])
            skip = (skip - whole) % step
    # a few captures have no rate: their decoders don't use one, but sigrok-cli wants a number
    return int(float(rate[1]) * UNIT[rate[2]]) // step if rate else 1_000_000, out


def expectation(path, name, wanted):
    """What sigrok expects, in the form of judge.decode()."""
    said = {c: [] for c in wanted}
    for line in path.read_text(errors="replace").splitlines():
        m = re.match(r'(\d+)-(\d+) (\S+): (\S+?): "(.*?)"(?: "|$)', line)
        if m and m[3] == name and m[4] in said:
            said[m[4]].append((int(m[1]), int(m[2]), m[5]))
    return said


def damaged(good):
    """The list with one thing wrong, in up to five ways."""
    middle = len(good) // 2
    for two_classes in (False, True):
        for i in sorted(range(len(good) - 1), key=lambda i: abs(i - middle)):
            if good[i] != good[i + 1] and (good[i][0] != good[i + 1][0]) == two_classes:
                yield [*good[:i], good[i + 1], good[i], *good[i + 2:]]
                break
    yield good[:middle] + good[middle + 1:]
    yield good[:middle] + good[middle:middle + 1] + good[middle:]
    cls, text = good[middle]
    yield [*good[:middle], (cls, text[:-1] + ("0" if text[-1] != "0" else "1")), *good[middle + 1:]]


def check(name):
    """One decoder: (its name, the counts, what is wrong)."""
    folder, dumps = HELDOUT / "build" / "sigrok-test" / "decoder" / "test", HELDOUT / "build" / "sigrok-dumps"
    compared, errors, _ = classes(name)
    count, wrong = {"captures": 0, "agree": 0, "pass": 0, "damaged lists": 0, "rejected": 0}, []
    for t in tests(folder, name):
        wanted = expectation(folder / name / t["expected"], name, compared + errors)
        rate, samples = capture(dumps / t["input"], t["wires"])
        if t["before"]:                    # the levels before the capture: one more sample
            samples.insert(0, sum(t["before"].get(k, samples[0] >> n & 1) << n for n, k in enumerate(t["wires"])))
        plan = {"decoder": name, "wires": {k: n for n, k in enumerate(t["wires"])}, "options": t["options"],
                "clock_hz": min(rate, 40_000_000)}
        good = [(c, x) for _, _, c, x in in_order(wanted, compared)]
        with tempfile.TemporaryDirectory(dir=HELDOUT / "build") as tmp:
            with open(Path(tmp) / "samples.bin", "wb") as f:
                samples.tofile(f)
            del samples
            said = decode({**plan, "clock_hz": rate}, Path(tmp) / "samples.bin")
        why = verdict(plan, good, said)
        same = not difference(plan, good, said) and all([r[2] for r in said[c]] == [r[2] for r in wanted[c]] for c in errors)
        # a FAIL is right if the device made errors, or if sigrok expects nothing (one of swd, with strict_start)
        agrees = same and bool(why) == bool(reported(plan, wanted) or not good)
        count["captures"] += 1
        count["pass"] += not why
        count["agree"] += agrees
        if not agrees:
            wrong.append(f"{name}/{t['name']}: {'; '.join(why) or 'PASS'}")
        for bad in damaged(good) if good else ():
            count["damaged lists"] += 1
            count["rejected"] += bool(difference(plan, bad, said))
    if not count["captures"] == count["agree"] > 0 or count["damaged lists"] != count["rejected"]:
        wrong.append(f"{name}: WRONG")
    return name, count, wrong


def main():
    names = [a for a in sys.argv[1:] if a != "--write"] or (HELDOUT / "pool.txt").read_text().split()
    (HELDOUT / "build").mkdir(exist_ok=True)
    for repository in SOURCES:
        fetch(repository)
    check_tools()
    with open(HELDOUT / "sigrok-tests.csv", newline="") as f:
        table = list(csv.DictReader(f))
    bad, sums = 0, Counter()
    with multiprocessing.Pool(PROCESSES) as pool:
        for name, count, wrong in pool.imap(check, names):
            row = next(r for r in table if r["decoder"] == name)
            if "--write" in sys.argv:
                row.update(count)
            elif any(row.get(k) != str(v) for k, v in count.items()):
                wrong.append(f"sigrok-tests.csv says otherwise: {row}")
            print(f"{name:20} " + ", ".join(f"{v} {k}" for k, v in count.items()) + "".join(f"\n  {w}" for w in wrong), flush=True)
            bad += bool(wrong)
            sums.update(count)
    print(f"{len(names)} decoders, " + ", ".join(f"{v} {k}" for k, v in sums.items()) + (f"; {bad} WRONG" if bad else ""))
    if "--write" in sys.argv:
        columns = ["decoder", "run", "passed", *sums]
        with open(HELDOUT / "sigrok-tests.csv", "w", newline="") as f:
            out = csv.DictWriter(f, columns, lineterminator="\n", restval="")
            out.writeheader()
            out.writerows(table)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
