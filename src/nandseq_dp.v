/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P data plane (v2, docs/isa.md 14): it runs a whole experiment without the host.
 *
 *   BUF     one IHP SRAM macro of 32-bit words (1024 or 512, BUF_AW). The host writes and reads it through
 *           the SPI port, commands 0x09 BUF_WRITE and 0x0A BUF_READ (nandseq_host_spi.v)
 *   FEED    words from BUF or a generator to a lane's TX FIFO                      nandseq_feed.v
 *   DRAIN   words from a lane's RX FIFO to BUF, or compared (CHECK), or dropped    nandseq_drain.v
 *   SNIFF   a CRC of the words FEED or DRAIN moves                                 nandseq_sniff.v
 *   SCRIPT  a list of commands in BUF that writes registers, waits, counts, jumps  nandseq_script.v
 *   TRACE   the signature of everything the output pins did while the script ran   here
 *
 * All of it hangs on what a host already has: the units push a FIFO, set a flag or change a program with a
 * register write, and take an RX word with a pop. The host port merges those into its own bus (dp_we, dp_pop),
 * so nandseq_core sees nothing new: it is v1.2's core, but for the number in ID (formal/core_v12.sh).
 *
 * Same image, same cycles. GO starts clean: it stops FEED and DRAIN, clears CHECK, TIMEOUT and BAD, and sets
 * TRACE to 1. While the script runs, nothing the host does can change what the chip does on any cycle,
 * except STOP (proven in formal/same_cycles.sv): its register writes, RX pops and BUF writes are
 * dropped, and LOST in DP_STATUS says so; its reads use the SRAM and the registers only on cycles when nobody
 * else does. One condition: the lane programs do not read pins 16-18, which are the host's SPI pins.
 *
 * The units share the SRAM and the bus in a fixed order: DRAIN, FEED, SCRIPT. The host comes last at the SRAM, and
 * first on the bus when no script runs. It never waits long for the SRAM (formal/host_waits.sv): FEED and DRAIN
 * use it once or twice for a word, which takes them 4 cycles or more, and SCRIPT pauses in a STORE.
 *
 * The macro takes every input from a flop, and its output goes into a flop before anything uses it: with 1024 words
 * its clock-to-output is 7.1 to 7.6 ns at the slow corner, and it has no silicon yet. An access that is taken on
 * edge E reaches the macro on E+1, and a read's word is in a flop after E+2. A host access that hb_req starts
 * is taken one edge later if nobody else wants the macro.
 *
 * BUF_AW = 0 builds none of this: the registers read 0, the host port does not know the two commands, and
 * the chip is v1.2, but for the number in ID (docs/isa.md 14.1, B10; proven in formal/v12.sh).
 */

