# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The shape of the chip under test: LANES and BUF_WORDS (0: no BUF).

It comes from the build, not from the chip, so that a test can ask whether the chip tells the truth about
itself (DBG_CFGINFO, DP_INFO). For the RTL that is make LANES=... BUF_AW=..., else the defaults in
project.v; for a netlist, the names of its nets, which keep the path of the lane they came from, and its
SRAM macro."""
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _parameter(name):
    default = re.search(rf"parameter integer {name}\s*=\s*(\d+)", (HERE.parent / "src" / "project.v").read_text())
    return int(os.environ.get(name) or default.group(1))


if os.environ.get("GATES") == "yes":
    _netlist = (HERE / "gate_level_netlist.v").read_text()
    _lanes = {int(k) for k in re.findall(r"core\.lane\[(\d+)\]", _netlist)}
    assert _lanes, "gate_level_netlist.v has no net named core.lane[...]: how many lanes does it have?"
    LANES = max(_lanes) + 1
    _macro = re.search(r"\bRM_IHPSG13_1P_(\d+)x32_", _netlist)
    BUF_WORDS = int(_macro.group(1)) if _macro else 0
else:
    LANES = _parameter("LANES")
    BUF_WORDS = 1 << _parameter("BUF_AW") if _parameter("BUF_AW") else 0
