/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * P9: the host's access to BUF never waits long, whatever the units do. The host port has 8 SCK periods from
 * asking for a word to needing it, 64 clock cycles at the fastest SCK it can read with (clk / 8).
 * The first state is any state, and BUF returns any words.
 */
module host_waits (
    input wire         clk, sck, mosi, cs_n,
    input wire [31:0]  core_rdata,
    input wire [7:0]   status, irq,
    input wire [127:0] rx_heads,
    input wire [22:0]  pins
);
  localparam int LIMIT = 13;                      // the smallest that holds: 12 edges without BUF, the 13th gets it
  logic        bus_we, rx_pop, rx_under, hb_req, hb_we, dp_we, dp_we_ok, dp_pop, dp_pop_ok, dp_lock, dp_drain, dp_lost,
               dp_stop, miso;
  logic [7:0]  bus_addr, bus_raddr, dp_addr;
  logic [31:0] bus_wdata, dp_rdata, hb_wdata, hb_rdata, dp_wdata;
  logic [1:0]  rx_lane, dp_lane;
  logic [9:0]  hb_addr;
  nandseq_host_spi #(.HAS_BUF(1)) host (
      .clk, .rst_n(1'b1), .sck_in(sck), .mosi_in(mosi), .cs_n_in(cs_n), .miso, .bus_we, .bus_addr, .bus_wdata,
      .bus_raddr, .bus_rdata(core_rdata | dp_rdata), .rx_pop, .rx_under, .rx_lane, .rx_nonempty(status[7:4]), .status,
      .hb_req, .hb_we, .hb_addr, .hb_wdata, .hb_rdata, .dp_we, .dp_addr, .dp_wdata, .dp_we_ok, .dp_pop, .dp_lane,
      .dp_pop_ok, .dp_lock, .dp_drain, .dp_lost, .dp_stop);
  nandseq_dp #(.BUF_AW(10)) dp (
      .clk, .rst_n(1'b1), .bus_we, .bus_addr, .bus_wdata, .bus_raddr, .bus_rdata(dp_rdata), .hb_req, .hb_we, .hb_addr,
      .hb_wdata, .hb_rdata, .dp_we, .dp_addr, .dp_wdata, .dp_we_ok, .dp_pop, .dp_lane, .dp_pop_ok, .dp_lock, .dp_drain,
      .dp_lost, .dp_stop, .status, .irq, .rx_heads, .pins);

  logic [5:0] waited = 6'd0;                      // edges on which the host asked and did not get BUF, in a row
  always @(posedge clk) waited <= (dp.g_buf.h_m && !dp.g_buf.h_ok) ? waited + 6'd1 : 6'd0;
  always @(*) begin
    assert (waited < LIMIT);
    cover (waited == 6'd4);
  end
endmodule
