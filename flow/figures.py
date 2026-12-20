"""Make the waveform figures of docs/writeup.md (docs/figures/*.svg) from the whole-chip tests.

    source <oss-cad-suite>/environment
    python3 flow/figures.py            # every figure
    python3 flow/figures.py onfi       # one of them, by name

Each figure runs one cocotb test alone on the RTL (make in test/, overwriting test/tb.fst and
test/results.xml), with the plusarg +dump_top so that the waveform holds only the chip's pins. The
window to draw is found from the pins, not from fixed times, so the figures follow the tests.
Pure Python with flow/wave_svg.py; the simulator and fst2vcd come from OSS CAD Suite.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from wave_svg import Fixed, Panel, Row, Trace, svg

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "test"
OUT = ROOT / "docs" / "figures"
CLK_NS = 25.0                                                   # 40 MHz, as in test/test.py
PINS = ["tb.uo_out", "tb.uio_out", "tb.uio_oe", "tb.ui_in"]


def run(testcase, keep):
    """Run one test with +dump_top; copy its waveform to keep; fail loudly if the test failed."""
    env = dict(os.environ, PWD=str(TEST))                     # test/Makefile finds src/ from $(PWD)
    r = subprocess.run(["make", "-B", f"COCOTB_TESTCASE={testcase}", "COCOTB_PLUSARGS=+dump_top"],
                       cwd=TEST, env=env, capture_output=True, text=True)
    cases = ET.parse(TEST / "results.xml").getroot().iter("testcase") if r.returncode == 0 else []
    ran = [(c.get("name"), c.find("failure") is None and c.find("error") is None)
           for c in cases if c.find("skipped") is None]               # the others are listed as skipped
    if r.returncode != 0 or ran != [(testcase, True)]:
        sys.exit(f"{testcase}: make returned {r.returncode}, results {ran}\n{r.stdout[-2000:]}")
    shutil.copy(TEST / "tb.fst", keep)


def bit(name, k, label):
    return Row(label, [name], lambda v: (v[name] >> k) & 1)


def first_after(times, t):
    return next(x for x in times if x > t)


def onfi(tmp):
    """PROGRAM of a 64-byte page with the power cut 40 cycles after 10h (the first of the three cuts
    in test_onfi_3_program_with_power_cut)."""
    fst = tmp / "onfi.fst"
    run("test_onfi_3_program_with_power_cut", fst)
    tr = Trace(str(fst), PINS)
    uo, dq_out, dq_oe = "tb.uo_out", "tb.uio_out", "tb.uio_oe"

    def latched(t, value):                                     # a command cycle: CLE high, WE# rises
        return (tr.at(uo, t) & 1) and tr.at(dq_oe, t) == 0xFF and tr.at(dq_out, t) == value

    we_up = tr.edges(uo, 2)
    t80 = next(t for t in we_up if latched(t, 0x80))
    t10 = next(t for t in we_up if t > t80 and latched(t, 0x10))
    tcut = first_after(tr.edges(uo, 6), t10)
    assert abs((tcut - t10) - (40 + 5) * CLK_NS) < 1e-6, (t10, tcut)   # docs/isa.md 9.3
    rows = [bit(uo, 4, "CE#"), bit(uo, 0, "CLE"), bit(uo, 1, "ALE"), bit(uo, 2, "WE#"), bit(uo, 3, "RE#"),
            Row("DQ[7:0]", [dq_out, dq_oe], lambda v: f"{v[dq_out]:02X}" if v[dq_oe] == 0xFF else None,
                kind="bus"),
            bit("tb.ui_in", 3, "R/B#"), bit(uo, 6, "PCUT")]
    a = Panel("PROGRAM: 80h, five address cycles, 64 data bytes, 10h; then the power cut",
              t80 - 300, tcut + 800, rows, markers=[(t80, "80h"), (tcut, "10h, and the cut 1.1 µs later", "end")],
              ref=t80)
    b = Panel(f"The same, from the 10h cycle: the cut comes {tcut - t10:.0f} ns = (DELAY 40 + 5) clock "
              f"cycles later", t10 - 250, tcut + 250, rows,
              markers=[(t10, "WE# rises: 10h latched"), (tcut, "PCUT rises", "end")], ref=t10)
    svg(tr, [a, b], OUT / "onfi_program_power_cut.svg")


def serial_bytes(tr, name, k, t0, t1, bit_ns):
    """8N1 frames on one pin between t0 and t1: [(start, stop, text)], sampled mid-bit."""
    out, t = [], t0
    falls = [x for x in tr.edges(name, k, rising=False) if t0 <= x < t1]
    for start in falls:
        if start < t:
            continue
        v = sum(((tr.at(name, start + (1.5 + i) * bit_ns) >> k) & 1) << i for i in range(8))
        text = chr(v) if 32 < v < 127 else f"{v:02X}"
        out.append((start, start + 10 * bit_ns, text))
        t = start + 9.5 * bit_ns
    return out


def spi_bytes(tr, sck, data, t0, t1):
    """Bytes on a data pin sampled at rising SCK (mode 0, MSB first): [(first edge, last edge, hex)]."""
    name, k = data
    ups = [x for x in tr.edges(sck[0], sck[1]) if t0 <= x < t1]
    out = []
    for i in range(0, len(ups) - 7, 8):
        v = sum(((tr.at(name, ups[i + j]) >> k) & 1) << (7 - j) for j in range(8))
        out.append((ups[i] - 100, ups[i + 7] + 100, f"{v:02X}"))
    return out


def two_lanes(tmp):
    """Lane 0 runs uart_tx and lane 1 spi_cpha0, both Raspberry Pi programs, started by one write."""
    fst = tmp / "two.fst"
    run("test_two_lanes_uart_and_spi_at_once", fst)
    tr = Trace(str(fst), PINS)
    uo, ui = "tb.uo_out", "tb.ui_in"
    t_tx = tr.edges(uo, 0, rising=False)[0]                   # the first UART start bit
    t_sck = tr.edges(uo, 1)[0]                                 # the first SPI clock
    t0 = min(t_tx, t_sck) - 1500
    uart_bit = 8 * 2 * CLK_NS                                  # uart_tx: 8 ticks a bit, clkdiv 2
    t1 = t0 + 44_000
    rows = [bit(ui, 2, "host CS_N"),
            bit(uo, 0, "lane 0 TX"), Fixed("UART", serial_bytes(tr, uo, 0, t0, t1, uart_bit)),
            bit(uo, 1, "lane 1 SCK"), bit(uo, 2, "MOSI"),
            Fixed("MOSI byte", spi_bytes(tr, (uo, 1), (uo, 2), t0, t1)),
            bit(ui, 4, "MISO"), Fixed("MISO byte", spi_bytes(tr, (uo, 1), (ui, 4), t0, t1))]
    a = Panel("Two lanes at once: UART at 2.5 Mbaud and SPI mode 0, from one 32-word memory",
              t0, t1, rows, markers=[(t_tx, "lane 0's first start bit")], ref=t_tx)
    svg(tr, [a], OUT / "two_lanes_uart_spi.svg")


FIGURES = {"onfi": onfi, "two_lanes": two_lanes}


def main():
    names = sys.argv[1:] or list(FIGURES)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        for n in names:
            FIGURES[n](Path(d))
            print(f"{n}: done")


if __name__ == "__main__":
    main()
