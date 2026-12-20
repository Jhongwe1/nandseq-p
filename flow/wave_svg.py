"""Draw digital waveforms from a simulation as an SVG image, for the write-up's figures.

    trace = Trace("test/tb.fst", ["tb.uo_out", "tb.ui_in"])
    cle = Row("CLE", ["tb.uo_out"], lambda v: v["tb.uo_out"] & 1)
    dq = Row("DQ", ["tb.uio_out", "tb.uio_oe"], dq_label, kind="bus")
    svg(trace, [Panel("PROGRAM", t0, t1, [cle, dq], markers=[(t, "10h")])], "fig.svg")

Times are in ns. A row is a function of the signals it names, evaluated at every change of any of
them: kind "bit" draws 0 and 1 (None draws X), kind "bus" draws one labelled segment per value (None
draws a high-impedance line). flow/figures.py makes the write-up's figures with it.

Pure Python, no packages. A .fst file is read through fst2vcd (OSS CAD Suite), as in gl_xcheck.py.
"""
import bisect
import re
from html import escape

from gl_xcheck import UNIT_NS, vcd_lines


class Trace:
    """The value changes of a few signals, by full name (scopes joined with dots, e.g. tb.uo_out).
    A value is an int, or None while any of its bits is x or z."""

    def __init__(self, path, names):
        lines = vcd_lines(path)
        want, scope, timescale, ident = set(names), [], [], {}
        in_timescale = False
        for line in lines:
            s = line.strip()
            if in_timescale or s.startswith("$timescale"):
                timescale += [w for w in s.split() if w not in ("$timescale", "$end")]
                in_timescale = not s.endswith("$end")
            elif s.startswith("$scope"):
                scope.append(s.split()[2])
            elif s.startswith("$upscope"):
                scope.pop()
            elif s.startswith("$var"):
                f = s.split()
                name = ".".join(scope + [f[4]])
                if name in want and name not in ident.values():
                    ident[f[3]] = name
            elif s.startswith("$enddefinitions"):
                break
        missing = want - set(ident.values())
        if missing:
            raise KeyError(f"not in {path}: {sorted(missing)}")
        m = re.fullmatch(r"(\d+)\s*([a-z]+)", "".join(timescale))
        unit = int(m.group(1)) * UNIT_NS[m.group(2)]          # ns per time unit of the file
        self.t = {n: [] for n in names}                         # change times, ns
        self.v = {n: [] for n in names}                         # values from those times on
        now = 0.0
        for line in lines:
            c = line[0]
            if c == "#":
                now = int(line[1:]) * unit
                continue
            if c in "01xzXZ":
                bits, i = c, line[1:].strip()
            elif c in "bB":
                bits, i = line[1:].split()
            else:
                continue
            name = ident.get(i)
            if name is None:
                continue
            val = None if any(ch in bits for ch in "xzXZ") else int(bits, 2)
            ts, vs = self.t[name], self.v[name]
            if ts and ts[-1] == now:
                vs[-1] = val
            elif not vs or vs[-1] != val:
                ts.append(now)
                vs.append(val)
        lines.close()

    def at(self, name, t):
        i = bisect.bisect_right(self.t[name], t) - 1
        return self.v[name][i] if i >= 0 else None

    def edges(self, name, bit, rising=True):
        """Times where one bit of a signal goes 0 to 1 (or 1 to 0)."""
        out, prev = [], None
        for t, v in zip(self.t[name], self.v[name]):
            b = None if v is None else (v >> bit) & 1
            if prev is not None and b is not None and b != prev and b == int(rising):
                out.append(t)
            prev = b
        return out


