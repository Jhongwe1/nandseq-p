"""Gate-level checks for a Tiny Tapeout netlist on IHP sg13cmos5l: resets, output pins, X.

  python3 flow/gl_xcheck.py resets NETLIST
      What drives each flop's RESET_B. A flop whose RESET_B is tied off takes its reset value
      through its D logic, where synthesis may shape the logic so that a simulator keeps an X
      that the silicon would clear (docs/isa.md D10).

  python3 flow/gl_xcheck.py pins NETLIST
      What drives each output pin. It has to be a flop, with nothing but buffers and inverters in
      between. Behind logic a pin can glitch when two flops change on one clock edge. The RTL, a
      proof and a test look at whole cycles and do not see that; a gate-level simulation without
      delays shows it in one layout and not in the next (docs/isa.md 4, D13).

  python3 flow/gl_xcheck.py xs WAVEFORM TIME_NS [--netlist NETLIST] [--depth N]
      The nets that hold X at TIME_NS in a gate-level waveform, leaving out the cell models'
      internal nets. With --netlist, each X flop's D input is traced back through the X nets,
      cell by cell, with the inputs that are known shown as well.

WAVEFORM is a .vcd file, or a .fst file read through fst2vcd (OSS CAD Suite). test/tb.v dumps every
net (`$dumpvars(0, tb)`), so the gate-level test's tb.fst is enough. Pure Python, no packages.
"""
import argparse
import re
import subprocess
import sys

OUT_PINS = {"X", "Y", "Q", "Q_N", "L_HI", "L_LO"}
INSTANCE = re.compile(r"^\s*(sg13cmos5l_\w+)\s+(\\\S+|\S+)\s*\((.*?)\);", re.S | re.M)
PIN = re.compile(r"\.(\w+)\(\s*(\\\S+\s|[^()\s]+)\s*\)")


def read_netlist(path):
    """Return {net: (instance, cell, {pin: net})} for every cell output, and the list of flops."""
    driver, flops = {}, []
    for cell, inst, body in INSTANCE.findall(open(path).read()):
        pins = {p: n.strip() for p, n in PIN.findall(body)}
        for p, n in pins.items():
            if p in OUT_PINS:
                driver[n] = (inst, cell, pins)
        if "CLK" in pins:
            flops.append((inst, cell, pins))
    return driver, flops


def cmd_resets(args):
    driver, flops = read_netlist(args.netlist)
    kinds, tied = {}, []
    for inst, cell, pins in flops:
        rb = pins.get("RESET_B")
        if rb is None:
            kind = "no RESET_B pin"
        elif rb in driver:
            kind = "RESET_B from " + driver[rb][1]
        else:
            kind = "RESET_B from a port or constant: " + rb
        if "tie" in kind:
            tied.append(inst)
        kinds[kind] = kinds.get(kind, 0) + 1
    print(f"{len(flops)} flops")
    for kind, n in sorted(kinds.items(), key=lambda kv: -kv[1]):
        print(f"  {n:6d}  {kind}")
    if tied:
        print(f"{len(tied)} flops reset only through their D logic, e.g. {', '.join(tied[:5])}")
    return 1 if tied else 0


def cmd_pins(args):
    text = open(args.netlist).read()
    driver, _ = read_netlist(args.netlist)
    same = {a.strip(): b.strip() for a, b in re.findall(r"^\s*assign\s+(\\\S+\s|\S+)\s*=\s*([^;]+);", text, re.M)}
    pins = []
    for hi, lo, names in re.findall(r"^\s*output\s+(?:wire\s+)?(?:\[(\d+):(\d+)\]\s*)?([\w\s,]+);", text, re.M):
        for n in names.replace(",", " ").split():
            pins += [f"{n}[{i}]" for i in range(int(lo), int(hi) + 1)] if hi else [n]

    def back(net):
        """What drives a net, through the cells that have one input: (instance, cell, pins) or None."""
        while True:
            net = same.get(net, net)
            d = driver.get(net)
            ins = [p for p in d[2] if p not in OUT_PINS] if d else []
            if d is None or "CLK" in d[2] or len(ins) != 1:
                return d
            net = d[2][ins[0]]

    def flops(d, seen):
        """The flops that the logic in front of a pin looks at."""
        if d is None or d[0] in seen:
            return set()
        seen.add(d[0])
        if "CLK" in d[2]:
            return {d[2]["Q"]}
        return set().union(*(flops(back(n), seen) for p, n in d[2].items() if p not in OUT_PINS))

    bad = 0
    for pin in pins:
        d = back(pin)
        if d is None:
            bad += 1
            print(f"{pin}: no cell drives it")
        elif "CLK" not in d[2] and any(p not in OUT_PINS for p in d[2]):    # a tie cell is fine too
            bad += 1
            on = sorted(flops(d, set()))
            print(f"{pin}: {d[1]} {d[0]}, logic on {len(on)} flops: {' '.join(on[:6])}{' ...' if len(on) > 6 else ''}")
    print(f"{len(pins)} output pins, {len(pins) - bad} of them straight from a flop")
    return 1 if bad or not pins else 0


