"""The parts of librelane_plugin_hold.py that need no layout tool: which paths can fail, which registers go on the list, and what the
check makes of a layout. The tool itself is replaced by a list of paths, as hold_paths.tcl writes them."""
import importlib
import os
import sys
import types

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
FAST, SLOW = "nom_fast_1p32V_m40C", "nom_slow_1p08V_125C"
SRAM = "dp.g_buf.g_mem.sram"


@pytest.fixture(scope="module")
def hold():
    """The plugin, with stand-ins for the parts of LibreLane it imports."""
    class Step:
        factory = types.SimpleNamespace(register=lambda: lambda c: c)
    names = {"librelane": {}, "librelane.common": {"TclUtils": None}, "librelane.logging": {"info": print}, "librelane.state": {"DesignFormat": types.SimpleNamespace(ODB=0, SPEF=1)},
             "librelane.steps": {"Step": Step, "DeferredStepError": RuntimeError}, "librelane.steps.openroad": {"ResizerStep": Step}}
    saved = {n: sys.modules.get(n) for n in names}
    for n, attributes in names.items():
        sys.modules[n] = types.ModuleType(n)
        vars(sys.modules[n]).update(attributes)
    sys.path.insert(0, ROOT)
    try:
        yield importlib.import_module("librelane_plugin_hold")
    finally:
        sys.path.remove(ROOT)
        sys.modules.pop("librelane_plugin_hold", None)
        for n, m in saved.items():
            sys.modules.pop(n) if m is None else sys.modules.__setitem__(n, m)


def test_kinds(hold):
    assert hold.kind("_1_/Q", "_2_/D", {SRAM}) == "another register"
    assert hold.kind("_1_/Q", "_2_/RESET_B", {SRAM}) == "another register"
    assert hold.kind("_1_/Q", "_1_/D", {SRAM}) == "itself"
    assert hold.kind("_1_/Q", SRAM + "/A_ADDR[3]", {SRAM}) == "the SRAM's inputs"
    assert hold.kind(SRAM + "/A_DOUT[3]", "_1_/D", {SRAM}) == "another register"
    assert hold.kind("ui_in[0]", "_1_/D", {SRAM}) == "pins"
    assert hold.kind("_1_/Q", "uo_out[0]", {SRAM}) == "pins"


def test_list(hold):
    """A register is on the list for a short path from elsewhere, in any corner, and not for one from itself."""
    worst = hold.read_paths([f"{FAST} 0.18 _1_/Q _1_/D", f"{FAST} 0.41 _2_/Q _1_/D",      # holds its value; the other path is long enough
                             f"{FAST} 0.18 _2_/Q _2_/D", f"{FAST} 0.39 _1_/Q _2_/D",      # both kinds, and the one from elsewhere is short
                             f"{FAST} 0.45 _1_/Q _3_/D", f"{SLOW} 0.30 _1_/Q _3_/D",      # short in one corner only
                             f"{SLOW} 0.10 _1_/Q _4_/RESET_B",                             # the reset is a path like any other
                             f"{FAST} 0.05 _1_/Q {SRAM}/A_ADDR[0]", f"{FAST} 0.1 _1_/Q uo_out[0]"], {SRAM})     # no registers
    assert hold.too_near(worst) == {"_2_": (0.39, "_1_/Q"), "_3_": (0.30, "_1_/Q"), "_4_": (0.10, "_1_/Q")}


def test_register_with_too_many_paths_is_listed(hold):
    worst = hold.read_paths([f"{FAST} 0.2 _1_/Q _1_/D", f"{FAST} 0 too_many_to_list/Q _1_/D"], {SRAM})
    assert list(hold.too_near(worst)) == ["_1_"]


GOOD = [f"{FAST} 0.26 _1_/Q _2_/D", f"{SLOW} 0.30 _1_/Q _2_/D", f"{FAST} 0.06 _1_/Q _1_/D", f"{FAST} 0.36 _1_/Q {SRAM}/A_ADDR[0]", f"{FAST} 5.1 ui_in[0] _1_/D"]


def test_check_passes(hold):
    lines, bad, numbers = hold.table(hold.read_paths(GOOD, {SRAM}), [FAST, SLOW], 0.4)
    assert bad == []
    assert numbers == {("another register", FAST): 0.26, ("another register", SLOW): 0.30, ("the SRAM's inputs", FAST): 0.36, ("pins", FAST): 5.1, ("itself", FAST): 0.06}
    assert [line.replace("> ", ">").split()[-3:] for line in lines[1:]] == [["0.25", "+0.260", "+0.300"], ["0.35", "+0.360", ">0.40"], ["0.25", "+5.100", ">0.40"], ["0.05", "+0.060", ">0.40"]]


@pytest.mark.parametrize("line, need", [("0.24 _1_/Q _5_/D", 0.25), ("0.24 _1_/Q _5_/RESET_B", 0.25), (f"0.34 _1_/Q {SRAM}/A_ADDR[1]", 0.35), ("0.24 ui_in[1] _5_/D", 0.25), ("0.04 _5_/Q _5_/D", 0.05)])
def test_check_stops(hold, line, need):
    """One path of any kind with too little slack is enough, in any corner."""
    for corner in (FAST, SLOW):
        _, bad, _ = hold.table(hold.read_paths(GOOD + [f"{corner} {line}"], {SRAM}), [FAST, SLOW], 0.4)
        slack, start, end = line.split()
        assert bad == [(float(slack), need, corner, start, end)]
