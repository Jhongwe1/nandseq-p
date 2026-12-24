/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The host port and the data plane without the lanes, for test_port.py: the same two modules as in
 * project.v, wired the same way. In nandseq_core's place, each register index below 0xB0 reads a
 * value that names the index, and the test drives the status byte.
 */
`default_nettype none
`timescale 1ns / 1ps

module port_tb #(
    parameter integer BUF_AW = 10
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       sck,
    input  wire       mosi,
    input  wire       cs_n,
    input  wire [7:0] status,
    output wire       miso,
    output wire       bus_we,
    output wire       rx_pop
);

  wire [7:0]  bus_addr, bus_raddr;
  wire [31:0] bus_wdata, dp_rdata, hb_wdata, hb_rdata;
  wire        rx_under, hb_req, hb_we;
  wire [1:0]  rx_lane;
  wire [9:0]  hb_addr;
  wire        dp_we, dp_we_ok, dp_pop, dp_pop_ok, dp_lock, dp_drain, dp_lost, dp_stop;
  wire [7:0]  dp_addr;
  wire [31:0] dp_wdata;
  wire [1:0]  dp_lane;
  wire [31:0] core_rdata = (bus_raddr < 8'hB0) ? {8'hC5, bus_raddr, ~bus_raddr, 8'h3A} : 32'd0;

  nandseq_host_spi #(.HAS_BUF(BUF_AW != 0 ? 1 : 0)) host (
      .clk(clk), .rst_n(rst_n), .sck_in(sck), .mosi_in(mosi), .cs_n_in(cs_n), .miso(miso),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(core_rdata | dp_rdata), .rx_pop(rx_pop), .rx_under(rx_under), .rx_lane(rx_lane),
      .rx_nonempty(4'b0000), .status(status),
      .hb_req(hb_req), .hb_we(hb_we), .hb_addr(hb_addr), .hb_wdata(hb_wdata), .hb_rdata(hb_rdata),
      .dp_we(dp_we), .dp_addr(dp_addr), .dp_wdata(dp_wdata), .dp_we_ok(dp_we_ok), .dp_pop(dp_pop),
      .dp_lane(dp_lane), .dp_pop_ok(dp_pop_ok), .dp_lock(dp_lock), .dp_drain(dp_drain), .dp_lost(dp_lost), .dp_stop(dp_stop)
  );

  nandseq_dp #(.BUF_AW(BUF_AW)) dp (
      .clk(clk), .rst_n(rst_n),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr), .bus_rdata(dp_rdata),
      .hb_req(hb_req), .hb_we(hb_we), .hb_addr(hb_addr), .hb_wdata(hb_wdata), .hb_rdata(hb_rdata),
      .dp_we(dp_we), .dp_addr(dp_addr), .dp_wdata(dp_wdata), .dp_we_ok(dp_we_ok), .dp_pop(dp_pop),
      .dp_lane(dp_lane), .dp_pop_ok(dp_pop_ok), .dp_lock(dp_lock), .dp_drain(dp_drain), .dp_lost(dp_lost), .dp_stop(dp_stop),
      .status(status), .irq(8'd0), .rx_heads(128'd0), .pins(23'd0)
  );

endmodule