class Row:
    def __init__(self, label, deps, fn, kind="bit"):
        self.label, self.deps, self.fn, self.kind = label, deps, fn, kind

    def segments(self, trace, t0, t1):
        """[(start, end, value)] covering t0..t1, consecutive values different."""
        times = sorted({t for d in self.deps for t in trace.t[d] if t0 < t < t1})
        segs = []
        for a, b in zip([t0] + times, times + [t1]):
            vals = {d: trace.at(d, a) for d in self.deps}
            try:
                v = self.fn(vals)
            except TypeError:                                   # a dependency is x or z
                v = None
            if segs and segs[-1][2] == v:
                segs[-1] = (segs[-1][0], b, v)
            else:
                segs.append((a, b, v))
        return segs


class Fixed(Row):
    """A row with given segments [(start, end, label)], e.g. bytes decoded from a serial line."""

    def __init__(self, label, segs):
        super().__init__(label, [], None, kind="bus")
        self.segs = segs

    def segments(self, trace, t0, t1):
        out, t = [], t0
        for a, b, v in sorted(self.segs):
            if b <= t0 or a >= t1:
                continue
            a, b = max(a, t0), min(b, t1)
            if a > t:
                out.append((t, a, None))
            out.append((a, b, v))
            t = b
        if t < t1:
            out.append((t, t1, None))
        return out


class Panel:
    """One time window. markers: [(time, text)] or [(time, text, "end")] to put the text left of the
    line. Axis labels count from ref (default t0)."""

    def __init__(self, title, t0, t1, rows, markers=(), ref=None):
        self.title, self.t0, self.t1, self.rows, self.markers = title, t0, t1, rows, list(markers)
        self.ref = t0 if ref is None else ref


W, LABEL, RIGHT = 960, 104, 16                                  # image width, label column, margin
ROW_H, BIT_H, GAP = 26, 14, 10
FONT = "font-family='Menlo, Consolas, monospace'"
INK, FAINT, MARK, BUS_FILL, X_FILL = "#1f2328", "#8c959f", "#cf222e", "#ddf4ff", "#ffebe9"


