# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Check the checks of the data plane (docs/isa.md 14.5): put one bug at a time into a copy of the RTL and
run the tests of its rule on it. Every bug must be caught, and every test must catch at least one of them.
run_mutants.py does the same for the lanes, with bugs in the model.

Each bug names the rule it breaks and the build that shows it: "chip" is test_buf.py on the whole chip,
"nobuf" is test_nobuf.py on a chip without BUF, "port" is the random frames of test/port, and "chip3" is the
test of the missing lanes on a chip with three. A build that does not compile, or a test run without a
verdict, is an ERROR and not a catch.

Usage: python run_rtl_mutants.py [jobs] [name filter]          two and a half minutes with 8 jobs
"""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPI, DP, TOP, CORE = "nandseq_host_spi.v", "nandseq_dp.v", "project.v", "nandseq_core.v"
BUILDS = {
    "chip": ("test", ["COCOTB_TEST_MODULES=test_buf"]),
    "chip512": ("test", ["COCOTB_TEST_MODULES=test_buf", "BUF_AW=9"]),
    "nobuf": ("test", ["COCOTB_TEST_MODULES=test_nobuf", "BUF_AW=0"]),
    "port": ("test/port", ["SEEDS=6", "BUF_AW=10"]),
    "chip3": ("test", ["COCOTB_TEST_MODULES=test", "COCOTB_TEST_FILTER=lanes_that_are", "LANES=3"]),
}
WRITE_WORD = "              hb_addr  <= baddr_q;\n              hb_wdata <= {acc_q, rx_byte};\n"
READ_NEXT = "            hb_addr  <= baddr_q + 10'd1;\n            baddr_q  <= baddr_q + 10'd1;\n"
MUTANTS = [
    # (rule, name, file, old, new, builds)
    ("B1", "DP_INFO one bit off", DP, "(32'd1 << BUF_AW)", "(32'd1 << (BUF_AW - 1))", ["chip", "port"]),
    ("B1", "DP_INFO always says 1024", DP, "(32'd1 << BUF_AW)", "32'd1024", ["chip512"]),
    ("B1", "DP_INFO also at the next index", DP, "(bus_raddr == REG_DP_INFO)", "(bus_raddr[7:1] == REG_DP_INFO[7:1])",
     ["chip", "port"]),
    ("B2", "bytes of a word least significant first", SPI, "              hb_wdata <= {acc_q, rx_byte};\n",
     "              hb_wdata <= {rx_byte, acc_q[7:0], acc_q[15:8], acc_q[23:16]};\n", ["chip"]),
    ("B2", "the address loses its two high bits", SPI, "              baddr_q <= {hi_q[1:0], rx_byte};\n",
     "              baddr_q <= {2'b00, rx_byte};\n", ["chip", "port"]),
    ("B2", "a write past the end stays at the last word", SPI,
     "              baddr_q  <= baddr_q + 10'd1;\n            end else begin\n",
     "              baddr_q  <= (baddr_q == 10'd1023) ? baddr_q : baddr_q + 10'd1;\n            end else begin\n",
     ["chip", "port"]),
    ("B2", "a read repeats its first word", SPI, READ_NEXT, READ_NEXT.replace("baddr_q + 10'd1;\n            b", "baddr_q;\n            b", 1),
     ["chip"]),
    ("B2", "an address beyond BUF is refused", SPI, "                state_q <= S_BUF_WR;\n",
     "                state_q <= (hi_q[7:2] != 6'd0) ? S_IGNORE : S_BUF_WR;\n", ["chip", "port"]),
    ("B3", "a word is written after its third byte", SPI,
     "            if (nbyte_q == 2'd3) begin\n              hb_req   <= 1'b1;\n",
     "            if (nbyte_q == 2'd2) begin\n              hb_req   <= 1'b1;\n", ["chip"]),
    ("B3", "a word cut off by CS_N is written", SPI, "      if (!cs_active) begin\n        bit_q   <= 3'd0;\n",
     "      if (!cs_active) begin\n        if (state_q == S_BUF_WR && nbyte_q != 2'd0) begin\n          hb_req <= 1'b1; hb_we <= 1'b1;"
     " hb_addr <= baddr_q; hb_wdata <= {acc_q, 8'd0};\n        end\n        bit_q   <= 3'd0;\n", ["chip", "port"]),
    ("B3", "the bits of a cut byte count for the next frame", SPI,
     "      if (!cs_active) begin\n        bit_q   <= 3'd0;\n", "      if (!cs_active) begin\n", ["chip", "port"]),
    ("B4", "a read frame that ends early clears the next word", SPI, "      if (!cs_active) begin\n        bit_q   <= 3'd0;\n",
     "      if (!cs_active) begin\n        if (state_q == S_BUF_RD) begin hb_req <= 1'b1; hb_we <= 1'b1; hb_wdata <= 32'd0; end\n"
     "        bit_q   <= 3'd0;\n", ["chip", "port"]),
    ("B5", "a write waits for the next one", DP, "            din_q  <= hb_wdata;\n",
     "            din_q  <= late_q; if (hb_we) late_q <= hb_wdata;\n", ["chip"]),
    ("B6", "no status while BUF is written", SPI, "        end else begin\n          tx_q <= status;\n        end\n      end else if",
     "        end else begin\n          tx_q <= (state_q == S_BUF_WR) ? 8'd0 : status;\n        end\n      end else if", ["chip", "port"]),
    ("B6", "the dummy byte carries data", SPI, "        end else if (HAS_BUF != 0 && state_q == S_BUF_RD) begin\n",
     "        end else if (HAS_BUF != 0 && (state_q == S_BUF_RD || state_q == S_BUF_DUMMY)) begin\n", ["chip"]),
    ("B7", "MISO one clock cycle later", SPI, "  assign miso = tx_q[7];\n",
     "  reg late_q; always @(posedge clk or negedge rst_n) if (!rst_n) late_q <= 1'b0; else late_q <= tx_q[7];\n  assign miso = late_q;\n",
     ["chip", "port"]),
    ("B7", "SCK sampled every other cycle", SPI, "      sck_s  <= {sck_s[1:0], sck_in};\n",
     "      phase_q <= !phase_q; if (phase_q) sck_s <= {sck_s[1:0], sck_in}; else sck_s[2] <= sck_s[1];\n", ["chip", "port"]),
    ("B8", "after a reset the port ignores the first BUF write", SPI, "              CMD_BUF_WRITE,\n              CMD_BUF_READ:    state_q <= (HAS_BUF != 0) ? S_BUF_ADDR : S_IGNORE;\n",
     "              CMD_BUF_WRITE:   begin state_q <= seen_q ? S_BUF_ADDR : S_IGNORE; seen_q <= 1'b1; end\n"
     "              CMD_BUF_READ:    state_q <= S_BUF_ADDR;\n", ["chip"]),
    ("B9", "a BUF write also writes a register", SPI, WRITE_WORD, WRITE_WORD + "              bus_we <= 1'b1;\n", ["chip"]),
    ("B9", "a BUF read pops an RX FIFO", SPI, "          S_BUF_RD: if (HAS_BUF != 0) nbyte_q <= nbyte_q + 2'd1;\n",
     "          S_BUF_RD: begin nbyte_q <= nbyte_q + 2'd1; rx_under <= 1'b1; end\n", ["chip"]),
    ("B10", "a chip without BUF still knows its commands", TOP, "#(.HAS_BUF(BUF_AW != 0 ? 1 : 0))", "#(.HAS_BUF(1))", ["nobuf"]),
    ("B10", "a chip without BUF says it has one word", DP, ": 32'd0;     // 15:0", ": 32'd1;     // 15:0", ["nobuf"]),
    ("L1", "DBG_CFGINFO always says four lanes", CORE, "4'd0, NLANES, 2'd0, 6'd4}", "4'd0, 4'd4, 2'd0, 6'd4}", ["chip3"]),
    ("L2", "a lane that is not there has room", CORE, "        assign txfull_v[g] = 1'b1;\n", "        assign txfull_v[g] = 1'b0;\n", ["chip3"]),
    ("L2", "a lane that is not there has data to read", CORE, "        assign rxempty_v[g] = 1'b1;\n", "        assign rxempty_v[g] = 1'b0;\n", ["chip3"]),
    ("L2", "a lane that is not there runs", CORE, "        assign en_v[g] = 1'b0;\n", "        assign en_v[g] = 1'b1;\n", ["chip3"]),
    ("L3", "a push to a lane that is not there lands in the last one", CORE, ".txf_push(bus_we && bus_addr == REG_TXF0 + g)",
     ".txf_push(bus_we && (bus_addr == REG_TXF0 + g || (g == LANES - 1 && bus_addr == REG_TXF0 + 8'd3)))", ["chip3"]),
    ("L3", "an instruction for a lane that is not there runs on lane 0", CORE, ".force_we(bus_we && bus_addr == SM + 8'd4)",
     ".force_we(bus_we && (bus_addr == SM + 8'd4 || (g == 0 && bus_addr == REG_SM0 + 8'd22)))", ["chip3"]),
    ("L4", "NSCTRL drops the bit of a lane that is not there", CORE, "nsctrl_q     <= bus_wdata[3:0];",
     "nsctrl_q     <= bus_wdata[3:0] & 4'b0111;", ["chip3"]),
]
EXTRA = {   # registers that some bugs need
    "a write waits for the next one": (DP, "      reg              rd_q;", "      reg [31:0] late_q = 32'd0;\n      reg              rd_q;"),
    "SCK sampled every other cycle": (SPI, "  reg [2:0] sck_s, cs_s;", "  reg phase_q = 1'b0;\n  reg [2:0] sck_s, cs_s;"),
    "after a reset the port ignores the first BUF write": (
        SPI, "  reg [2:0] sck_s, cs_s;", "  reg seen_q = 1'b0;\n  always @(negedge rst_n) seen_q <= 1'b0;\n  reg [2:0] sck_s, cs_s;"),
}


def run_one(mutant, build):
    """(verdict, the tests that failed)"""
    rule, name, file, old, new, _ = mutant
    where, args = BUILDS[build]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for d in ("src", "sw", "programs", "test"):
            shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("sim_build", "results.xml", "*.fst", "__pycache__", "lane", "mutation"))
        edits = [(file, old, new)] + ([EXTRA[name]] if name in EXTRA else [])
        for f, a, b in edits:
            p = tmp / "src" / f
            text = p.read_text()
            if text.count(a) != 1:
                return "ERROR", [f"the pattern is in {f} {text.count(a)} times, not once"]
            p.write_text(text.replace(a, b))
        cwd = tmp / where
        r = subprocess.run(["make", *args, "FST="], cwd=cwd, env=dict(os.environ, PWD=str(cwd)), capture_output=True, text=True)
        try:
            cases = list(ET.parse(cwd / "results.xml").getroot().iter("testcase"))
        except (OSError, ET.ParseError):
            return "ERROR", (r.stdout + r.stderr).splitlines()[-12:]
        failed = [c.get("name") for c in cases if c.find("failure") is not None or c.find("error") is not None]
        return ("CAUGHT" if failed else "MISSED"), failed


def main():
    jobs = int(sys.argv[1]) if len(sys.argv) > 1 else os.cpu_count() or 4
    only = sys.argv[2] if len(sys.argv) > 2 else ""
    work = [(m, b) for m in MUTANTS if only in m[1] for b in m[5]]
    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(lambda w: run_one(*w), work))
    bad, catches = 0, {}
    for (m, build), (verdict, tests) in zip(work, results):
        bad += verdict != "CAUGHT"
        if verdict == "CAUGHT":
            for t in tests:
                catches.setdefault(t, set()).add(m[1])
        print(f"{verdict:<7} {m[0]:<4} {m[1]}  [{build}: {', '.join(t.removeprefix('test_') for t in tests) if verdict != 'ERROR' else ''}]")
        if verdict == "ERROR":
            print("        " + "\n        ".join(tests))
    print(f"\n{len(work) - bad} of {len(work)} runs caught their bug ({len({m[1] for m, _ in work})} bugs)")
    if not only:
        import re
        names = [n for f in ("test/test_buf.py", "test/test_nobuf.py", "test/port/test_port.py")
                 for n in re.findall(r"@cocotb\.test\(\)\nasync def (\w+)", (ROOT / f).read_text())]
        names.append("test_lanes_that_are_there_and_not")
        for n in names:
            print(f"{len(catches.get(n, ())):>3} bugs caught by {n}")
            bad += n not in catches
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
