/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * P7, second half: a data plane that nobody uses is not there. Two host ports on the same pins, one without
 * BUF (v12.sh proves it is v1.2's) and one with it. As long as no frame starts with 0x09 or 0x0A, and the
 * data plane asks for nothing, they do the same on every cycle, and the SRAM is never accessed.
 */
module v12_port (
    input wire        clk, rst_n, sck, mosi, cs_n,
    input wire [31:0] bus_rdata, hb_rdata,
    input wire [3:0]  rx_nonempty,
    input wire [7:0]  status,
    input wire        dp_we, dp_pop, dp_lock, dp_drain,       // the port without BUF ignores all of these
    input wire [7:0]  dp_addr,
    input wire [31:0] dp_wdata,
    input wire [1:0]  dp_lane
);
  logic        lost_a, stop_a;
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
      .bus_wdata(wdata_b), .bus_raddr(raddr_b), .bus_rdata, .rx_pop(pop_b), .rx_under(under_b), .rx_lane(lane_b),
      .rx_nonempty, .status, .hb_req(req_b), .hb_we(hwe_b), .hb_addr(had_b), .hb_wdata(hwd_b), .hb_rdata,
      .dp_we(1'b0), .dp_addr, .dp_wdata, .dp_we_ok(), .dp_pop(1'b0), .dp_lane, .dp_pop_ok(), .dp_lock(1'b0), .dp_drain(1'b0), .dp_lost(), .dp_stop());

  logic past_valid = 1'b0;
  always @(posedge clk) past_valid <= 1'b1;
  always @(*) if (!past_valid) assume (!rst_n);

  // the host sends no BUF command
  always @(*) if (b.byte_done && b.state_q == b.S_CMD) assume (b.rx_byte != b.CMD_BUF_WRITE && b.rx_byte != b.CMD_BUF_READ);

  always @(posedge clk) if (past_valid) begin
    assert ({miso_a, we_a, addr_a, wdata_a, raddr_a, pop_a, under_a, lane_a} ==
            {miso_b, we_b, addr_b, wdata_b, raddr_b, pop_b, under_b, lane_b});
    assert (!req_b && !lost_a && !stop_a);
    // the lemma that makes this inductive: the two ports hold the same state
    assert (b.state_q < b.S_BUF_ADDR);
    assert ({a.sck_s, a.cs_s, a.mosi_s, a.bit_q, a.rx_q, a.tx_q, a.state_q, a.cmd_q, a.hi_q, a.acc_q, a.nbyte_q,
             a.idx_q, a.inc_q, a.lane_q, a.iaddr_q, a.rd_q, a.rd_valid_q} ==
            {b.sck_s, b.cs_s, b.mosi_s, b.bit_q, b.rx_q, b.tx_q, b.state_q, b.cmd_q, b.hi_q, b.acc_q, b.nbyte_q,
             b.idx_q, b.inc_q, b.lane_q, b.iaddr_q, b.rd_q, b.rd_valid_q});
  end

  // not vacuous: a whole frame that writes a register gets through
  always @(posedge clk) if (past_valid && rst_n) cover (we_a && addr_a == 8'd4);
endmodule