def _ticks(t0, t1, ref, want=8):
    """Tick times between t0 and t1 at round distances from ref, labelled relative to ref."""
    span = t1 - t0
    step = 1.0
    while span / step > want * 10:
        step *= 10
    for m in (1, 2, 5, 10):
        if span / (step * m) <= want:
            step *= m
            break
    unit, div = ("µs", 1000.0) if span >= 5000 else ("ns", 1.0)
    k = -(-(t0 - ref) // step)
    out = []
    while ref + k * step <= t1:
        out.append((ref + k * step, f"{k * step / div + 0.0:g}".replace("-0", "0") if k == 0
                    else f"{k * step / div:g}"))
        k += 1
    return out, unit


def svg(trace, panels, path):
    plot_w = W - LABEL - RIGHT
    parts, y = [], 8
    for p in panels:
        def x(t, p=p):
            return LABEL + (t - p.t0) / (p.t1 - p.t0) * plot_w

        parts.append(f"<text x='{LABEL}' y='{y + 14}' {FONT} font-size='13' font-weight='bold' "
                     f"fill='{INK}'>{escape(p.title)}</text>")
        y += 24
        top = y
        for label, t, align in [(m[1], m[0], m[2] if len(m) > 2 else "start") for m in p.markers]:
            parts.append(f"<text x='{x(t) + (3 if align == 'start' else -3):.1f}' y='{y + 10}' "
                         f"text-anchor='{align}' {FONT} font-size='10' fill='{MARK}'>{escape(label)}</text>")
        if p.markers:
            y += 16
        rows_top = y
        for r in p.rows:
            mid = y + ROW_H / 2
            parts.append(f"<text x='{LABEL - 8}' y='{mid + 4:.1f}' text-anchor='end' {FONT} "
                         f"font-size='11' fill='{INK}'>{escape(r.label)}</text>")
            segs = r.segments(trace, p.t0, p.t1)
            if r.kind == "bit":
                hi, lo = mid - BIT_H / 2, mid + BIT_H / 2
                pts, prev = [], None
                for a, b, v in segs:
                    if v is None:
                        parts.append(f"<rect x='{x(a):.1f}' y='{hi:.1f}' width='{max(x(b) - x(a), 0.5):.1f}' "
                                     f"height='{BIT_H}' fill='{X_FILL}' stroke='{MARK}' stroke-width='0.5'/>")
                        if pts:
                            parts.append(_poly(pts))
                        pts, prev = [], None
                        continue
                    yy = hi if v else lo
                    if prev is not None and prev != yy:
                        pts.append((x(a), yy))
                    elif prev is None:
                        pts.append((x(a), yy))
                    pts.append((x(b), yy))
                    prev = yy
                if pts:
                    parts.append(_poly(pts))
            else:
                hi, lo, s = mid - BIT_H / 2 - 1, mid + BIT_H / 2 + 1, 2.0
                for a, b, v in segs:
                    xa, xb = x(a), x(b)
                    if v is None:
                        parts.append(f"<line x1='{xa:.1f}' y1='{mid:.1f}' x2='{xb:.1f}' y2='{mid:.1f}' "
                                     f"stroke='{FAINT}' stroke-width='1'/>")
                        continue
                    k = min(s, (xb - xa) / 2)
                    parts.append(f"<polygon points='{xa:.1f},{mid:.1f} {xa + k:.1f},{hi:.1f} {xb - k:.1f},{hi:.1f} "
                                 f"{xb:.1f},{mid:.1f} {xb - k:.1f},{lo:.1f} {xa + k:.1f},{lo:.1f}' "
                                 f"fill='{BUS_FILL}' stroke='{INK}' stroke-width='0.8'/>")
                    text = str(v)
                    if xb - xa > 6.6 * len(text) + 4:
                        parts.append(f"<text x='{(xa + xb) / 2:.1f}' y='{mid + 4:.1f}' text-anchor='middle' "
                                     f"{FONT} font-size='10' fill='{INK}'>{escape(text)}</text>")
            y += ROW_H
        for m in p.markers:
            parts.append(f"<line x1='{x(m[0]):.1f}' y1='{top + 12}' x2='{x(m[0]):.1f}' y2='{y:.1f}' "
                         f"stroke='{MARK}' stroke-width='0.8' stroke-dasharray='3,3'/>")
        ticks, unit = _ticks(p.t0, p.t1, p.ref)
        parts.append(f"<line x1='{LABEL}' y1='{y + 2}' x2='{W - RIGHT}' y2='{y + 2}' stroke='{FAINT}'/>")
        for t, text in ticks:
            parts.append(f"<line x1='{x(t):.1f}' y1='{y + 2}' x2='{x(t):.1f}' y2='{y + 6}' stroke='{FAINT}'/>"
                         f"<text x='{x(t):.1f}' y='{y + 17}' text-anchor='middle' {FONT} font-size='10' "
                         f"fill='{FAINT}'>{text}</text>")
        parts.append(f"<text x='{LABEL - 8}' y='{y + 17}' text-anchor='end' {FONT} font-size='10' "
                     f"fill='{FAINT}'>{unit}</text>")
        parts.append(f"<line x1='{LABEL}' y1='{rows_top}' x2='{LABEL}' y2='{y + 2}' stroke='{FAINT}' "
                     f"stroke-width='0.5'/>")
        y += 24 + GAP
    h = y
    head = (f"<svg xmlns='http://www.w3.org/2000/svg' width='{W}' height='{h}' viewBox='0 0 {W} {h}'>"
            f"<rect width='{W}' height='{h}' fill='#ffffff'/>")
    with open(path, "w") as f:
        f.write(head + "".join(parts) + "</svg>\n")


def _poly(pts):
    out = [pts[0]]
    for p in pts[1:]:
        if p != out[-1]:
            out.append(p)
    return ("<polyline fill='none' stroke='#1f2328' stroke-width='1.2' points='"
            + " ".join(f"{a:.1f},{b:.1f}" for a, b in out) + "'/>")
