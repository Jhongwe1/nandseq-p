"""Where the area goes: synthesis estimates with Yosys and IHP's typical-corner library.

    source <oss-cad-suite>/environment
    PDK_ROOT=<IHP-Open-PDK checkout> python3 flow/area.py

Prints four tables, in µm² of standard cells:
  1. the whole chip without its data plane, with 1 to 4 lanes (LANES parameter), flattened: what one lane
     costs;
  2. one lane split into parts (its 32-bit shifters, its 16- and 32-bit multiplexers, its adders and
     comparators, its two FIFOs, the rest). The parts are synthesized separately, so their sum is
     larger than the lane synthesized whole; the shares are what matter;
  3. two parts alone: one lane's port into the instruction memory (a 32-word, 16-bit read
     multiplexer) and a 32-bit counter like TS;
  4. the units of the data plane (v2 draft, docs/isa.md 14), each alone, and all of it. The SRAM is a macro
     and not in any of these numbers.

This is Yosys's generic `synth` and `abc` mapping, not the LibreLane flow that builds the GDS: the
routed design has more cells (buffers for timing and the clock tree). Use it to compare parts.
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNITS = {"SCRIPT": "nandseq_script", "FEED, with its generator": "nandseq_feed", "DRAIN and CHECK": "nandseq_drain",
         "SNIFF": "nandseq_sniff", "all of the data plane, with TRACE and the way to BUF": "nandseq_dp"}
SRC = ["project.v", "nandseq_core.v", "nandseq_lane.v", "nandseq_host_spi.v", "nandseq_fifo.v", "sram_bb.v",
       *(f"{m}.v" for m in UNITS.values())]
PARTS = """
module imem_port(input [511:0] d, input [4:0] a, output [15:0] y);  // nandseq_core.v: fetch_data
  assign y = d[{a, 4'd0} +: 16];
endmodule
module counter32(input clk, input rst_n, input en, output reg [31:0] q);
  always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (en) q <= q + 1;
endmodule
"""


def lib():
    root = os.environ.get("PDK_ROOT") or sys.exit("set PDK_ROOT to the IHP-Open-PDK checkout")
    return (Path(root) / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/"
            "sg13cmos5l_stdcell_typ_1p20V_25C.lib")


def yosys(script, d):
    ys = Path(d) / "run.ys"
    ys.write_text(script)
    r = subprocess.run(["yosys", "-q", "-l", str(Path(d) / "run.log"), str(ys)], capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr or r.stdout)
    return (Path(d) / "run.log").read_text()


def areas(log):
    """{module: area of its own cells} from `stat -liberty` (the "top module" line adds submodules)."""
    return {m: float(a) for m, a in re.findall(r"Chip area for module '\\?(.*?)': ([0-9.]+)", log)}


def mapped(top, lib_path, flatten=True):
    f = " -flatten" if flatten else ""
    return (f"synth{f} -top {top}\ndfflibmap -liberty {lib_path}\nabc -liberty {lib_path}\nopt_clean\n"
            f"stat -liberty {lib_path}\n")


def main():
    lp = lib()
    read = "read_verilog -sv " + " ".join(str(ROOT / "src" / f) for f in SRC) + "\n"
    with tempfile.TemporaryDirectory() as d:
        print("1. Whole chip by number of lanes (flattened)")
        print("   lanes  area µm²   flip-flops")
        prev = None
        for n in (1, 2, 3, 4):
            log = yosys(read + f"chparam -set LANES {n} -set BUF_AW 0 tt_um_jhongwe1_nandseq\n"
                        + mapped("tt_um_jhongwe1_nandseq", lp), d)
            a = areas(log)["tt_um_jhongwe1_nandseq"]
            ff = int(re.findall(r"(\d+)\s+[0-9.E+]+\s+sg13cmos5l_dfrbpq_1", log)[-1])
            more = f"   +{a - prev:,.0f} for this lane" if prev else ""
            print(f"   {n}      {a:9,.0f}  {ff:5}{more}")
            prev = a

        print("\n2. One lane, split into parts (each part synthesized alone)")
        log = yosys("read_verilog -sv " + str(ROOT / "src/nandseq_lane.v") + " " + str(ROOT / "src/nandseq_fifo.v")
                    + "\nhierarchy -top nandseq_lane\nproc; opt; wreduce; alumacc; share; opt; memory; opt_clean\n"
                    "cd nandseq_lane\n"
                    "submod -name shifters t:$shl t:$shr t:$shiftx t:$shift\n"
                    "submod -name muxes t:$mux r:WIDTH>=16 %i t:$pmux r:WIDTH>=16 %i %u\n"
                    "submod -name arithmetic t:$alu t:$eq t:$ne t:$lt t:$le t:$gt t:$ge\n"
                    "cd ..\n" + mapped("nandseq_lane", lp, flatten=False), d)
        a = areas(log)
        fifo = 2 * next(v for k, v in a.items() if "nandseq_fifo" in k)
        parts = {"shifters (IN, OUT, the pin mapping)": a["shifters"],
                 "16- and 32-bit multiplexers": a["muxes"], "two 4x32-bit FIFOs": fifo,
                 "adders and comparators": a["arithmetic"], "flip-flops and the rest": a["nandseq_lane"]}
        total = sum(parts.values())
        for k, v in parts.items():
            print(f"   {k:40s} {v:9,.0f}  {100 * v / total:4.1f} %")

        print("\n3. Parts alone")
        for top, what in (("imem_port", "one lane's instruction-memory read port"), ("counter32", "a 32-bit counter")):
            (Path(d) / "parts.v").write_text(PARTS)
            log = yosys(f"read_verilog {Path(d) / 'parts.v'}\n" + mapped(top, lp), d)
            print(f"   {what:40s} {areas(log)[top]:9,.0f}")

        print("\n4. The data plane, each unit synthesized alone")
        for what, top in UNITS.items():
            print(f"   {what:60s} {areas(yosys(read + mapped(top, lp), d))[top]:9,.0f}")


if __name__ == "__main__":
    main()
