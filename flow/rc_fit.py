# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Fit the wire capacitance and resistance per metal layer that LibreLane's estimates should use.

LibreLane estimates wire parasitics during placement and routing from LAYERS_RC, or from the tech LEF
when LAYERS_RC is empty, as it is in IHP's sg13cmos5l PDK (IHP-Open-PDK issue 1282). Signoff timing
uses OpenRCX's extraction instead. If the two disagree, the repair steps fix the wrong problems.

This script reads a routed DEF and the SPEF that OpenRCX extracted from it. For every signal net it
sums the routed length on each layer and counts the vias, then fits, by least squares over all nets,
the capacitance and resistance per micron of each layer that explain the SPEF. It prints:
  - extracted / estimated capacitance, overall and by net length, when given the flow's values;
  - the fit with a separate via term, to judge the result;
  - the capacitance fit with layers only, which is what LAYERS_RC can hold (it has no via term).
Units are the liberty's: kohm/um and pF/um. Pure Python, no packages.

usage: python3 rc_fit.py <routed.def> <extracted.spef> [Layer=res,cap ...]
  Layer=res,cap: the values the flow used, to compare against (OpenROAD's report in the run's
  *-openroad-dumprcvalues step lists them).
"""
import sys

LAYERS = ["Metal1", "Metal2", "Metal3", "Metal4", "Metal5", "TopMetal1", "TopMetal2"]


def parse_def(path):
    dbu = 1000
    nets = {}
    in_nets = False
    stmt = []
    with open(path) as f:
        for line in f:
            if line.startswith("UNITS DISTANCE MICRONS"):
                dbu = int(line.split()[3])
            if not in_nets:
                if line.startswith("NETS "):
                    in_nets = True
                continue
            if line.startswith("END NETS"):
                break
            stmt.extend(line.split())
            if stmt and stmt[-1] == ";":
                name, rec = route_lengths(stmt, dbu)
                if name is not None:
                    nets[name.replace("\\", "")] = rec
                stmt = []
    return nets


def route_lengths(tok, dbu):
    if len(tok) < 2 or tok[0] != "-":
        return None, None
    name = tok[1]
    length = dict.fromkeys(LAYERS, 0.0)
    vias = 0
    i = 2
    routing = False
    layer = None
    prev = None
    special = False
    while i < len(tok):
        t = tok[i]
        if t == "+":
            routing = False
            if tok[i + 1:i + 2] == ["USE"] and tok[i + 2:i + 3] in (["POWER"], ["GROUND"]):
                special = True
            i += 1
            continue
        if t in ("ROUTED", "FIXED", "COVER", "NEW"):
            routing = True
            layer = tok[i + 1]
            prev = None
            i += 2
            continue
        if not routing:
            i += 1
            continue
        if t == "(":
            j = tok.index(")", i)
            vals = tok[i + 1:j]
            x = prev[0] if vals[0] == "*" else int(vals[0])
            y = prev[1] if vals[1] == "*" else int(vals[1])
            if prev is not None and layer in length:
                length[layer] += (abs(x - prev[0]) + abs(y - prev[1])) / dbu
            prev = (x, y)
            i = j + 1
            continue
        if t == "RECT":
            j = tok.index(")", i)
            i = j + 1
            continue
        if t in ("MASK", "SHAPE", "STYLE", "TAPERRULE"):
            i += 2
            continue
        if t in ("VIRTUAL", "TAPER", ";"):
            prev = None if t == "VIRTUAL" else prev
            i += 1
            continue
        # anything else here is a via name
        vias += 1
        i += 1
    if special:
        return None, None
    return name, (length, vias)


def parse_spef(path):
    names = {}
    nets = {}
    cunit = 1.0
    runit = 1.0
    cur = None
    in_map = False
    in_res = False
    with open(path) as f:
        for line in f:
            if line.startswith("*C_UNIT"):
                v, u = line.split()[1:3]
                cunit = float(v) * {"PF": 1.0, "FF": 1e-3}[u.upper()]
            elif line.startswith("*R_UNIT"):
                v, u = line.split()[1:3]
                runit = float(v) * {"OHM": 1.0, "KOHM": 1e3}[u.upper()]
            elif line.startswith("*NAME_MAP"):
                in_map = True
            elif in_map:
                if line.startswith("*D_NET") or line.startswith("*PORTS"):
                    in_map = False
                elif line.startswith("*") and len(line.split()) == 2:
                    k, v = line.split()
                    names[k] = v.replace("\\", "")
                    continue
            if line.startswith("*D_NET"):
                _, ref, cap = line.split()[:3]
                cur = [names.get(ref, ref), float(cap) * cunit, 0.0]
                in_res = False
            elif line.startswith("*RES"):
                in_res = True
            elif line.startswith("*END"):
                if cur is not None:
                    nets[cur[0]] = (cur[1], cur[2])
                cur = None
                in_res = False
            elif in_res and cur is not None:
                p = line.split()
                if len(p) >= 4:
                    cur[2] += float(p[3]) * runit
    return nets


def solve(ata, atb):
    """Gaussian elimination on a small dense system."""
    n = len(atb)
    m = [row[:] + [atb[k]] for k, row in enumerate(ata)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-30:
            return None
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[k][n] / m[k][k] for k in range(n)]


def fit(rows, cols):
    """Least squares b ~ sum(coef[c] * x[c]); drops columns that come out negative."""
    active = list(cols)
    while True:
        n = len(active)
        ata = [[0.0] * n for _ in range(n)]
        atb = [0.0] * n
        for x, b in rows:
            v = [x[c] for c in active]
            for a in range(n):
                atb[a] += v[a] * b
                for d in range(n):
                    ata[a][d] += v[a] * v[d]
        sol = solve(ata, atb)
        if sol is None:
            return {}
        neg = [c for c, s in zip(active, sol) if s < 0]
        if not neg:
            return dict(zip(active, sol))
        active = [c for c in active if c not in neg]


def main():
    def_nets = parse_def(sys.argv[1])
    spef = parse_spef(sys.argv[2])
    lef = {}
    for arg in sys.argv[3:]:
        layer, vals = arg.split("=")
        r, c = vals.split(",")
        lef[layer] = (float(r), float(c))

    rows_c, rows_r = [], []
    used = [l for l in LAYERS if any(def_nets[n][0][l] > 0 for n in def_nets)]
    tot_len = dict.fromkeys(used, 0.0)
    pairs = []
    for name, (length, vias) in def_nets.items():
        if name not in spef:
            continue
        cap, res = spef[name]
        wl = sum(length[l] for l in used)
        if wl <= 0:
            continue
        for l in used:
            tot_len[l] += length[l]
        x = {l: length[l] for l in used}
        x["via"] = float(vias)
        rows_c.append((x, cap))
        rows_r.append((x, res / 1000.0))  # kohm, the liberty unit
        pairs.append((wl, cap, sum(length[l] * lef[l][1] for l in used if l in lef)))

    print(f"nets matched: {len(pairs)} of {len(def_nets)} DEF nets, {len(spef)} SPEF nets")
    print("routed length by layer (um): " + ", ".join(f"{l} {tot_len[l]:.0f}" for l in used))
    tc = sum(p[1] for p in pairs)
    tw = sum(p[0] for p in pairs)
    print(f"total wire: {tw:.0f} um, extracted cap {tc * 1000:.1f} fF -> {tc / tw * 1000:.4f} fF/um on average")
    if lef:
        te = sum(p[2] for p in pairs)
        print(f"same wires with the flow's per-layer cap: {te * 1000:.1f} fF -> extracted / model = {tc / te:.2f}")
        bins = [(0, 10), (10, 50), (50, 200), (200, 1e9)]
        for lo, hi in bins:
            sel = [p for p in pairs if lo <= p[0] < hi]
            if sel:
                r = sum(p[1] for p in sel) / max(sum(p[2] for p in sel), 1e-30)
                print(f"   nets {lo:>4}-{hi if hi < 1e9 else 'inf':>4} um: {len(sel):6d} nets, extracted / model = {r:.2f}")

    cfit = fit(rows_c, used + ["via"])
    rfit = fit(rows_r, used + ["via"])
    print("\nfitted per-layer values (liberty units: kohm/um, pF/um; via: pF and kohm per via)")
    print(f"{'layer':10s} {'res fit':>12s} {'res model':>12s} {'cap fit':>12s} {'cap model':>12s} {'cap ratio':>9s}")
    for l in used + ["via"]:
        rm, cm = lef.get(l, (float('nan'), float('nan')))
        rf = rfit.get(l, 0.0)
        cf = cfit.get(l, 0.0)
        ratio = cf / cm if cm == cm and cm else float('nan')
        print(f"{l:10s} {rf:12.4e} {rm:12.4e} {cf:12.4e} {cm:12.4e} {ratio:9.2f}")

    # LAYERS_RC has no per-via capacitance: fit the layers alone so they absorb it
    cl = fit(rows_c, used)
    print("\ncap fit with layers only (what LAYERS_RC can hold), pF/um:")
    for l in used:
        cm = lef.get(l, (0.0, 0.0))[1]
        print(f"   {l:10s} {cl.get(l, 0.0):12.4e}   x{cl.get(l, 0.0) / cm if cm else float('nan'):.2f} of the model")
    tl = sum(sum(cl.get(k, 0.0) * v for k, v in x.items() if k != "via") for x, b in rows_c)
    print(f"   total predicted / extracted = {tl / sum(b for x, b in rows_c):.3f}")

    # how well does the fitted model explain each net?
    def pred(x, coef):
        return sum(coef.get(k, 0.0) * v for k, v in x.items())
    errs = sorted(abs(pred(x, cfit) - b) / b for x, b in rows_c if b > 0)
    if errs:
        print(f"\ncap fit, relative error per net: median {errs[len(errs) // 2]:.1%}, 90th percentile {errs[int(len(errs) * 0.9)]:.1%}")
    big = [(x, b) for x, b in rows_c if sum(x[l] for l in used) >= 200]
    if big:
        e2 = sorted(abs(pred(x, cfit) - b) / b for x, b in big)
        print(f"   nets of 200 um or more: median {e2[len(e2) // 2]:.1%}")


if __name__ == "__main__":
    main()
