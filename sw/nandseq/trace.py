# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""State traces for the differential test.

Both sides produce the same record per clock cycle: a dict of every architectural field (see
iss.state). The RTL side decodes nandseq_core's `dbg_state` bus; the layouts below must match the
concatenations at the end of src/nandseq_lane.v and src/nandseq_core.v. The RTL record also carries
each lane's prefetched instruction (`ir`), which is not architectural: the test checks it against the
memory instead of against the model. Traces are written as JSON lines.
"""
import json

# One lane, MSB first, as in nandseq_lane's dbg_state
LANE_FIELDS = [
    ("en", 1), ("pc", 5), ("delay", 5), ("stalled", 1), ("xv", 1), ("xl", 16),
    ("x", 32), ("y", 32), ("isr", 32), ("ic", 6), ("osr", 32), ("oc", 6), ("div", 16), ("fdebug", 6),
    ("clkdiv", 16), ("execctrl", 31), ("shiftctrl", 32), ("pinctrl", 32), ("ir", 16),
    ("txl", 3), ("txrd", 2), ("txmem", 128), ("rxl", 3), ("rxrd", 2), ("rxmem", 128), ("fv", 1), ("fi", 16),
]
LANE_WIDTH = sum(w for _, w in LANE_FIELDS)           # 601
SHARED_FIELDS = [("imem", 512), ("pins", 15), ("dirs", 8), ("oeinv", 8), ("irq", 8)] + [
    # storage extensions (docs/isa.md section 9), as in iss.ext_state
    ("ts", 32), ("nsctrl", 4), ("tctrl", 12), ("tdelay", 24), ("twidth", 24), ("tstate", 3), ("tcnt", 24),
    ("mctrl", 32), ("mlast", 1), ("cctrl", 4), ("crc", 32), ("cvalid", 1), ("cbyte", 8)]
SHARED_WIDTH = sum(w for _, w in SHARED_FIELDS)       # 752
EXT_ORDER = [name for name, _ in SHARED_FIELDS[5:]]

LANE_ORDER = ["en", "pc", "delay", "stalled", "xv", "xl", "fv", "fi", "x", "y", "isr", "ic", "osr", "oc",
              "div", "fdebug", "clkdiv", "execctrl", "shiftctrl", "pinctrl", "txf", "rxf"]
HEX32 = ("x", "y", "isr", "osr", "execctrl", "shiftctrl", "pinctrl")


def dbg_width(lanes):
    return SHARED_WIDTH + LANE_WIDTH * lanes


def _fields(value, layout, width):
    f, pos = {}, width
    for name, w in layout:
        pos -= w
        f[name] = (value >> pos) & ((1 << w) - 1)
    return f


def _fifo(level, rd, mem):
    words = [(mem >> (32 * i)) & 0xFFFFFFFF for i in range(4)]
    return [words[(rd + k) % 4] for k in range(level)]


def decode_dbg(value, lanes, uo=None):
    """dbg_state (an int) and the uo_lane output -> the dict iss.state() returns, plus each lane's `ir`."""
    lane_recs = []
    for k in range(lanes):
        f = _fields(value >> (LANE_WIDTH * k), LANE_FIELDS, LANE_WIDTH)
        rec = {n: f[n] for n in LANE_ORDER if n in f}
        rec["xl"] = f["xl"] if f["xv"] else 0
        rec["fi"] = f["fi"] if f["fv"] else 0
        rec["txf"] = _fifo(f["txl"], f["txrd"], f["txmem"])
        rec["rxf"] = _fifo(f["rxl"], f["rxrd"], f["rxmem"])
        rec["ir"] = f["ir"]
        lane_recs.append(rec)
    s = _fields(value >> (LANE_WIDTH * lanes), SHARED_FIELDS, SHARED_WIDTH)
    imem = [(s["imem"] >> (16 * a)) & 0xFFFF for a in range(32)]
    return {"pins": s["pins"], "dirs": s["dirs"], "oeinv": s["oeinv"], "irq": s["irq"], "imem": imem,
            "uo": uo, "ext": {n: s[n] for n in EXT_ORDER}, "lanes": lane_recs}


def architectural(rec):
    """The record without RTL-only fields, for comparison with the model."""
    return {**rec, "lanes": [{k: v for k, v in l.items() if k != "ir"} for l in rec["lanes"]]}


def fmt(s):
    """One line per state, hex, compact (the memory is left out: see the JSON traces)."""
    parts = [f"pins={s['pins']:x} dirs={s['dirs']:x} oeinv={s['oeinv']:x} irq={s['irq']:x} uo={s['uo']:x}",
             "ext: " + " ".join(f"{n}={s['ext'][n]:x}" for n in EXT_ORDER)]
    for k, l in enumerate(s["lanes"]):
        items = []
        for name in LANE_ORDER:
            v = l[name]
            if isinstance(v, list):
                items.append(f"{name}=[{' '.join(f'{w:x}' for w in v)}]")
            elif name in HEX32:
                items.append(f"{name}={v:08x}")
            else:
                items.append(f"{name}={v:x}")
        parts.append(f"L{k}: " + " ".join(items))
    return "\n           ".join(parts)


def diff_fields(a, b):
    out = [k for k in ("pins", "dirs", "oeinv", "irq", "imem", "uo") if a[k] != b[k]]
    out += [f"ext.{n}" for n in EXT_ORDER if a["ext"][n] != b["ext"][n]]
    for k, (la, lb) in enumerate(zip(a["lanes"], b["lanes"])):
        out += [f"lane{k}.{n}" for n in LANE_ORDER if la[n] != lb[n]]
    return out


def context(rtl_hist, iss_hist, at, width=12):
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
