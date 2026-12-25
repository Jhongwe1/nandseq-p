# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""flow/shape.py: src/project.v, src/config.json and docs/info.md are changed together, back and forth, and nothing
else in them is. Every test works on copies."""
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "flow"))
import shape  # noqa: E402


@pytest.fixture
def files(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    for name in ("config.json", "project.v"):
        shutil.copy(os.path.join(ROOT, "src", name), tmp_path / "src" / name)
    shutil.copy(os.path.join(ROOT, "info.yaml"), tmp_path / "info.yaml")
    shutil.copy(os.path.join(ROOT, "docs", "info.md"), tmp_path / "info.md")
    monkeypatch.setattr(shape, "SRC", tmp_path / "src")
    monkeypatch.setattr(shape, "CONFIG", tmp_path / "src" / "config.json")
    monkeypatch.setattr(shape, "TOP", tmp_path / "src" / "project.v")
    monkeypatch.setattr(shape, "INFO", tmp_path / "info.md")
    return tmp_path


def everything():
    return shape.CONFIG.read_text(), shape.TOP.read_text(), shape.INFO.read_text()


@pytest.mark.parametrize("wanted", shape.SHAPES)
def test_each_shape(files, wanted):
    lanes, words = wanted
    before = shape.settings(shape.CONFIG.read_text())
    shape.write(lanes, words)
    assert shape.shape() == wanted and shape.defaults() == (lanes, {1024: 10, 512: 9}[words])
    now = shape.settings(shape.CONFIG.read_text())
    mine = {"MACROS", *shape.EVERY, "CTS_DISTANCE_BETWEEN_BUFFERS"}
    assert {k: v for k, v in now.items() if k not in mine} == {k: v for k, v in before.items() if k not in mine}
    assert ("CTS_DISTANCE_BETWEEN_BUFFERS" in now) == (lanes == 4)
    (macro, views), = now["MACROS"].items()
    names = views["gds"] + views["lef"] + [f for corner in views["lib"].values() for f in corner]
    assert f"_{words}x32_" in macro and all(macro in name for name in names) and len(names) == 5
    assert list(views["instances"]) == ["dp.g_buf.g_mem.sram"]
    info = shape.INFO.read_text()
    assert f"Its {'three' if lanes == 3 else 'four'} lanes" in info and f"a memory of {words} words" in info
    assert ("`00 00 04 00`, 1024." in info) == (words == 1024)
    assert all(c.split()[0] == "dp.g_buf.g_mem.sram" for c in now["PDN_MACRO_CONNECTIONS"])


def test_there_and_back(files):
    shape.write(4, 1024)
    first = everything()
    for lanes, words in [*shape.SHAPES, (4, 1024)]:
        shape.write(lanes, words)
    assert everything() == first


def test_two_files_that_do_not_agree(files):
    shape.write(4, 1024)
    before = everything()
    for path, old, new in ((shape.TOP, "integer BUF_AW = 10", "integer BUF_AW = 9"), (shape.TOP, "integer LANES  = 4", "integer LANES  = 3"),
                           (shape.CONFIG, "[1303.68, 3.78]", "[3.36, 3.78]"), (shape.CONFIG, '  "CTS_DISTANCE_BETWEEN_BUFFERS": 200,\n', ""),
                           (shape.INFO, "Its four lanes", "Its three lanes"), (shape.INFO, "`00 00 04 00`, 1024.", "`00 00 02 00`, 512.")):
        text = path.read_text()
        assert text.count(old) == 1, old
        path.write_text(text.replace(old, new))
        with pytest.raises(SystemExit, match="^NO: "):
            shape.shape()
        path.write_text(text)
    assert everything() == before and shape.shape() == (4, 1024)


def test_the_configuration_of_a_run(files, capsys):
    shape.write(3, 512)
    run = shape.settings(shape.CONFIG.read_text())
    info = (files / "info.yaml").read_text()
    sources = [line.split('"')[1] for line in info.split("source_files:")[1].split("\n") if line.startswith("    - ")]
    run |= {"DESIGN_NAME": "tt_um_jhongwe1_nandseq", "VERILOG_FILES": [f"dir::{f}" for f in sources], "DIE_AREA": "0 0 1 1"}
    path = files / "config_merged.json"

    def check(**changes):
        path.write_text(json.dumps({k: v for k, v in (run | changes).items() if v is not None}))
        return shape.check(path), capsys.readouterr().out

    assert check()[0] == 0 and check(SYNTH_PARAMETERS=["BUF_AW=9", "LANES=3"])[0] == 0
    for changes in (dict(SYNTH_PARAMETERS=["LANES=4", "BUF_AW=9"]), dict(PL_TARGET_DENSITY_PCT=64), dict(RUN_CTS=None),
                    dict(SOMETHING_MORE=1), dict(VERILOG_FILES=run["VERILOG_FILES"][:-1])):
        code, out = check(**changes)
        assert code == 1 and f"NO  {next(iter(changes))}\n" in out, changes
