#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The draw. Python 3.9 or newer, standard library only.

  python3 heldout/draw.py                 the registered round: its time and, once it is out, the draw
  python3 heldout/draw.py --round 1000    the same with another round (1000 is the test vector)
  python3 heldout/draw.py --plan          before publishing: is there still time? If not, which round to take
  python3 heldout/draw.py --plan --write  the same, and write the new round into draw.json and README.md
  python3 heldout/draw.py --data can 32   the first 32 bytes of the test data of the decoder `can`
  python3 heldout/draw.py --randomness    the registered round's randomness, for heldout/randomness.txt
  python3 heldout/draw.py --interval      what k passes out of 8 say about the whole pool

The rule: a name's ticket is SHA-256 of the round's randomness (64 lowercase hex digits) followed
directly by the name, as ASCII. The 8 names of pool.txt with the smallest tickets are drawn.
"""
import argparse
import datetime
import hashlib
import json
import math
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REG = json.loads((HERE / "draw.json").read_text())
RELAYS = ("https://api.drand.sh", "https://drand.cloudflare.com")
DRAWN = 8


def when(number):
    """UTC time of a round: round 1 comes at the genesis time, then one every period."""
    return datetime.datetime.fromtimestamp(REG["genesis"] + (number - 1) * REG["period"], datetime.timezone.utc)


def round_at(time):
    """The first round at or after a UTC time."""
    return -(-(int(time.timestamp()) - REG["genesis"]) // REG["period"]) + 1


def fetch(number):
    """The round's randomness: two relays must agree, and it must be the SHA-256 of the signature."""
    answers = []
    for relay in RELAYS:
        request = urllib.request.Request(f"{relay}/{REG['chain']}/public/{number}", headers={"User-Agent": "curl"})
        with urllib.request.urlopen(request, timeout=30) as reply:
            answers.append(json.load(reply))
    first = answers[0]
    assert all((a["round"], a["randomness"], a["signature"]) == (number, first["randomness"], first["signature"])
               for a in answers), f"the relays disagree: {answers}"
    assert hashlib.sha256(bytes.fromhex(first["signature"])).hexdigest() == first["randomness"]
    return first["randomness"]


def ticket(randomness, name):
    return hashlib.sha256((randomness + name).encode()).hexdigest()


def draw(randomness, names):
    return sorted(names, key=lambda n: ticket(randomness, n))[:DRAWN]


def payload(randomness, name, count):
    """Test data: SHA-256(randomness:name:0), SHA-256(randomness:name:1), ... one after the other."""
    out = b"".join(hashlib.sha256(f"{randomness}:{name}:{i}".encode()).digest() for i in range(count // 32 + 1))
    return out[:count]


def interval(passed, size):
    """The 95 % interval (two-sided, exact) for how many of the pool would pass: every number for which
    `passed` or a more extreme count has a chance of more than 2.5 % on each side."""
    def chance(good, counts):
        return sum(math.comb(good, x) * math.comb(size - good, DRAWN - x) for x in counts) / math.comb(size, DRAWN)
    fits = [good for good in range(size + 1)
            if chance(good, range(passed, DRAWN + 1)) > 0.025 and chance(good, range(passed + 1)) > 0.025]
    return fits[0], fits[-1]


def plan(now, write):
    hours = REG["public_before_hours"]
    left = (when(REG["round"]) - now).total_seconds() / 3600 - hours
    if left > 1:
        print(f"registered round {REG['round']} ({when(REG['round']):%Y-%m-%d %H:%M} UTC): good if this is public "
              f"in the next {left:.1f} hours")
        return
    # noon UTC, with a day to spare on top of the rule
    noon = (now + datetime.timedelta(hours=hours + 24)).replace(hour=12, minute=0, second=0, microsecond=0)
    if noon < now + datetime.timedelta(hours=hours + 24):
        noon += datetime.timedelta(days=1)
    new = round_at(noon)
    print(f"too late for round {REG['round']}; take round {new} ({when(new):%Y-%m-%d %H:%M} UTC)")
    if write:
        text = (HERE / "README.md").read_text()
        old = f"round {REG['round']}, due {when(REG['round']):%Y-%m-%d %H:%M} UTC"
        assert text.count(old) == 1, f"README.md should say '{old}' once"
        (HERE / "README.md").write_text(text.replace(old, f"round {new}, due {when(new):%Y-%m-%d %H:%M} UTC"))
        (HERE / "draw.json").write_text(json.dumps({**REG, "round": new}, indent=2) + "\n")
        print("draw.json and README.md now say so: review and commit them")


def main():
    p = argparse.ArgumentParser(description="The held-out draw")
    p.add_argument("--round", type=int, default=REG["round"])
    p.add_argument("--plan", action="store_true")
    p.add_argument("--write", action="store_true")
    p.add_argument("--data", nargs=2, metavar=("NAME", "BYTES"))
    p.add_argument("--randomness", action="store_true")
    p.add_argument("--interval", action="store_true")
    a = p.parse_args()
    now = datetime.datetime.now(datetime.timezone.utc)
    if a.plan:
        return plan(now, a.write)
    names = (HERE / "pool.txt").read_text().split()
    if a.interval:
        for k in range(DRAWN + 1):
            low, high = interval(k, len(names))
            print(f"{k} of {DRAWN} pass: {low} to {high} of the {len(names)} ({low / len(names):.0%} to {high / len(names):.0%})")
        return
    if when(a.round) > now:
        print(f"round {a.round} comes at {when(a.round):%Y-%m-%d %H:%M:%S} UTC, in {when(a.round) - now}")
        return
    randomness = fetch(a.round)
    if a.randomness:
        print(randomness)
        return
    if a.data:
        print(payload(randomness, a.data[0], int(a.data[1])).hex())
        return
    print(f"round {a.round}, {when(a.round):%Y-%m-%d %H:%M:%S} UTC\nrandomness {randomness}\n{len(names)} names in the pool; drawn:")
    for i, name in enumerate(draw(randomness, names), 1):
        print(f"  {i}. {name:20} {ticket(randomness, name)}")


if __name__ == "__main__":
    main()
