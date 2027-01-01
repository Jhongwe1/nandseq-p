/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * BUF's memory on an FPGA: block RAM behind the names and the pins of the two IHP macros that nandseq_dp.v
 * can use, so that the chip's RTL stays as it is.
 *
 * nandseq_dp.v writes whole words (A_BM is all ones), never reads and writes on one edge (its wen_q and ren_q
 * come from one bit and its inverse) and leaves the macro's self-test port alone. For that use this memory and IHP's
 * model (test/sram_model) do the same on every edge: fpga/sram_equal.sby proves it. In simulation a use that they
 * would answer differently stops the run.
 */

`default_nettype none

module fpga_block_ram #(
    parameter integer AW = 10
) (
    input  wire          clk,
    input  wire          men,
    input  wire          wen,
    input  wire          ren,
    input  wire [AW-1:0] addr,
    input  wire [31:0]   din,
    output reg  [31:0]   dout        // keeps the last word that was read
);
`ifdef RAM_BY_BYTE
  // The same in four pieces, each with eight bits. Yosys puts a word of 32 bits into the 36 of a Xilinx block RAM, and three of them go to
  // the ninth bits of its bytes. See boards/acorn.mk for why that does not do
  genvar i;
  generate
    for (i = 0; i < 4; i = i + 1) begin : g_byte
      reg [7:0] mem [0:(1 << AW) - 1];
      always @(posedge clk)
        if (men) begin
          if (wen)      mem[addr]      <= din[8*i +: 8];
          else if (ren) dout[8*i +: 8] <= mem[addr];
        end
    end
  endgenerate
`else
  reg [31:0] mem [0:(1 << AW) - 1];
  always @(posedge clk)
    if (men) begin
      if (wen)      mem[addr] <= din;
      else if (ren) dout      <= mem[addr];
    end
`endif
endmodule

module RM_IHPSG13_1P_1024x32_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [9:0]  A_ADDR,
    input  wire [31:0] A_DIN,
    input  wire        A_DLY,
    output wire [31:0] A_DOUT,
    input  wire [31:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [9:0]  A_BIST_ADDR,
    input  wire [31:0] A_BIST_DIN,
    input  wire [31:0] A_BIST_BM
);
  fpga_block_ram #(.AW(10)) ram (
      .clk(A_CLK), .men(A_MEN), .wen(A_WEN), .ren(A_REN), .addr(A_ADDR), .din(A_DIN), .dout(A_DOUT)
  );
`ifdef SIM
  always @(posedge A_CLK)
    if (A_BIST_EN || (A_MEN && A_WEN && (A_REN || A_BM != 32'hFFFFFFFF))) begin
      $display("%m: block RAM does not do what the macro does here, time %0t", $time);
      $fatal;
    end
`endif
  wire _unused = &{A_DLY, A_BM, A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN, A_BIST_ADDR, A_BIST_DIN,
                   A_BIST_BM, 1'b0};
endmodule

module RM_IHPSG13_1P_512x32_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [8:0]  A_ADDR,
    input  wire [31:0] A_DIN,
    input  wire        A_DLY,
    output wire [31:0] A_DOUT,
    input  wire [31:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [8:0]  A_BIST_ADDR,
    input  wire [31:0] A_BIST_DIN,
    input  wire [31:0] A_BIST_BM
);
  fpga_block_ram #(.AW(9)) ram (
      .clk(A_CLK), .men(A_MEN), .wen(A_WEN), .ren(A_REN), .addr(A_ADDR), .din(A_DIN), .dout(A_DOUT)
  );
`ifdef SIM
  always @(posedge A_CLK)
    if (A_BIST_EN || (A_MEN && A_WEN && (A_REN || A_BM != 32'hFFFFFFFF))) begin
      $display("%m: block RAM does not do what the macro does here, time %0t", $time);
      $fatal;
    end
`endif
  wire _unused = &{A_DLY, A_BM, A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN, A_BIST_ADDR, A_BIST_DIN,
                   A_BIST_BM, 1'b0};
endmodule
