`default_nettype none
`timescale 1ns / 1ps

/* Differential-test bench: nandseq_core without the SPI port. cocotb drives
   the host bus directly, and reads the whole state from dbg_state every
   cycle. uio_in follows the pad: a pin the core drives reads back its own
   level, an input pin reads what the test drives on uio_ext. */
module lane_tb #(
    parameter integer LANES = 4
) ();

  reg         clk;
  reg         rst_n;
  reg         bus_we;
  reg  [7:0]  bus_addr;
  reg  [31:0] bus_wdata;
  reg  [7:0]  bus_raddr;
  wire [31:0] bus_rdata;
  reg         rx_pop;
  reg  [1:0]  rx_lane;
  wire [3:0]  rx_nonempty;
  wire [7:0]  status_byte;
  reg  [7:0]  ui_in;
  reg  [7:0]  uio_ext;
  wire [7:0]  uio_out, uio_oe;
  wire [6:0]  uo_lane;
  wire [752 + 584 * LANES - 1:0] dbg_state;
  wire [7:0]  uio_in = (uio_oe & uio_out) | (~uio_oe & uio_ext);

  nandseq_core #(.LANES(LANES)) core (
      .clk(clk), .rst_n(rst_n),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(bus_rdata), .rx_pop(rx_pop), .rx_under(1'b0), .rx_lane(rx_lane),
      .rx_nonempty(rx_nonempty), .status_byte(status_byte),
      .ui_in(ui_in), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .uo_lane(uo_lane), .dbg_state(dbg_state)
  );

endmodule
