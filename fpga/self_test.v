/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * After a reset the board tests the chip without anything connected: it types "An image" of docs/info.md into text_host.v,
 * as a person would, and looks at the two answers. The image adds 5 to a number, twice; so the host port, the registers,
 * BUF and the script unit have to work. What was typed is answered on the USB serial port, too, for whoever listens.
 */

`default_nettype none

module self_test #(
    parameter integer BUF_WORDS = 1024
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        quiet,          // text_host is done with the last character
    input  wire [31:0] answer,         // the last four bytes from MISO
    output reg         typed,
    output wire [7:0]  typed_char,
    output reg         done,
    output reg         good
);
  // line 1: how many words has BUF? line 2: the image. line 3: GO. line 4: the word that it counts up
  localparam integer N = 1 + 13 + 47 + 13 + 17;
  localparam [8*N-1:0] TEXT = {"\n", "07b000000000\n",
                               "0900005000140460000003000000000000000200000000\n",
                               "03b100010000\n", "0a00040000000000\n"};
  reg  [6:0] at_q;
  reg  [2:0] line_q;
  reg  [1:0] wait_q;                   // the character is on its way, and quiet does not know it yet
  assign typed_char = TEXT[8*(N[6:0] - 7'd1 - at_q) +: 8];
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      at_q   <= 7'd0;
      line_q <= 3'd0;
      wait_q <= 2'd3;
      typed  <= 1'b0;
      done   <= 1'b0;
      good   <= 1'b1;
    end else begin
      typed <= 1'b0;
      if (typed) begin
        at_q   <= at_q + 1'b1;
        wait_q <= 2'd3;
        if (typed_char == "\n") line_q <= line_q + 1'b1;
      end else if (wait_q != 2'd0) begin
        wait_q <= wait_q - 1'b1;
      end else if (quiet && !done) begin
        if (at_q == N[6:0]) done <= 1'b1;
        else                typed <= 1'b1;
        if (line_q == 3'd2 && answer != BUF_WORDS && at_q == 7'd14) good <= 1'b0;
        if (at_q == N[6:0] && answer != 32'd10)                     good <= 1'b0;
      end
    end
  end
endmodule