def vcd_lines(path):
    if not path.endswith(".fst"):
        with open(path) as f:
            yield from f
        return
    p = subprocess.Popen(["fst2vcd", "-f", path], stdout=subprocess.PIPE, text=True,
                         stderr=subprocess.DEVNULL)
    try:
        yield from p.stdout
    finally:
        p.kill()
        p.wait()


UNIT_NS = {"s": 1e9, "ms": 1e6, "us": 1e3, "ns": 1.0, "ps": 1e-3, "fs": 1e-6}


def x_nets_at(path, time_ns, scope_prefix):
    """Nets (names below scope_prefix) whose value holds an x or z at time_ns."""
    lines = vcd_lines(path)
    names, scope, timescale = {}, [], []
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
            names.setdefault(f[3], ".".join(scope + [f[4]]))
        elif s.startswith("$enddefinitions"):
            break
    m = re.fullmatch(r"(\d+)\s*([a-z]+)", "".join(timescale))
    t_end = time_ns / (int(m.group(1)) * UNIT_NS[m.group(2)])        # in the file's time units
    cur = {}
    for line in lines:
        c = line[0]
        if c == "#":
            if int(line[1:]) > t_end:
                break
        elif c in "01xzXZ":
            cur[line[1:].strip()] = c
        elif c in "bB":
            v, ident = line[1:].split()
            cur[ident] = v
    lines.close()
    xs = set()
    for ident, v in cur.items():
        n = names.get(ident, "")
        if not n.startswith(scope_prefix) or any(k in n for k in ("notifier", "fwire")):
            continue
        if any(ch in v for ch in "xzXZ"):
            n = n[len(scope_prefix):]
            xs.add(n.split(".raw_")[0] if ".raw_" in n else n)   # a cell's raw output is its net
    return xs


def cmd_xs(args):
    xs = x_nets_at(args.waveform, args.time_ns, args.scope + ".")
    print(f"{len(xs)} nets hold X at {args.time_ns} ns (cell-model internals left out)")
    if not args.netlist:
        for n in sorted(xs)[:200]:
            print("  " + n)
        return 1 if xs else 0
    driver, _ = read_netlist(args.netlist)
    by_inst = {d[0]: net for net, d in driver.items()}

    def isx(net):
        return net in xs or (net in driver and driver[net][0] in xs)

    def walk(net, level, seen):
        d = driver.get(net)
        mark = "X" if isx(net) else "."
        if d is None:
            print(f"{'  ' * level}{mark} {net}  (port or constant)")
            return
        inst, cell, pins = d
        ins = ", ".join(f"{p}={n}{'(X)' if isx(n) else ''}" for p, n in pins.items() if p not in OUT_PINS)
        print(f"{'  ' * level}{mark} {net}  <- {cell} {inst} ({ins})")
        if not isx(net) or net in seen or level >= args.depth or ("CLK" in pins and level > 0):
            return
        seen.add(net)
        for p, n in pins.items():
            if p not in OUT_PINS and p != "CLK":
                walk(n, level + 1, seen)

    x_flops = sorted({inst for net, (inst, cell, pins) in driver.items()
                      if "CLK" in pins and isx(net)})
    print(f"{len(x_flops)} of them are flop outputs")
    for inst in x_flops:
        print()
        walk(by_inst[inst], 0, set())
    return 1 if xs else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resets", help="what drives each flop's RESET_B")
    r.add_argument("netlist")
    o = sub.add_parser("pins", help="what drives each output pin")
    o.add_argument("netlist")
    x = sub.add_parser("xs", help="nets that hold X at a time in a gate-level waveform")
    x.add_argument("waveform")
    x.add_argument("time_ns", type=float)
    x.add_argument("--netlist")
    x.add_argument("--depth", type=int, default=8)
    x.add_argument("--scope", default="tb.user_project")
    args = ap.parse_args()
    sys.exit({"resets": cmd_resets, "pins": cmd_pins, "xs": cmd_xs}[args.cmd](args))


if __name__ == "__main__":
    main()
