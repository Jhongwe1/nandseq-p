# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Check the checks of the data plane (docs/isa.md 14.11): put one bug at a time into a copy of the RTL and
run the tests of its rule on it. Every bug must be caught, and every test must catch at least one of them.
run_mutants.py does the same for the lanes, with bugs in the model.

Each bug names the rule it breaks and the build that shows it: "chip" is test_buf.py on the whole chip,
"nobuf" is test_nobuf.py on a chip without BUF, "port" is the random frames of test/port, "chip3" is the
test of the missing lanes on a chip with three, "lock" is the lockstep test of test/dp, "dp" is
test_dp.py, and "match" is the test of the match unit in test_onfi.py. A build that does not compile, or
a test run without a verdict, is an ERROR and not a catch.

Usage: python run_rtl_mutants.py [jobs] [name filter]          about ten minutes with 8 jobs
       python run_rtl_mutants.py --compile [jobs] [filter]     only: does the simulator take every bug? A minute.
                                                               CI has Ubuntu's Icarus 12, which takes less than newer ones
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
SCRIPT, FEED, DRAIN, SNIFF = (f"nandseq_{unit}.v" for unit in ("script", "feed", "drain", "sniff"))
BUILDS = {
    "chip": ("test", ["COCOTB_TEST_MODULES=test_buf"]),
    "chip512": ("test", ["COCOTB_TEST_MODULES=test_buf", "BUF_AW=9"]),
    "nobuf": ("test", ["COCOTB_TEST_MODULES=test_nobuf", "BUF_AW=0"]),
    "port": ("test/port", ["SEEDS=6", "BUF_AW=10"]),
    "chip3": ("test", ["COCOTB_TEST_MODULES=test", "COCOTB_TEST_FILTER=lanes_that_are", "LANES=3"]),
    "lock": ("test/dp", ["SEEDS=30", "CYCLES=4000"]),
    "dp": ("test", ["COCOTB_TEST_MODULES=test_dp"]),
    "match": ("test", ["COCOTB_TEST_MODULES=test_onfi", "COCOTB_TEST_FILTER=match_looks"]),
}
WRITE_WORD = "              hb_addr  <= baddr_q;\n              hb_wdata <= {acc_q, rx_byte};\n"
READ_NEXT = "            hb_addr  <= baddr_q + 10'd1;\n            baddr_q  <= baddr_q + 10'd1;\n"
MUTANTS = [
    # (rule, name, file, old, new, builds)
    ("B1", "DP_INFO one bit off", DP, "rvalue = 32'd1 << BUF_AW;", "rvalue = 32'd1 << (BUF_AW - 1);", ["chip", "port"]),
    ("B1", "DP_INFO always says 1024", DP, "rvalue = 32'd1 << BUF_AW;", "rvalue = 32'd1024;", ["chip512"]),
    ("B1", "DP_INFO also at the next index", DP, "rvalue = {15'd0, run, 6'd0, pc};", "rvalue = 32'd1 << BUF_AW;", ["chip", "port"]),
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
    ("B5", "a write waits for the next one", DP, "din_q <= d_m ? rx_word : s_m ? s_mwdata : hb_wdata;",
     "begin din_q <= late_q; late_q <= hb_wdata; end", ["chip"]),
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
    ("B10", "a chip without BUF says it has one word", DP, "      assign bus_rdata = 32'd0;\n",
     "      assign bus_rdata = {31'd0, bus_raddr == 8'hB0};\n", ["nobuf"]),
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

    ("S1", "GO leaves FEED at work", DP, ".stop(dp_stop || restart), .busy(feed_busy)", ".stop(dp_stop), .busy(feed_busy)", ["lock", "dp"]),
    ("S1", "GO keeps the errors of the last run", DP, "((wr && wa == R_CHECK_COUNT) || restart)", "(wr && wa == R_CHECK_COUNT)", ["lock"]),
    ("S1", "GO starts a script that runs again", SCRIPT, "      if (stop) st_q <= S_IDLE;\n",
     "      if (go) begin pc_q <= go_addr; st_q <= S_FETCH; end\n      if (stop) st_q <= S_IDLE;\n", ["lock"]),
    ("S2", "SAME does nothing", SCRIPT, "if (!same) ir_q[17:10] <=", "ir_q[17:10] <=", ["lock", "dp"]),
    ("S2", "PACK sends the high half first", SCRIPT, "half_q ? v_q[31:16] : v_q[15:0]", "half_q ? v_q[15:0] : v_q[31:16]", ["lock"]),
    ("S2", "STORE shows LOST to the script", DP, "lost_q && !r_sel", "lost_q", ["lock"]),
    ("S2", "DJNZ goes one round too many", SCRIPT, "op == OP_DJNZ && !one", "op == OP_DJNZ && !zero", ["lock", "dp"]),
    ("S2", "JUMP takes errors for no errors", SCRIPT, "3'd1:    cond = errors;", "3'd1:    cond = !errors;", ["lock"]),
    ("S3", "ADD takes a negative number for a large one", SCRIPT, "{{14{ir_q[27]}}, ir_q[27:10]}", "{14'd0, ir_q[27:10]}", ["lock"]),
    ("S4", "NONE sets TIMEOUT", SCRIPT, "!hit && one && !only_time;", "!hit && one;", ["lock"]),
    ("S4", "a flag on the last cycle comes too late", SCRIPT, "          if (hit)          st_q", "          if (hit && !one)  st_q", ["lock"]),
    ("S4", "a limit counts one cycle too many", SCRIPT, "wire time_up   = one || (only_time && zero);", "wire time_up   = zero;", ["lock"]),
    ("S5", "a word that is no command is skipped", SCRIPT, "          default:                   st_q <= S_IDLE;",
     "          default:                   st_q <= S_FETCH;", ["lock", "dp"]),
    ("S6", "STOP waits for the end of the command", SCRIPT, "      if (stop) st_q <= S_IDLE;\n",
     "      if (stop && st_q == S_FETCH) st_q <= S_IDLE;\n", ["lock", "dp"]),
    ("S7", "a script does not see a word it has just changed", SCRIPT, "  assign m_wdata = sum;", "  assign m_wdata = (op == OP_ADD && var_a == pc_q) ? v_q : sum;", ["lock"]),
    ("S8", "STORE does not pause", SCRIPT, "last ? S_FETCH : S_REST;", "last ? S_FETCH : S_REG;", ["lock"]),
    ("F1", "FEED sets a flag that nobody asked for", FEED, "st_q <= flag_en_q ? F_FLAG : F_IDLE;", "st_q <= F_FLAG;", ["lock"]),
    ("F1", "FEED sends one word less", FEED, "none = count_q == 16'd0;", "none = count_q[15:1] == 15'd0;", ["lock", "dp"]),
    ("F2", "the generator's first word is not the seed", FEED, "{24'd0, 8'd1 << flag_q} : word_q;", "{24'd0, 8'd1 << flag_q} : gen_q ? gen : word_q;", ["lock", "dp"]),
    ("F2", "FEED's generator shifts by 16", FEED, "(g1 >> 17)", "(g1 >> 16)", ["lock"]),
    ("F3", "FEED does not look whether there is room", FEED, "(st_q == F_PUSH && !tx_full[lane_q])", "(st_q == F_PUSH)", ["lock", "dp"]),
    ("F4", "FEED goes on when its area is written", FEED, "if (stop || wr_data || wr_area)", "if (stop || wr_data)", ["lock"]),
    ("F1", "FEED reads a word twice when it starts again", FEED, "!none && !gen_q && !wr_ctrl;", "!none && !gen_q;", ["dp"]),
    ("R1", "DRAIN reads a word twice when it starts again", DRAIN, "!none && check_q && !gen_q && !wr_ctrl)", "!none && check_q && !gen_q)", ["dp"]),
    ("R1", "DRAIN takes words that are not there", DRAIN, "D_WORD: if (rx_some) begin", "D_WORD: begin", ["lock", "dp"]),
    ("R2", "STORE is forgotten beside CHECK", DRAIN, "st_q <= sniff_q ? D_SNIFF : store_q ? D_STORE : D_POP;",
     "st_q <= sniff_q ? D_SNIFF : (store_q && !check_q) ? D_STORE : D_POP;", ["lock"]),
    ("R3", "the host pops from DRAIN's lane", SPI, "dp_lock || (dp_drain && idx_q[1:0] == dp_lane);", "dp_lock;", ["lock", "dp"]),
    ("C1", "INV does nothing", DRAIN, "[{byte_q, 3'd0} +: 8] ^ {8{inv_q}};", "[{byte_q, 3'd0} +: 8];", ["lock", "dp"]),
    ("C2", "the two counts are swapped", DRAIN, "check_count = {down_q, up_q};", "check_count = {up_q, down_q};", ["lock"]),
    ("C2", "a full count starts again at 0", DRAIN, "s[16] ? 16'hFFFF : s[15:0];", "s[15:0];", ["dp"]),
    ("C3", "the last wrong byte, not the first", DRAIN, "if (!errors && (up | down) != 8'd0)", "if ((up | down) != 8'd0)", ["lock"]),
    ("C4", "CLEAR does nothing", DRAIN, "if (wr_check || (wr_ctrl && wdata[13])) begin", "if (wr_check) begin", ["lock"]),
    ("N1", "the CRC ignores the data", SNIFF, "((step[31] ^ b[i]) ? poly", "(step[31] ? poly", ["lock", "dp"]),
    ("N2", "LSB_FIRST turns no nibble around", SNIFF, "lsb_first_q ? {bits[0], bits[1], bits[2], bits[3]} : bits;", "bits;", ["lock"]),
    ("N2", "HIGH_FIRST does nothing", SNIFF, "n_q[2:1] ^ {2{high_first_q}}", "n_q[2:1]", ["lock"]),
    ("N3", "DRAIN breaks into FEED's word", SNIFF, "(n_q == 3'd0) ? d_req : drain_q;", "d_req;", ["lock"]),
    ("T1", "TRACE does not see the output enables", TOP, ".pins({uo_lane, uio_oe, uio_out})", ".pins({uo_lane, 8'd0, uio_out})", ["lock"]),
    ("T1", "TRACE starts at 0", DP, "trace_q <= 32'd1;", "trace_q <= 32'd0;", ["lock", "dp"]),
    ("T1", "TRACE goes on when the script has ended", DP, "else if (run)                         trace_q", "else                                  trace_q", ["lock"]),
    ("H1", "SCRIPT does not wait for FEED", DP, ".m_ok(!d_m && !f_m),", ".m_ok(!d_m),", ["lock"]),
    ("H1", "SCRIPT waits for the host", DP, ".m_ok(!d_m && !f_m),", ".m_ok(!d_m && !f_m && !hb_req),", ["lock", "dp"]),
    ("H1", "FEED waits for the host", DP, ".m_req(f_m), .m_ok(!d_m),", ".m_req(f_want), .m_ok(!d_m && !hb_req),", ["lock", "dp"]),
    ("H1", "DRAIN waits for the host", DP, ".m_ok(1'b1)", ".m_ok(!hb_req)", ["lock", "dp"]),
    ("H1", "DRAIN's flag gets lost behind a push", DP, "assign dp_addr  = d_b ? REG_IRQ_FORCE : f_b ? f_baddr : s_baddr;",
     "assign dp_addr  = f_b ? f_baddr : d_b ? REG_IRQ_FORCE : s_baddr;", ["lock"]),
    ("H2", "the host writes BUF while a script runs", DP, "(hb_req && !(hb_we && run)) || h_wait_q;", "hb_req || h_wait_q;", ["lock"]),
    ("H2", "the host writes registers while a script runs", SPI, "HAS_BUF != 0 && (dp_lock || !host_we);", "HAS_BUF != 0 && !host_we;", ["lock", "dp"]),
    ("H2", "a dropped write takes the bus from SCRIPT", DP, ".b_ok(dp_we_ok && !d_b && !f_b),", ".b_ok(dp_we_ok && !d_b && !f_b && !dp_lost),", ["lock", "dp"]),
    ("H2", "a dropped pop does not set LOST", SPI, " || (pop_lock && host_pop));", ");", ["lock"]),
    ("H3", "a push is lost when the host has the bus", DP, ".b_ok(dp_we_ok && !d_b), .tx_full", ".b_ok(!d_b), .tx_full", ["lock"]),
    ("H4", "the host does not get BUF when it has to wait", DP, "h_wait_q <= h_m && !h_ok;", "h_wait_q <= 1'b0;", ["lock", "dp"]),
    ("H5", "the host reads the register that the script reads", DP, "else if (!r_sel) rdata_q <= rvalue;", "else             rdata_q <= rvalue;", ["lock", "dp"]),
    # The lockstep of the lanes misses the first one: in 200 seeds no byte that matters changes right behind a strobe
    ("9.4", "the match unit takes the byte a cycle later", CORE, "((sync2_q[7:0] ^ match_ctrl_q[23:16])",
     "((sync1_q[7:0] ^ match_ctrl_q[23:16])", ["match"]),
    ("9.4", "the match unit takes the qualifier a cycle later", CORE, "sync2_q[match_ctrl_q[14:10]] == match_ctrl_q[15]",
     "sync1_q[match_ctrl_q[14:10]] == match_ctrl_q[15]", ["match"]),
]
# What some bugs need besides: a register, or the same slip in the decoder of the host's strobes. A wire that gets its value
# where it is declared has a declaration of its own: Icarus 12 does not take it in a list with others.
EXTRA = {
    "a BUF write also writes a register": (SPI, "(state_q == S_PUSH32 || state_q == S_REG_VAL));", "(state_q == S_PUSH32 || state_q == S_REG_VAL || state_q == S_BUF_WR));"),
    "a BUF read pops an RX FIFO": (SPI, "host_pop  = last_byte && state_q == S_RREG && idx_is_rxf;", "host_pop  = last_byte && ((state_q == S_RREG && idx_is_rxf) || state_q == S_BUF_RD);"),
    "a write waits for the next one": (DP, "      reg [31:0]       din_q, hb_rdata_q;", "      reg [31:0]       din_q, hb_rdata_q, late_q = 32'd0;"),
    "FEED waits for the host": (DP, "wire        d_m, f_m, s_m, d_mwe, s_mwe, h_m;", "wire        d_m, s_m, d_mwe, s_mwe, h_m, f_want;\n      wire        f_m = f_want && !hb_req;"),
    "SCK sampled every other cycle": (SPI, "  reg [2:0] sck_s, cs_s;", "  reg phase_q = 1'b0;\n  reg [2:0] sck_s, cs_s;"),
    "after a reset the port ignores the first BUF write": (
        SPI, "  reg [2:0] sck_s, cs_s;", "  reg seen_q = 1'b0;\n  always @(negedge rst_n) seen_q <= 1'b0;\n  reg [2:0] sck_s, cs_s;"),
}


