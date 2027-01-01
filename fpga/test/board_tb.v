// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// The board without its PLL (fpga/top.v), for test_board.py. The NAND's socket has the names that the chip's own test bench
// gives it (test/tb.v), so that test/nand_model.py fits.
`default_nettype none
`timescale 1ns / 1ps

module board_tb;
  reg        clk, rst_n, usb_rx, rb_n;
  reg  [7:0] uio_in;                   // DQ as the NAND drives it, where the board does not
  wire       usb_tx, nand_on, eight_on;
  wire [3:0] led;
  wire [5:0] control;
  wire [7:0] dq;
  wire       eight_1, eight_2, eight_5, eight_6, other_oe_n;
  reg        flash_do;                 // what a flash says, while it has its supply
  reg        their_cs_n, their_sck, their_mosi;      // another controller, behind a buffer that has its supply from the flash's

  parameter integer LANES = 4;
  nandseq_fpga #(.LANES(LANES), .BAUD_START(4_000_000), .BAUD_FAST(5_000_000), .LEND(8000)) board (
      .clk(clk), .rst_n(rst_n), .usb_rx(usb_rx), .usb_tx(usb_tx), .nand_dq(dq), .nand_cle(control[0]), .nand_ale(control[1]),
      .nand_we_n(control[2]), .nand_re_n(control[3]), .nand_ce_n(control[4]), .nand_wp_n(control[5]), .nand_rb_n(rb_n),
      .nand_on(nand_on), .nand_vcc(nand_on), .eight_1(eight_1), .eight_2(eight_2), .eight_5(eight_5), .eight_6(eight_6),
      .eight_on(eight_on), .eight_vcc(eight_on), .other_oe_n(other_oe_n), .led(led)
  );
  wire through = eight_on && !other_oe_n;
  assign eight_1 = through ? their_cs_n : 1'bz;
  assign eight_6 = through ? their_sck : 1'bz;
  assign eight_5 = through ? their_mosi : 1'bz;
  assign eight_2 = eight_on ? flash_do : 1'bz;           // z while the flash does not drive it
  assign (pull1, pull0) eight_1 = eight_on;                // the pull-ups hang on the switched supply
  assign (pull1, pull0) eight_6 = eight_on;
  assign (pull1, pull0) eight_5 = eight_on;
  assign (pull1, pull0) eight_2 = 1'b0;                    // DO: a Raspberry Pi pulls its MISO down

  wire [7:0] uo_out  = {1'b0, !nand_on, control};
  wire [7:0] uio_oe  = board.n ? board.oe : 8'd0;
  wire [7:0] uio_out = board.out;
  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : drive
      assign dq[i] = uio_oe[i] ? 1'bz : uio_in[i];
    end
  endgenerate
endmodule
