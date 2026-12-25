#!/usr/bin/env python3
"""The lane is the lane of v1.2-rc1, cycle by cycle, for every input sequence.

nandseq_lane.v was written anew where instructions move bits: IN and OUT share one rotator, IN and MOV one multiplexer for their source,
and OUT, MOV and SET deliver one value. That makes the lane a quarter smaller and must not change what it does.

    cd formal && ./lane_v12.py             with OSS CAD Suite in the PATH; one minute with 4 cores
    cd formal && ./lane_v12.py --bugs      does the proof notice? 18 mistakes in the lane, one at a time; two minutes with 4 cores
    JOBS=1 ./lane_v12.py                   with less than 4 GB of memory: one after the other

Both files must have the same registers: names, clock, reset and reset values. That is compared first. Then a register's value can be an
input of the logic around it, and its next value an output, and what is left has no state. ABC (`cec`) proves the two pieces of logic
equal for each output: the same outputs of the lane and the same next value of every register, from any state, for any input. So
from the same reset the two do the same for ever. Where the RTL leaves a value open (x), it is one more free input, another one for each lane:
no output may depend on it. The four lanes of the chip differ in one number, LANE_ID, and each is compared with the tag's of that number.
nandseq_fifo.v, which is inside the lane, must be the tag's file, byte for byte."""
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT, TAG = Path(__file__).resolve().parents[1], "v1.2-rc1"
JOBS = int(os.environ.get("JOBS") or os.cpu_count())      # how many proofs at a time; each needs a gigabyte


class NotProven(Exception):
    pass


def tag_file(name):
    r = subprocess.run(["git", "-C", ROOT, "show", f"{TAG}:src/{name}"], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"no tag {TAG} here: git fetch origin tag {TAG} --no-tags")
    return r.stdout


def logic(files, d, name, lane_id):
    """The lane as gates between registers: ({input: net}, {output: net}, {register bit: its flip-flop}, lines of BLIF)"""
    # these passes only clean up; opt_merge or opt_dff could join two registers or rename one
    script = (f"read_verilog -sv {' '.join(map(str, files))}; hierarchy -check -top nandseq_lane -chparam LANE_ID {lane_id}; proc; flatten -noscopeinfo; memory_map; "
              "opt_expr -keepdc; opt_clean; check -assert; techmap; opt_expr -keepdc; opt_clean; aigmap; opt_clean; "
              f"select -assert-none t:$mem* t:$*latch* t:$_DLATCH*; write_json {d}/{name}.json")
    r = subprocess.run(["yosys", "-q", "-l", f"{d}/{name}.log", "-p", script], capture_output=True, text=True)
    if r.returncode:
        raise NotProven(f"Yosys stops: {r.stderr.strip()[-300:]}")
    m = next(m for m in json.loads(Path(d, f"{name}.json").read_text())["modules"].values() if int(m["attributes"].get("top", "0"), 2))
    names = {}
    for n, w in m["netnames"].items():
        if not w.get("hide_name"):
            for i, b in enumerate(w["bits"]):
                names.setdefault(b, []).append(f"{n}[{i + w.get('offset', 0)}]")

    def net(b):
        return {"0": "zero", "1": "one"}.get(b, f"n{b}")
    inputs, outputs, regs, gates = {}, {}, {}, []
    for n, p in m["ports"].items():
        for i, b in enumerate(p["bits"]):
            (inputs if p["direction"] == "input" else outputs)[f"{n}[{i}]"] = net(b)
    for c in m["cells"].values():
        p = {}
        for k, (b,) in c["connections"].items():
            if b == "x":
                b = f"open{len(inputs)}"
                inputs[f"open.{name}.{len(inputs)}"] = net(b)
            p[k] = b
        if c["type"] == "$_AND_":
            gates.append(([net(p["A"]), net(p["B"])], net(p["Y"]), "11 1"))
        elif c["type"] == "$_NOT_":
            gates.append(([net(p["A"])], net(p["Y"]), "0 1"))
        elif re.fullmatch(r"\$_DFF_P(N[01])?_", c["type"]):
            # a register has its own name, which ends in _q, or .mem in a FIFO; other names are wires that show it
            own = sorted(n for n in names.get(p["Q"], ()) if re.search(r"_q\[\d+\]$|^[rt]xf\.mem", n))
            if not own or own[0] in regs:
                raise NotProven(f"a register with no name of its own: {names.get(p['Q'])}")
            regs[own[0]] = c["type"], names[p["C"]][0], names[p["R"]][0] if "R" in p else None
            inputs[f"{own[0]}.now"], outputs[f"{own[0]}.next"] = net(p["Q"]), net(p["D"])
        else:
            raise NotProven(f"a cell that this script does not know: {c['type']}")
    lines = [".names zero", ".names one", "1"]
    for a, y, table in gates:
        lines += [f".names {' '.join(a)} {y}", table]
    driven = {"zero", "one", *inputs.values(), *(y for _, y, _ in gates)}
    used = {x for a, _, _ in gates for x in a} | set(outputs.values())
    if used - driven:
        raise NotProven(f"{len(used - driven)} nets that nothing drives")
    return inputs, outputs, regs, lines


