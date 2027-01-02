// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// For one_answer.py: the questions for a board, in a simulation in which some values are unknown (x). The chip here is not src/ but what one_answer.py makes of it, in which nothing guesses what an x could be.
//
// For each question the chip is reset, its memory gets the image, and GO comes over the SPI port. Then CS# is low for `early` clock cycles, and from the cycle `late` on it is high. What the programs see of
// the three pins of the host is unknown in between, and again from the cycle `look` on. With +frame that is known: play.py looks once whether the script has ended, and that begins on the cycle `look`, and then
// again on each one up to `last`. The clock register TS is unknown on each clock cycle. At the end: what is TRACE, or does nobody know?
`timescale 1ns / 1ps

// BUF's memory. Where nobody knows whether something is written, or where, nobody knows what is there from then on
module RM_IHPSG13_1P_1024x32_c2_bm_bist (
    input A_CLK, A_MEN, A_WEN, A_REN, input [9:0] A_ADDR, input [31:0] A_DIN, input A_DLY, output [31:0] A_DOUT, input [31:0] A_BM,
    input A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN, input [9:0] A_BIST_ADDR, input [31:0] A_BIST_DIN, A_BIST_BM
);
  reg [31:0] mem [0:1023], dout;
  wire write = A_MEN && A_WEN, read = A_MEN && !A_WEN && A_REN, where = ^A_ADDR !== 1'bx;
  integer k;
  assign A_DOUT = dout;
  always @(posedge A_CLK) begin
    if (write !== 1'b0) begin
      if (where) mem[A_ADDR] <= write === 1'b1 ? A_DIN : 32'hx;
      else for (k = 0; k < 1024; k = k + 1) mem[k] <= 32'hx;
    end
    if (read !== 1'b0) dout <= read === 1'b1 && where ? mem[A_ADDR] : 32'hx;
  end
endmodule

module one_answer;
  reg        clk = 0, rst_n = 1;
  reg  [2:0] host = 4, seen = 4;       // CS#, MOSI, SCK: at the chip's SPI port, and what the programs see of them
  wire [7:0] uo, out, oe, back;
  wire [2:0] more;
  tt_um_jhongwe1_nandseq chip (.ui_in({2'd0, more, host}), .seen(seen), .uo_out(uo), .uio_in(back), .uio_out(out), .uio_oe(oe), .ena(1'b1), .clk(clk), .rst_n(rst_n));
`ifdef NAND                                            // as in top.v after the letter N: the flash of ../nand/ is at the chip's pins. And what the image does not write in the memory is unknown, too
  wire [7:0] q;
  wire       drives;
  reg        fresh = 1;
  fpga_nand flash (.clk(clk), .fresh(fresh), .power(!fresh && !uo[6]), .cle(uo[0]), .ale(uo[1]), .we_n(uo[2]), .re_n(uo[3]), .ce_n(uo[4]), .wp_n(uo[5]), .dq(out), .dq_en(oe), .q(q), .q_en(drives),
                   .rb_n(more[0]), .wrong(more[2]));
  assign more[1] = !fresh && !uo[6], back = drives ? q : out & oe;
`else
  reg        fresh;
  assign more = 3'd0, back = out & oe;                 // nobody is there, and what the chip drives comes back
`endif

  integer    f, n, m, at, early, late, look, last, frame, limit;
  reg [63:0] ms;
  reg [8*200-1:0] file, name;
  reg [32767:0] image;
  reg [47:0] go = 48'h03b100010000, ask = 48'h07b100000000;
  task cycles(input integer count);
    repeat (count) begin
      #1 clk = 0;
      chip.\core.ts_q = 32'hx;
      #1 clk = 1;
    end
  endtask
  task both(input [2:0] pins, input integer count); begin host = pins; seen = pins; cycles(count); end endtask

  initial begin
    if (!$value$plusargs("questions=%s", file)) $finish;
    if (!$value$plusargs("early=%d", early)) early = 330;
    if (!$value$plusargs("late=%d", late)) late = 346;
    if (!$value$plusargs("look=%d", look)) look = early;
    if (!$value$plusargs("last=%d", last)) last = look;
    if (!$value$plusargs("limit=%d", limit)) limit = 70_000;
    frame = $test$plusargs("frame");
    f = $fopen(file, "r");
    while ($fscanf(f, "%s %s %h\n", name, ms, image) == 3) for (at = look; at <= last; at = at + 1) begin
      fresh = 1; rst_n = 0; both(4, 4);
      for (m = 0; m < 1024; m = m + 1) chip.\dp.g_buf.g_mem.sram .mem[m] = image[32 * (1023 - m) +: 32];
      chip.\dp.g_buf.g_mem.sram .dout = 32'hx;
      rst_n = 1; fresh = 0; cycles(4000); both(0, 8);  // a flash needs some time with a supply. On a board it takes much longer until the image is there
      for (m = 47; m >= 0; m = m - 1) begin both({1'b0, go[m], 1'b0}, 4); both({1'b0, go[m], 1'b1}, 4); end
      both(0, 1);                                      // GO is written on this clock edge, the fifth one after SCK has gone high for the last bit
      for (n = 1; n < limit && chip.\dp.g_buf.run === 1'b1; n = n + 1) begin
        m = n - at;
        if (n < early) seen = 0;
        else if (n < late || m >= 0 && !frame) seen = 3'bx;
        else if (m < 0) seen = 4;
        else if (m < 9) seen = 0;
        else begin                                     // text_host.v: 800 clock cycles for the two characters of a byte, and then its eight bits in 64
          m = m - (m < 801 ? 9 : 1);
          seen = {1'b0, ask[47 - 8 * (m / 800) - (m % 800 < 64 ? m % 800 / 8 : 7)], m % 800 < 64 && m % 8 >= 3 && m % 8 < 7};
        end
        cycles(1);
      end
      if (chip.\dp.g_buf.run === 1'b0 && ^chip.\dp.g_buf.trace_q !== 1'bx) $display("%0s %h %0d", name, chip.\dp.g_buf.trace_q , n - 1);
      else $display("%0s unknown %0d", name, n - 1);
      $fflush;
    end
    $finish(0);
  end
endmodule
