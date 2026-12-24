/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P SNIFF (v2 draft): a CRC of the words that FEED sends or DRAIN takes, for any polynomial of up to
 * 32 bits. The unit's name is that of RP2040's DMA, which does the same job.
 *
 * The register shifts left. A CRC of W bits lies in its top W bits, and so do its polynomial (without the
 * leading 1) and its start value. For a reflected CRC, LSB_FIRST takes the bits of each byte from the lowest
 * on; SNIFF_DATA then holds the usual value with its bits in reverse order.
 *
 * One word takes 8 clock cycles, 4 bits on each. A word is taken whole; if both units ask, DRAIN goes first.
 */

`default_nettype none

module nandseq_sniff (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        wr_ctrl,       // SNIFF_CTRL: 0 LSB_FIRST, 1 HIGH_FIRST: the byte in 31:24 goes first
    input  wire        wr_poly,       // SNIFF_POLY
    input  wire        wr_data,       // SNIFF_DATA: the start value
    input  wire [31:0] wdata,
    output wire [31:0] data,

    input  wire        f_req,         // FEED's word, held until f_done
    input  wire [31:0] f_word,
    output wire        f_done,
    input  wire        d_req,         // DRAIN's word, held until d_done
    input  wire [31:0] d_word,
    output wire        d_done
);

  reg [31:0] poly_q, crc_q;
  reg        lsb_first_q, high_first_q;
  reg [2:0]  n_q;                     // which 4 bits of the word
  reg        drain_q;                 // whose word it is, after the first 4 bits

  wire       drain  = (n_q == 3'd0) ? d_req : drain_q;
  wire       go     = drain ? d_req : f_req;
  wire [2:0] at     = {n_q[2:1] ^ {2{high_first_q}}, n_q[0] ^ !lsb_first_q};
  wire [3:0] f_bits = f_word[{at, 2'd0} +: 4];
  wire [3:0] d_bits = d_word[{at, 2'd0} +: 4];
  wire [3:0] bits   = drain ? d_bits : f_bits;
  wire [3:0] first  = lsb_first_q ? {bits[0], bits[1], bits[2], bits[3]} : bits;     // first[3] goes in first

  function automatic [31:0] step(input [31:0] crc, input [31:0] poly, input [3:0] b);
    integer i;
    begin
      step = crc;
      for (i = 3; i >= 0; i = i - 1) step = {step[30:0], 1'b0} ^ ((step[31] ^ b[i]) ? poly : 32'd0);
    end
  endfunction

  assign data   = crc_q;
  assign f_done = !drain && n_q == 3'd7;
  assign d_done = drain && n_q == 3'd7;

  always @(posedge clk or negedge rst_n) begin          // rst_n is asynchronous (project.v)
    if (!rst_n) begin
      poly_q       <= 32'd0;
      crc_q        <= 32'd0;
      lsb_first_q  <= 1'b0;
      high_first_q <= 1'b0;
      n_q          <= 3'd0;
      drain_q      <= 1'b0;
    end else begin
      n_q     <= go ? n_q + 3'd1 : 3'd0;
      drain_q <= drain;
      if (go)      crc_q  <= step(crc_q, poly_q, first);
      if (wr_data) crc_q  <= wdata;
      if (wr_poly) poly_q <= wdata;
      if (wr_ctrl) {high_first_q, lsb_first_q} <= wdata[1:0];
    end
  end

endmodule
