/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * Synchronous FIFO, 4 entries of W bits. A push and a pop on the same edge
 * are both accepted, so a full FIFO takes a push when it is also popped.
 * The core decides what a dropped push or an empty pop means (TXOVER,
 * RXUNDER); this module only reports `full` and `empty`.
 */

`default_nettype none

module nandseq_fifo #(
    parameter integer W = 32
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         clear,
    input  wire         push,
    input  wire [W-1:0] wdata,
    input  wire         pop,
    output wire [W-1:0] rdata,     // the head, valid when not empty
    output wire         empty,
    output wire         full,
    output wire [2:0]   level,
    output wire [1:0]   rd_ptr,    // for the differential test's state dump
    output wire [4*W-1:0] storage
);

  reg [W-1:0] mem0, mem1, mem2, mem3;
  reg [1:0]   rd_q, wr_q;
  reg [2:0]   level_q;

  assign rdata   = (rd_q == 2'd0) ? mem0 : (rd_q == 2'd1) ? mem1 : (rd_q == 2'd2) ? mem2 : mem3;
  assign empty   = (level_q == 3'd0);
  assign full    = (level_q == 3'd4);
  assign level   = level_q;
  assign rd_ptr  = rd_q;
  assign storage = {mem3, mem2, mem1, mem0};

  wire do_pop  = pop && !empty;
  wire do_push = push && (!full || do_pop);

  // rst_n is asynchronous (project.v); clear is synchronous and sets the same values
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      {rd_q, wr_q, level_q}    <= 7'd0;
      {mem3, mem2, mem1, mem0} <= {4 * W{1'b0}};
    end else if (clear) begin
      {rd_q, wr_q, level_q}    <= 7'd0;
      {mem3, mem2, mem1, mem0} <= {4 * W{1'b0}};
    end else begin
      if (do_push) begin
        case (wr_q)
          2'd0: mem0 <= wdata;
          2'd1: mem1 <= wdata;
          2'd2: mem2 <= wdata;
          default: mem3 <= wdata;
        endcase
        wr_q <= wr_q + 2'd1;
      end
      if (do_pop) rd_q <= rd_q + 2'd1;
      level_q <= level_q + {2'd0, do_push} - {2'd0, do_pop};
    end
  end

`ifdef FORMAL
  // formal/fifo.sby proves these for every input sequence (k-induction); formal/README.md says why.
  reg f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @(*) if (!f_past_valid) assume(!rst_n);

  always @(*) begin
    if (f_past_valid) begin
      assert(level_q <= 3'd4);
      assert(wr_q == rd_q + level_q[1:0]);      // the pointers and the level agree
    end
  end

  // every push is stored unless the FIFO is full and nothing leaves on the same edge
  // (rst_n now as well: the reset is asynchronous, so a low rst_n clears level_q at once)
  always @(posedge clk) begin
    if (f_past_valid && rst_n && $past(rst_n) && !$past(clear))
      assert(level_q == $past(level_q) + ($past(push) && (!$past(full) || ($past(pop) && !$past(empty))))
                                       - ($past(pop) && !$past(empty)));
  end

`ifdef FORMAL_FIFO
  // the proof is not vacuous: these states are reachable (checked when the FIFO is the top)
  always @(*) if (f_past_valid && rst_n) cover(full && push && pop);
  always @(*) if (f_past_valid && rst_n) cover(full && push && !pop);
`endif
`endif

endmodule
