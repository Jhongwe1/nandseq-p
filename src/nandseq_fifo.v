/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * Synchronous FIFO, 4 entries. A push and a pop in the same cycle are both
 * accepted. A push into a full FIFO is dropped and sets the sticky
 * `overflow` flag, which only a reset or `clear` lowers: a lost byte must be
 * visible to the host, never silent.
 */

`default_nettype none

module nandseq_fifo #(
    parameter integer W = 16
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         clear,
    input  wire         push,
    input  wire [W-1:0] wdata,
    input  wire         pop,
    output wire [W-1:0] rdata,
    output wire         empty,
    output wire         full,
    output wire [2:0]   level,
    output reg          overflow
);

  reg [W-1:0] mem [0:3];
  reg [1:0]   rd_q, wr_q;
  reg [2:0]   level_q;

  assign rdata = mem[rd_q];
  assign empty = (level_q == 3'd0);
  assign full  = (level_q == 3'd4);
  assign level = level_q;

  wire do_pop  = pop && !empty;
  wire do_push = push && (!full || do_pop);

  integer i;
  always @(posedge clk) begin
    if (!rst_n || clear) begin
      rd_q     <= 2'd0;
      wr_q     <= 2'd0;
      level_q  <= 3'd0;
      overflow <= 1'b0;
      for (i = 0; i < 4; i = i + 1) mem[i] <= {W{1'b0}};
    end else begin
      if (do_push) begin
        mem[wr_q] <= wdata;
        wr_q      <= wr_q + 2'd1;
      end
      if (do_pop) rd_q <= rd_q + 2'd1;
      if (push && !do_push) overflow <= 1'b1;
      level_q <= level_q + {2'd0, do_push} - {2'd0, do_pop};
    end
  end

endmodule
