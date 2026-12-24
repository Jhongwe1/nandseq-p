/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * P7, second half: a data plane that nobody uses is not there. Two host ports on the same pins: one without
 * BUF, which v12.sh proves to be v1.2's, and one with the whole data plane behind it. As long as no frame
 * starts with 0x09 or 0x0A, and none names a register from 0xB0 to 0xBF, they do the same on every cycle:
 * the same pins, and the same register writes and pops for nandseq_core. The SRAM is never accessed.
 */
module v12_port (
    input wire        clk, rst_n, sck, mosi, cs_n,
    input wire [31:0] bus_rdata, hb_rdata,            // from nandseq_core; and from a BUF that is not there
    input wire [3:0]  rx_nonempty,
    input wire [7:0]  status, irq,
    input wire [127:0] rx_heads,
    input wire [22:0] pins,
    input wire        dp_we, dp_pop, dp_lock, dp_drain,       // the port without BUF ignores all of these
    input wire [7:0]  dp_addr,
    input wire [31:0] dp_wdata,
    input wire [1:0]  dp_lane
);
  logic        lost_a, stop_a, u_we, u_we_ok, u_pop, u_pop_ok, u_lock, u_drain, u_lost, u_stop;
  logic [7:0]  u_addr;
  logic [31:0] u_wdata, u_rdata, hrd_b;
  logic [1:0]  u_lane;
  logic        miso_a, we_a, pop_a, under_a, req_a, hwe_a, miso_b, we_b, pop_b, under_b, req_b, hwe_b;
  logic [7:0]  addr_a, raddr_a, addr_b, raddr_b;
  logic [31:0] wdata_a, hwd_a, wdata_b, hwd_b;
  logic [1:0]  lane_a, lane_b;
  logic [9:0]  had_a, had_b;

  nandseq_host_spi #(.HAS_BUF(0)) a (
      .clk, .rst_n, .sck_in(sck), .mosi_in(mosi), .cs_n_in(cs_n), .miso(miso_a), .bus_we(we_a), .bus_addr(addr_a),
      .bus_wdata(wdata_a), .bus_raddr(raddr_a), .bus_rdata, .rx_pop(pop_a), .rx_under(under_a), .rx_lane(lane_a),
      .rx_nonempty, .status, .hb_req(req_a), .hb_we(hwe_a), .hb_addr(had_a), .hb_wdata(hwd_a), .hb_rdata,
      .dp_we, .dp_addr, .dp_wdata, .dp_we_ok(), .dp_pop, .dp_lane, .dp_pop_ok(), .dp_lock, .dp_drain, .dp_lost(lost_a), .dp_stop(stop_a));
  nandseq_host_spi #(.HAS_BUF(1)) b (
      .clk, .rst_n, .sck_in(sck), .mosi_in(mosi), .cs_n_in(cs_n), .miso(miso_b), .bus_we(we_b), .bus_addr(addr_b),
      .bus_wdata(wdata_b), .bus_raddr(raddr_b), .bus_rdata(bus_rdata | u_rdata), .rx_pop(pop_b), .rx_under(under_b), .rx_lane(lane_b),
      .rx_nonempty, .status, .hb_req(req_b), .hb_we(hwe_b), .hb_addr(had_b), .hb_wdata(hwd_b), .hb_rdata(hrd_b),
      .dp_we(u_we), .dp_addr(u_addr), .dp_wdata(u_wdata), .dp_we_ok(u_we_ok), .dp_pop(u_pop), .dp_lane(u_lane),
      .dp_pop_ok(u_pop_ok), .dp_lock(u_lock), .dp_drain(u_drain), .dp_lost(u_lost), .dp_stop(u_stop));
  nandseq_dp #(.BUF_AW(10)) dp (
      .clk, .rst_n, .bus_we(we_b), .bus_addr(addr_b), .bus_wdata(wdata_b), .bus_raddr(raddr_b), .bus_rdata(u_rdata),
      .hb_req(req_b), .hb_we(hwe_b), .hb_addr(had_b), .hb_wdata(hwd_b), .hb_rdata(hrd_b),
      .dp_we(u_we), .dp_addr(u_addr), .dp_wdata(u_wdata), .dp_we_ok(u_we_ok), .dp_pop(u_pop), .dp_lane(u_lane),
      .dp_pop_ok(u_pop_ok), .dp_lock(u_lock), .dp_drain(u_drain), .dp_lost(u_lost), .dp_stop(u_stop),
      .status, .irq, .rx_heads, .pins);

  logic past_valid = 1'b0;
  always @(posedge clk) past_valid <= 1'b1;
  always @(*) if (!past_valid) assume (!rst_n);

  // the host sends no BUF command, and names no register of the data plane
  always @(*) if (b.byte_done && b.state_q == b.S_CMD) assume (b.rx_byte != b.CMD_BUF_WRITE && b.rx_byte != b.CMD_BUF_READ);
  always @(*) assume (raddr_b[7:4] != 4'hB);

  always @(posedge clk) if (past_valid) begin
    assert ({miso_a, we_a, addr_a, wdata_a, raddr_a, pop_a, under_a, lane_a} ==
            {miso_b, we_b, addr_b, wdata_b, raddr_b, pop_b, under_b, lane_b});
    assert (!req_b && !lost_a && !stop_a);
    // the lemma that makes this inductive: every unit is off, and the two ports hold the same state
    assert (dp.g_buf.script.st_q == 4'd0 && dp.g_buf.feed.st_q == 3'd0 && dp.g_buf.drain.st_q == 3'd0);
    assert (!dp.g_buf.h_wait_q && !dp.g_buf.men_q && u_rdata == 32'd0);
    assert (b.state_q < b.S_BUF_ADDR);
    assert ({a.sck_s, a.cs_s, a.mosi_s, a.bit_q, a.rx_q, a.tx_q, a.state_q, a.cmd_q, a.hi_q, a.acc_q, a.nbyte_q,
             a.idx_q, a.inc_q, a.lane_q, a.iaddr_q, a.rd_q, a.rd_valid_q} ==
            {b.sck_s, b.cs_s, b.mosi_s, b.bit_q, b.rx_q, b.tx_q, b.state_q, b.cmd_q, b.hi_q, b.acc_q, b.nbyte_q,
             b.idx_q, b.inc_q, b.lane_q, b.iaddr_q, b.rd_q, b.rd_valid_q});
  end

  // not vacuous: a whole frame that writes a register gets through
  always @(posedge clk) if (past_valid && rst_n) cover (we_a && addr_a == 8'd4);
endmodule
