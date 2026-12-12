# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""State traces for the differential test.

Both sides produce the same record per clock cycle: a dict of every architectural field (see
iss.state). The RTL side decodes nandseq_core's `dbg_state` bus; the layout below must match the
concatenation at the end of src/nandseq_core.v. Traces are written as JSON lines.
"""
import json

# MSB first, as in the Verilog concatenation
DBG_FIELDS = [
    ("en", 1), ("pc", 5), ("delay", 5), ("stalled", 1), ("xv", 1), ("xl", 16),
    ("x", 32), ("y", 32), ("isr", 32), ("ic", 6), ("osr", 32), ("oc", 6), ("div", 16),
    ("pins", 15), ("dirs", 8), ("irq", 8), ("fdebug", 6),
    ("txl", 3), ("txrd", 2), ("txmem", 128), ("rxl", 3), ("rxrd", 2), ("rxmem", 128),
]
DBG_WIDTH = sum(w for _, w in DBG_FIELDS)            # 488

ORDER = ["en", "pc", "delay", "stalled", "xv", "xl", "x", "y", "isr", "ic", "osr", "oc", "div",
         "pins", "dirs", "irq", "fdebug", "txf", "rxf"]


def _fifo(level, rd, mem):
    words = [(mem >> (32 * i)) & 0xFFFFFFFF for i in range(4)]
    return [words[(rd + k) % 4] for k in range(level)]


def decode_dbg(value):
    """dbg_state (an int) -> the same dict iss.state() returns."""
    f, pos = {}, DBG_WIDTH
    for name, w in DBG_FIELDS:
        pos -= w
        f[name] = (value >> pos) & ((1 << w) - 1)
    out = {k: f[k] for k in ORDER if k in f}
    out["xl"] = f["xl"] if f["xv"] else 0
    out["txf"] = _fifo(f["txl"], f["txrd"], f["txmem"])
    out["rxf"] = _fifo(f["rxl"], f["rxrd"], f["rxmem"])
    return out


def fmt(s):
    """One line per state, hex, compact."""
    parts = []
    for k in ORDER:
        v = s[k]
        if isinstance(v, list):
            parts.append(f"{k}=[{' '.join(f'{w:x}' for w in v)}]")
        elif k in ("x", "y", "isr", "osr"):
            parts.append(f"{k}={v:08x}")
        else:
            parts.append(f"{k}={v:x}")
    return " ".join(parts)


def diff_fields(a, b):
    return [k for k in ORDER if a[k] != b[k]]


def context(rtl_hist, iss_hist, at, width=20):
    """Text showing `width` cycles before and after cycle `at` from both traces."""
    lines = []
    lo, hi = max(0, at - width), min(len(rtl_hist), at + width + 1)
    for c in range(lo, hi):
        mark = ">>" if c == at else "  "
        lines.append(f"{mark} {c:6d} RTL {fmt(rtl_hist[c])}")
        if c < len(iss_hist):
            lines.append(f"{mark} {c:6d} ISS {fmt(iss_hist[c])}")
    return "\n".join(lines)


def write_jsonl(path, hist):
    with open(path, "w") as f:
        for c, s in enumerate(hist):
            f.write(json.dumps({"cyc": c, **s}) + "\n")
