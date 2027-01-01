// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// The chip with the flash on its pins, as inside the FPGA, for image.cpp. The chip's pins come out as well, for the model in C.
`default_nettype none

module chip_and_flash (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [2:0] host,            // CS_N, MOSI, SCK
    output wire       miso,
    input  wire       fresh,
    output wire [6:0] uo,
    output wire [7:0] out, oe,
    output wire [7:0] q,
    output wire       q_en, rb_n, power, wrong,
    output wire       runs             // the script
);
  assign runs = chip.dp.g_buf.run;
  wire [7:0] uo_out;
  assign {miso, uo} = uo_out;
  reg reset_over;                      // the supply comes on with a clock edge, as on every board
  always @(posedge clk) reset_over <= rst_n;
  assign power = reset_over && !uo[6];
  tt_um_jhongwe1_nandseq chip (
      .ui_in({4'd0, rb_n, host}), .uo_out(uo_out), .uio_in((out & oe) | (q & {8{q_en}} & ~oe)), .uio_out(out), .uio_oe(oe), .ena(1'b1), .clk(clk), .rst_n(rst_n)
  );
  fpga_nand flash (
      .clk(clk), .fresh(fresh), .power(power), .cle(uo[0]), .ale(uo[1]), .we_n(uo[2]), .re_n(uo[3]), .ce_n(uo[4]), .wp_n(uo[5]),
      .dq(out), .dq_en(oe), .q(q), .q_en(q_en), .rb_n(rb_n), .wrong(wrong)
  );
endmodule
