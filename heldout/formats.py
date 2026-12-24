#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""How each decoder writes what it reads: examples of every compared class, from what sigrok's own tests
expect. The sessions get this instead of the decoders' source.

  python3 heldout/formats.py <sigrok-test checked out at b5a39370cde7> > heldout/formats.txt
"""
import csv
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
print("# decoder, compared class: one example of every form of the text, from sigrok-test b5a39370cde7")
with open(HERE / "pool.csv", newline="") as f:
    rows = [r for r in csv.DictReader(f) if r["compared classes"]]
for row in rows:
    name, forms = row["decoder"], {}
    folder = Path(sys.argv[1]) / "decoder" / "test" / name
    for file in sorted(p for p in folder.rglob("*") if p.suffix in (".output", ".out")):
        for line in file.read_text(errors="replace").splitlines():
            m = re.match(r'\d+-\d+ (\S+): (\S+?): "(.*?)"(?: "|$)', line)
            if m and m[1] == name:
                form = re.sub(r"[0-9a-fA-F]+", "#", m[3])
                forms.setdefault(m[2], {}).setdefault(form, m[3])
    for cls in row["compared classes"].split():
        examples = forms.get(cls, {}).values()
        print(f"{name}, {cls}: " + (" | ".join(examples) if examples else "(none in sigrok's tests)"))
