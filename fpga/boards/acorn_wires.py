#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""acorn_wires.py DATABASE DIR: Project X-Ray's database goes to DIR, but for some wires: those that take an address from one block RAM to the next one above or below it.

nextpnr-xilinx also takes them through a block RAM that is not in the design. But a 7-series FPGA turns the power of such a block RAM off (UG473 v1.14, "Power Gating of Unused
Block RAMs"), and three bitstreams of Vivado for the same card use these wires only between block RAMs that are in use. In simulation one would see nothing of it. So here nobody
has these wires."""
import json
import sys
from pathlib import Path

source, target = map(Path, sys.argv[1:])
target.mkdir(parents=True, exist_ok=True)
for path in source.iterdir():
    new = target / path.name
    new.unlink(missing_ok=True)
    if path.name in ("tile_type_BRAM_L.json", "tile_type_BRAM_R.json"):
        tile = json.loads(path.read_text())
        kept = {name: pip for name, pip in tile["pips"].items() if not pip["src_wire"].startswith("BRAM_CASCIN")}
        assert len(tile["pips"]) - len(kept) == 120, (path.name, len(tile["pips"]), len(kept))
        new.write_text(json.dumps({**tile, "pips": kept}))
    else:
        new.symlink_to(path)
