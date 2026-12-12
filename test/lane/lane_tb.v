`default_nettype none
`timescale 1ns / 1ps

/* Differential-test bench: nandseq_core without the SPI port. cocotb drives
   the host bus directly, and reads the whole state from dbg_state every
   cycle. uio_in follows the pad: a pin the core drives reads back its own
   level, an input pin reads what the test drives on uio_ext. */
module lane_tb ();

  reg         clk;
  reg         rst_n;
  reg         bus_we;
  reg  [3:0]  bus_addr;
  reg  [31:0] bus_wdata;
  reg  [3:0]  bus_raddr;
  wire [31:0] bus_rdata;
  reg         imem_we;
  reg  [4:0]  imem_waddr;
  reg  [15:0] imem_wdata;
  reg         txf_push;
  reg  [31:0] txf_wdata;
  reg         rxf_pop;
  wire [31:0] rxf_head;
  wire        rxf_empty;
  reg         force_we;
  reg  [15:0] force_instr;
  wire [7:0]  status_byte;
  reg  [7:0]  ui_in;
  reg  [7:0]  uio_ext;
  wire [7:0]  uio_out, uio_oe;
  wire [6:0]  uo_lane;
  wire [487:0] dbg_state;
  wire [7:0]  uio_in = (uio_oe & uio_out) | (~uio_oe & uio_ext);

  nandseq_core core (
      .clk(clk), .rst_n(rst_n),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(bus_rdata), .imem_we(imem_we), .imem_waddr(imem_waddr), .imem_wdata(imem_wdata),
      .txf_push(txf_push), .txf_wdata(txf_wdata), .rxf_pop(rxf_pop), .rxf_head(rxf_head),
      .rxf_empty(rxf_empty), .rxf_under(1'b0), .force_we(force_we), .force_instr(force_instr),
      .status_byte(status_byte), .ui_in(ui_in), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .uo_lane(uo_lane), .dbg_state(dbg_state)
  );

endmodule