`default_nettype none

module nandseq_dp #(
    parameter integer BUF_AW = 10     // 10: 1024 words, 9: 512 words, 0: no data plane
) (
    input  wire         clk,
    input  wire         rst_n,

    // registers 0xB0-0xBF: written on nandseq_core's bus, read through a flop
    input  wire         bus_we,
    input  wire [7:0]   bus_addr,
    input  wire [31:0]  bus_wdata,
    input  wire [7:0]   bus_raddr,     // the register the host reads
    output wire [31:0]  bus_rdata,     // its value; 0 for a register that is not here

    // the host port's accesses to BUF
    input  wire         hb_req,        // one-cycle strobe
    input  wire         hb_we,         // 1 writes hb_wdata, 0 reads; held until the next strobe, as the two below
    input  wire [9:0]   hb_addr,       // word address; the bits above BUF_AW are ignored
    input  wire [31:0]  hb_wdata,
    output wire [31:0]  hb_rdata,      // the word of the last read

    // the data plane's register writes and RX pops, which the host port puts on nandseq_core's bus
    output wire         dp_we,
    output wire [7:0]   dp_addr,
    output wire [31:0]  dp_wdata,
    input  wire         dp_we_ok,      // 0: the host writes on this edge, so ask again
    output wire         dp_pop,
    output wire [1:0]   dp_lane,
    input  wire         dp_pop_ok,
    output wire         dp_lock,       // a script runs: the host writes nothing and pops nothing
    output wire         dp_drain,      // DRAIN works: the host pops nothing from dp_lane
    input  wire         dp_lost,       // the host port dropped a write or a pop for that
    input  wire         dp_stop,       // the host wrote STOP

    // what the data plane sees of nandseq_core
    input  wire [7:0]   status,        // 7:4 RX FIFO not empty, 3:0 TX FIFO full, one bit per lane
    input  wire [7:0]   irq,
    input  wire [127:0] rx_heads,      // the oldest word in each lane's RX FIFO
    input  wire [22:0]  pins           // the output pins: uio_out, uio_oe, uo_out[6:0]
);

  generate
    if (BUF_AW > 0) begin : g_buf
      localparam [3:0] R_DP_INFO = 4'h0, R_SCRIPT_CTRL = 4'h1, R_SCRIPT_RP = 4'h2, R_FEED_DATA = 4'h3,
                       R_FEED_AREA = 4'h4, R_FEED_CTRL = 4'h5, R_DRAIN_DATA = 4'h6, R_DRAIN_AREA = 4'h7,
                       R_DRAIN_CTRL = 4'h8, R_SNIFF_CTRL = 4'h9, R_SNIFF_POLY = 4'hA, R_SNIFF_DATA = 4'hB,
                       R_CHECK_COUNT = 4'hC, R_CHECK_FIRST = 4'hD, R_TRACE = 4'hE, R_DP_STATUS = 4'hF;
      localparam [7:0] REG_IRQ_FORCE = 8'd13;

      // ------------------------------------------------- the units
      wire        run, feed_busy, drain_busy, errors, set_timeout, set_bad;
      wire [9:0]  pc, rp, feed_ptr, drain_ptr;
      wire [15:0] feed_count, drain_count;
      wire [31:0] check_count, check_first, sniff_data;
      reg         timeout_q, bad_q, lost_q;

      wire        wr = bus_we && bus_addr[7:4] == 4'hB;
      wire [3:0]  wa = bus_addr[3:0];
      wire        script_go = wr && wa == R_SCRIPT_CTRL && bus_wdata[16];
      wire        restart   = script_go && !run;                              // clears what the last run left (S1)

      // BUF, in this order: DRAIN, FEED, SCRIPT, the host. A read's word is on dout two edges after it was taken
      wire        d_m, f_m, s_m, d_mwe, s_mwe, h_m;
      wire [9:0]  s_maddr;
      wire [31:0] s_mwdata, dout;
      reg  [3:0]  read1_q, read2_q;    // whose read: DRAIN 3, FEED 2, SCRIPT 1, the host 0

      // nandseq_core's bus, in the same order
      wire        d_b, f_b, s_b, d_n, f_n, d_ndone, f_ndone;
      wire [2:0]  d_flag;
      wire [7:0]  f_baddr, s_baddr;
      wire [31:0] f_bwdata, s_bwdata, f_word;
      assign dp_we    = d_b || f_b || s_b;
      assign dp_addr  = d_b ? REG_IRQ_FORCE : f_b ? f_baddr : s_baddr;
      assign dp_wdata = d_b ? {24'd0, 8'd1 << d_flag} : f_b ? f_bwdata : s_bwdata;
      assign dp_lock  = run;
      assign dp_drain = drain_busy;

      wire        r_sel;
      wire [7:0]  r_addr;
      reg  [31:0] rvalue;

      nandseq_script script (
          .clk(clk), .rst_n(rst_n), .go(script_go), .go_addr(bus_wdata[9:0]), .stop(dp_stop), .run(run), .pc(pc),
          .rp_we(wr && wa == R_SCRIPT_RP), .rp_wdata(bus_wdata[9:0]), .rp(rp),
          .m_req(s_m), .m_we(s_mwe), .m_addr(s_maddr), .m_wdata(s_mwdata), .m_ok(!d_m && !f_m),
          .m_valid(read2_q[1]), .m_rdata(dout),
          .b_req(s_b), .b_addr(s_baddr), .b_wdata(s_bwdata), .b_ok(dp_we_ok && !d_b && !f_b),
          .r_sel(r_sel), .r_addr(r_addr), .r_data(rvalue),
          .irq(irq), .errors(errors), .timed_out(timeout_q), .set_timeout(set_timeout), .set_bad(set_bad)
      );

      nandseq_feed feed (
          .clk(clk), .rst_n(rst_n), .wr_data(wr && wa == R_FEED_DATA), .wr_area(wr && wa == R_FEED_AREA),
          .wr_ctrl(wr && wa == R_FEED_CTRL), .wdata(bus_wdata), .stop(dp_stop || restart), .busy(feed_busy),
          .ptr(feed_ptr), .count(feed_count),
          .m_req(f_m), .m_ok(!d_m), .m_valid(read2_q[2]), .m_rdata(dout),
          .b_req(f_b), .b_addr(f_baddr), .b_wdata(f_bwdata), .b_ok(dp_we_ok && !d_b), .tx_full(status[3:0]),
          .n_req(f_n), .word(f_word), .n_done(f_ndone)
      );

      wire [31:0] rx_word = rx_heads[{dp_lane, 5'd0} +: 32];
      nandseq_drain drain (
          .clk(clk), .rst_n(rst_n), .wr_data(wr && wa == R_DRAIN_DATA), .wr_area(wr && wa == R_DRAIN_AREA),
          .wr_ctrl(wr && wa == R_DRAIN_CTRL), .wr_check((wr && wa == R_CHECK_COUNT) || restart), .wdata(bus_wdata),
          .stop(dp_stop || restart), .busy(drain_busy), .ptr(drain_ptr), .count(drain_count),
          .check_count(check_count), .check_first(check_first), .errors(errors),
          .lane(dp_lane), .rx_some(status[{1'b1, dp_lane}]), .rx_word(rx_word), .pop(dp_pop), .pop_ok(dp_pop_ok),
          .m_req(d_m), .m_we(d_mwe), .m_ok(1'b1), .m_valid(read2_q[3]), .m_rdata(dout),
          .b_req(d_b), .b_flag(d_flag), .b_ok(dp_we_ok), .n_req(d_n), .n_done(d_ndone)
      );

      nandseq_sniff sniff (
          .clk(clk), .rst_n(rst_n), .wr_ctrl(wr && wa == R_SNIFF_CTRL), .wr_poly(wr && wa == R_SNIFF_POLY),
          .wr_data(wr && wa == R_SNIFF_DATA), .wdata(bus_wdata), .data(sniff_data),
          .f_req(f_n), .f_word(f_word), .f_done(f_ndone), .d_req(d_n), .d_word(rx_word), .d_done(d_ndone)
      );

      // ------------------------------------------------- TRACE and DP_STATUS
      // TRACE is 1 when a script starts, and on each edge until it ends it steps like the generator in
      // nandseq_feed.v and takes the output pins in. So it also counts cycles: while the pins stand still,
      // a value comes back after 2^32 - 1 of them. One value of the 2^32 is different, it stays as it is:
      // 0 when the pins are 0, which TRACE never reaches from 1, and another for other levels.
      reg  [31:0] trace_q;
      wire [31:0] t1 = trace_q ^ (trace_q << 13);
      wire [31:0] t2 = t1 ^ (t1 >> 17);
      always @(posedge clk or negedge rst_n) begin      // rst_n is asynchronous (project.v)
        if (!rst_n) begin
          trace_q   <= 32'd0;
          timeout_q <= 1'b0;
          bad_q     <= 1'b0;
          lost_q    <= 1'b0;
        end else begin
          if (restart || (wr && wa == R_TRACE)) trace_q <= 32'd1;
          else if (run)                         trace_q <= t2 ^ (t2 << 5) ^ {9'd0, pins};
          // the sticky bits: a 1 written clears one, and a new event on the same edge wins
          if (restart || (wr && wa == R_DP_STATUS && bus_wdata[8])) timeout_q <= 1'b0;
          if (restart || (wr && wa == R_DP_STATUS && bus_wdata[9])) bad_q     <= 1'b0;
          if (wr && wa == R_DP_STATUS && bus_wdata[10])             lost_q    <= 1'b0;
          if (set_timeout)                         timeout_q <= 1'b1;
          if (set_bad)                             bad_q     <= 1'b1;
          if (dp_lost || (hb_req && hb_we && run)) lost_q    <= 1'b1;
        end
      end

      // ------------------------------------------------- register reads
      // For the script's STORE at once; for the host through a flop, so that nandseq_core's read multiplexer
      // gets no longer. At SCK = clk/8 or slower the host cannot tell (H5): its port sets bus_raddr at least
      // three edges before it takes the value, and STORE reads on every third edge at most.
      // A script reads LOST as 0: that bit is about the host, and a run must not depend on the host.
      wire [7:0] raddr = r_sel ? r_addr : bus_raddr;
      reg [31:0] rdata_q;
      always @(*) begin
        rvalue = 32'd0;
        if (raddr[7:4] == 4'hB)
          case (raddr[3:0])
            R_DP_INFO:     rvalue = 32'd1 << BUF_AW;                          // BUF's words
            R_SCRIPT_CTRL: rvalue = {15'd0, run, 6'd0, pc};
            R_SCRIPT_RP:   rvalue = {22'd0, rp};
            R_FEED_AREA:   rvalue = {feed_count, 6'd0, feed_ptr};
            R_DRAIN_AREA:  rvalue = {drain_count, 6'd0, drain_ptr};
            R_SNIFF_DATA:  rvalue = sniff_data;
            R_CHECK_COUNT: rvalue = check_count;
            R_CHECK_FIRST: rvalue = check_first;
            R_TRACE:       rvalue = trace_q;
            R_DP_STATUS:   rvalue = {21'd0, lost_q && !r_sel, bad_q, timeout_q, 4'd0, errors, drain_busy, feed_busy, run};
            default: ;
          endcase
      end
      always @(posedge clk or negedge rst_n) begin
        if (!rst_n)      rdata_q <= 32'd0;
        else if (!r_sel) rdata_q <= rvalue;
      end
      assign bus_rdata = rdata_q;

      // ------------------------------------------------- BUF
      reg              men_q, wen_q, ren_q, h_wait_q;
      reg [BUF_AW-1:0] addr_q;
      reg [31:0]       din_q, hb_rdata_q;

      // the host's strobe waits here while the others go first. During a script it can only read
      wire        h_we   = hb_we && !run;
      assign h_m = (hb_req && !(hb_we && run)) || h_wait_q;
      wire        h_ok   = !d_m && !f_m && !s_m;
      wire        m_req  = d_m || f_m || s_m || h_m;
      wire        m_we   = d_m ? d_mwe : f_m ? 1'b0 : s_m ? s_mwe : h_we;
      wire [9:0]  m_addr = d_m ? drain_ptr : f_m ? feed_ptr : s_m ? s_maddr : hb_addr;

      always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          men_q      <= 1'b0;
          wen_q      <= 1'b0;
          ren_q      <= 1'b0;
          h_wait_q   <= 1'b0;
          addr_q     <= {BUF_AW{1'b0}};
          din_q      <= 32'd0;
          read1_q    <= 4'd0;
          read2_q    <= 4'd0;
          hb_rdata_q <= 32'd0;
        end else begin
          men_q    <= m_req;
          wen_q    <= m_req && m_we;
          ren_q    <= m_req && !m_we;
          h_wait_q <= h_m && !h_ok;
          if (m_req) addr_q <= m_addr[BUF_AW-1:0];
          if (m_req && m_we) din_q <= d_m ? rx_word : s_m ? s_mwdata : hb_wdata;
          read1_q <= m_we ? 4'd0 : {d_m, f_m && !d_m, s_m && !d_m && !f_m, h_m && h_ok};
          read2_q <= read1_q;
          if (read2_q[0]) hb_rdata_q <= dout;
        end
      end

      assign hb_rdata = hb_rdata_q;

      // The instance name (dp.g_buf.g_mem.sram after flattening) is in MACROS and
      // PDN_MACRO_CONNECTIONS of src/config.json.
      if (BUF_AW == 10) begin : g_mem
        RM_IHPSG13_1P_1024x32_c2_bm_bist sram (
            .A_CLK(clk), .A_MEN(men_q), .A_WEN(wen_q), .A_REN(ren_q),
            .A_ADDR(addr_q), .A_DIN(din_q), .A_BM(32'hFFFFFFFF),
            .A_DLY(1'b1),                                   // must be tied high (datasheet)
            .A_DOUT(dout),
            .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
            .A_BIST_REN(1'b0), .A_BIST_ADDR(10'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
        );
      end else begin : g_mem
        wire _unused = m_addr[9];                           // 512 words: the address bits above are ignored
        RM_IHPSG13_1P_512x32_c2_bm_bist sram (
            .A_CLK(clk), .A_MEN(men_q), .A_WEN(wen_q), .A_REN(ren_q),
            .A_ADDR(addr_q), .A_DIN(din_q), .A_BM(32'hFFFFFFFF),
            .A_DLY(1'b1),
            .A_DOUT(dout),
            .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
            .A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
        );
      end
    end else begin : g_buf
      assign bus_rdata = 32'd0;
      assign hb_rdata  = 32'd0;
      assign dp_we     = 1'b0;
      assign dp_addr   = 8'd0;
      assign dp_wdata  = 32'd0;
      assign dp_pop    = 1'b0;
      assign dp_lane   = 2'd0;
      assign dp_lock   = 1'b0;
      assign dp_drain  = 1'b0;
      wire _unused = &{clk, rst_n, bus_we, bus_addr, bus_wdata, bus_raddr, hb_req, hb_we, hb_addr, hb_wdata,
                       dp_we_ok, dp_pop_ok, dp_lost, dp_stop, status, irq, rx_heads, pins, 1'b0};
    end
  endgenerate

endmodule
