/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P top level, ISA v1.1 with four lanes (docs/isa.md, docs/info.md).
 *
 * Pins
 *   ui_in[0]  HOST_SCK    ui_in[1]  HOST_MOSI    ui_in[2]  HOST_CS_N
 *   ui_in[7:0]   lane pins 16-23 (inputs; 16-18 are also the host pins)
 *   uo_out[6:0]  lane pins 8-14 (outputs)           uo_out[7] HOST_MISO
 *   uio[7:0]     lane pins 0-7 (bidirectional, direction set by the lanes)
 */

`default_nettype none

module tt_um_jhongwe1_nandseq #(
    parameter integer LANES = 4
) (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  wire        bus_we, rx_pop, rx_under, miso;
  wire [7:0]  bus_addr, bus_raddr, status;
  wire [31:0] bus_wdata, bus_rdata;
  wire [1:0]  rx_lane;
  wire [3:0]  rx_nonempty;
  wire [6:0]  uo_lane;
  wire [551 + 584 * LANES - 1:0] dbg_state;

  nandseq_host_spi host (
      .clk(clk), .rst_n(rst_n),
      .sck_in(ui_in[0]), .mosi_in(ui_in[1]), .cs_n_in(ui_in[2]), .miso(miso),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(bus_rdata), .rx_pop(rx_pop), .rx_under(rx_under), .rx_lane(rx_lane),
      .rx_nonempty(rx_nonempty), .status(status)
  );

  nandseq_core #(.LANES(LANES)) core (
      .clk(clk), .rst_n(rst_n),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(bus_rdata), .rx_pop(rx_pop), .rx_under(rx_under), .rx_lane(rx_lane),
      .rx_nonempty(rx_nonempty), .status_byte(status),
      .ui_in(ui_in), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe), .uo_lane(uo_lane),
      .dbg_state(dbg_state)
  );

  assign uo_out = {miso, uo_lane};

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, dbg_state, 1'b0};

endmodule