def compare(lane, d, lane_id):
    """Raises NotProven, or returns one line that says what is proven"""
    for f in ("nandseq_lane.v", "nandseq_fifo.v"):
        Path(d, f).write_text(tag_file(f))
    gold = logic([f"{d}/nandseq_lane.v", f"{d}/nandseq_fifo.v"], d, "gold", lane_id)
    gate = logic([lane, f"{d}/nandseq_fifo.v"], d, "gate", lane_id)
    real = [{n for n in x[0] if not n.startswith("open.")} for x in (gold, gate)]
    for what, a, b in (("registers", gold[2], gate[2]), ("inputs", *real), ("outputs", set(gold[1]), set(gate[1]))):
        if a != b:
            raise NotProven(f"not the same {what}: {sorted(set(a) ^ set(b))[:4] or 'another clock, reset or reset value'}")
    every = sorted({*gold[0], *gate[0]})                       # each lane also gets the other one's open values, and has no use for them
    for name, (inputs, outputs, _, lines) in (("gold", gold), ("gate", gate)):
        text = [".model lane", ".inputs " + " ".join(every), ".outputs " + " ".join(sorted(outputs)), *lines]
        for n, b in inputs.items():
            text += [f".names {n} {b}", "1 1"]
        for n, b in outputs.items():
            text += [f".names {b} {n}", "1 1"]
        Path(d, f"{name}.blif").write_text("\n".join([*text, ".end", ""]))
    r = subprocess.run(["yosys-abc", "-c", f"cec -T 600 {d}/gold.blif {d}/gate.blif"], capture_output=True, text=True)
    Path(d, "cec.log").write_text(r.stdout + r.stderr)
    if "Networks are equivalent" not in r.stdout or "Warning" in r.stdout:       # ABC only warns about a net that nothing drives
        where = re.search(r"at least \d+ outputs: *(\S+)", r.stdout)
        raise NotProven(f"not the same: {where[1]}" if where else f"no answer from ABC, see {d}/cec.log")
    return f"{len(gold[2])} register bits, {len(outputs)} outputs and next values, {len(real[0])} inputs and values"