def run_one(mutant, build, compile_only=False):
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
        # FST=-none: no waveform. The whole chip's is about 1 GB for each run
        goal = ["SIM_BUILD=only", "only/sim.vvp"] if compile_only else []
        r = subprocess.run(["make", *args, "FST=-none", *goal], cwd=cwd, env=dict(os.environ, PWD=str(cwd)), capture_output=True, text=True)
        if compile_only:
            made = r.returncode == 0 and (cwd / "only" / "sim.vvp").exists()
            return ("COMPILES", []) if made else ("ERROR", (r.stdout + r.stderr).splitlines()[-12:])
        try:
            cases = list(ET.parse(cwd / "results.xml").getroot().iter("testcase"))
        except (OSError, ET.ParseError):
            return "ERROR", (r.stdout + r.stderr).splitlines()[-12:]
        failed = [c.get("name") for c in cases if c.find("failure") is not None or c.find("error") is not None]
        return ("CAUGHT" if failed else "MISSED"), failed


def main():
    compile_only = "--compile" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--compile"]
    jobs = int(args[0]) if args else os.cpu_count() or 4
    only = args[1] if len(args) > 1 else ""
    work = [(m, b) for m in MUTANTS if only in m[1] for b in m[5]]
    if compile_only:
        with ThreadPoolExecutor(jobs) as pool:
            verdicts = list(pool.map(lambda w: run_one(*w, compile_only=True), work))
        for (m, build), (verdict, text) in zip(work, verdicts):
            if verdict == "ERROR":
                print(f"ERROR   {m[0]:<4} {m[1]}  [{build}]\n        " + "\n        ".join(text))
        good = sum(v == "COMPILES" for v, _ in verdicts)
        print(f"{good} of {len(work)} builds compile ({len({m[1] for m, _ in work})} bugs)")
        return 0 if work and good == len(work) else 1
    bad, catches = 0, {}
    with ThreadPoolExecutor(jobs) as pool:
        for (m, build), (verdict, tests) in zip(work, pool.map(lambda w: run_one(*w), work)):     # as they come in
            bad += verdict != "CAUGHT"
            if verdict == "CAUGHT":
                for t in tests:
                    catches.setdefault(t, set()).add(m[1])
            print(f"{verdict:<7} {m[0]:<4} {m[1]}  [{build}: {', '.join(t.removeprefix('test_') for t in tests) if verdict != 'ERROR' else ''}]", flush=True)
            if verdict == "ERROR":
                print("        " + "\n        ".join(tests), flush=True)
    print(f"\n{len(work) - bad} of {len(work)} runs caught their bug ({len({m[1] for m, _ in work})} bugs)")
    if not only:
        import re
        files = ("test_buf.py", "test_nobuf.py", "port/test_port.py", "test_dp.py", "dp/test_lockstep.py")
        names = [n for f in files
                 for n in re.findall(r"@cocotb\.test\(\)\nasync def (\w+)", (ROOT / "test" / f).read_text())]
        names += ["test_lanes_that_are_there_and_not", "test_onfi_match_looks_at_one_clock_edge"]
        for n in names:
            print(f"{len(catches.get(n, ())):>3} bugs caught by {n}")
            bad += n not in catches
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