BUGS = [
    ("the rotator lacks its last row", "for (k = 0; k < 5; k = k + 1)\n        if (n[k]) rotr32", "for (k = 0; k < 4; k = k + 1)\n        if (n[k]) rotr32"),
    ("the rotator to the pins lacks its first row", "for (k = 0; k < 5; k = k + 1)\n        if (n[k]) rotl32", "for (k = 1; k < 5; k = k + 1)\n        if (n[k]) rotl32"),
    ("left by n is right by 31 - n", "right ? b : 5'd0 - b)", "right ? b : 5'd31 - b)"),
    ("a mask that forgets n = 32", "low_mask[k] = count > k[5:0];", "low_mask[k] = count[4:0] > k[4:0];"),
    ("a mask with one bit too many", "low_mask[k] = count > k[5:0];", "low_mask[k] = count >= k[5:0];"),
    ("OUT to the left keeps the bits that it sent", "bitrev32(low) : low);", "bitrev32(low) : 32'd0);"),
    ("OUT clears the wrong end", "bitrev32(low) : low);", "low : bitrev32(low));"),
    ("IN to the left does not make room", "(rot & ~low) | in_data", "rot | in_data"),
    ("IN to the right does not make room", "(isr_q & ~low) | in_data", "isr_q | in_data"),
    ("IN takes MOV's source", "case (op[2] ? instr[2:0] : a)", "case (instr[2:0])"),
    ("MOV inverts when it should reverse", "instr[4] ? bitrev32(src) : instr[3] ? ~src : src", "instr[3] ? bitrev32(src) : instr[4] ? ~src : src"),
    ("SET uses OUT's base", "is_set ? set_base : out_base", "out_base"),
    ("SET uses OUT's count", "is_set ? {3'd0, set_count} : out_count", "out_count"),
    ("WAIT PIN sees past IN_COUNT", "one_pin && {1'b0, b} < in_count", "one_pin"),
    ("JMP PIN looks at WAIT's pin", "if (!op[0])                   pin_sel = jmp_pin;", "if (!op[0])                   pin_sel = b;"),
    ("the lane's number is left out", "{idx5[2], idx5[1:0] + LANE_ID}", "{idx5[2], idx5[1:0]}"),
    ("another reset value", "clkdiv_q    <= 16'd1;", "clkdiv_q    <= 16'd3;"),
    ("one more register", "  wire        exec_now    = force_valid || (tick_q &&",
     "  reg tick2_q;\n  always @(posedge clk or negedge rst_n) if (!rst_n) tick2_q <= 1'b0; else tick2_q <= tick_next;\n  wire        exec_now    = force_valid || (tick2_q &&"),
]


def bug(case):
    name, old, new = case
    text = (ROOT / "src/nandseq_lane.v").read_text()
    if text.count(old) != 1:
        return False, f"ERROR   {name}: the pattern is in nandseq_lane.v {text.count(old)} times"
    with tempfile.TemporaryDirectory() as d:
        Path(d, "wrong.v").write_text(text.replace(old, new))
        try:
            compare(f"{d}/wrong.v", d, 1)                      # not lane 0: there a forgotten number does not show
        except NotProven as e:
            return "Yosys stops" not in str(e) and "no answer" not in str(e), f"caught  {name} ({str(e)[:90]})"
    return False, f"MISSED  {name}"


def main():
    if (ROOT / "src/nandseq_fifo.v").read_text() != tag_file("nandseq_fifo.v"):
        sys.exit(f"NOT PROVEN: src/nandseq_fifo.v is not the file of {TAG}")
    if sys.argv[1:] == ["--bugs"]:
        with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
            got = list(pool.map(bug, BUGS))
        print(*(line for _, line in got), f"{sum(ok for ok, _ in got)} of {len(BUGS)} caught", sep="\n")
        return 0 if all(ok for ok, _ in got) else 1

    def lane(n):
        with tempfile.TemporaryDirectory() as d:
            try:
                return True, f"lane {n} is proven equal to {TAG}'s: {compare(ROOT / 'src/nandseq_lane.v', d, n)}"
            except NotProven as e:
                return False, f"NOT PROVEN: lane {n}: {e}"
    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        got = list(pool.map(lane, range(4)))
    print(*(line for _, line in got), sep="\n")
    return 0 if all(ok for ok, _ in got) else 1


if __name__ == "__main__":
    sys.exit(main())
