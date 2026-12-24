/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P FEED (v2 draft): COUNT words for one lane's TX FIFO, from BUF at PTR or from the generator,
 * then an IRQ flag. It pushes a word the way the host does, with a write to TXFn, and only when the FIFO
 * has room.
 *
 * The generator (GEN) is xorshift32: the word that goes out is its state, so the first one is the seed
 * (FEED_DATA), and the state then steps. A seed of 0 gives 0 for ever. DRAIN has the same generator, so
 * data of any length can be written and checked without lying in BUF.
 *
 * A write to FEED_DATA or FEED_AREA stops a transfer that is still in work, without its flag; the write to
 * FEED_CTRL starts the next.
 *
 * When the FIFO has room and nobody else wants the SRAM or the bus, a word takes 4 clock cycles from BUF
 * and 2 from the generator; SNIFF adds 8.
 */

`default_nettype none

module nandseq_feed (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        wr_data,       // FEED_DATA: the seed
    input  wire        wr_area,       // FEED_AREA: 9:0 PTR, 31:16 COUNT
    input  wire        wr_ctrl,       // FEED_CTRL: 1:0 LANE, 4 GEN, 5 SNIFF, 10:8 FLAG, 11 FLAG_EN; starts
    input  wire [31:0] wdata,
    input  wire        stop,
    output wire        busy,
    output wire [9:0]  ptr,           // of the word in work, and how many are left with it
    output wire [15:0] count,

    // BUF: a read is taken on an edge where m_ok is 1; m_valid, two edges later, marks its word
    output wire        m_req,
    input  wire        m_ok,
    input  wire        m_valid,
    input  wire [31:0] m_rdata,

    // nandseq_core's bus
    output wire        b_req,
    output wire [7:0]  b_addr,
    output wire [31:0] b_wdata,
    input  wire        b_ok,
    input  wire [3:0]  tx_full,       // a lane that does not exist reads as full

    // SNIFF: takes `word` while n_req is 1, until n_done
    output wire        n_req,
    output wire [31:0] word,
    input  wire        n_done
);

  localparam [7:0] REG_TXF0 = 8'd4, REG_IRQ_FORCE = 8'd13;
  localparam [2:0] F_IDLE = 3'd0, F_NEXT = 3'd1, F_DATA = 3'd2, F_PUSH = 3'd3, F_SNIFF = 3'd4, F_FLAG = 3'd5;

  reg [2:0]  st_q;
  reg [9:0]  ptr_q;
  reg [15:0] count_q;
  reg [31:0] word_q;
  reg [1:0]  lane_q;
  reg        gen_q, sniff_q, flag_en_q;
  reg [2:0]  flag_q;

  wire [31:0] g1  = word_q ^ (word_q << 13);
  wire [31:0] g2  = g1 ^ (g1 >> 17);
  wire [31:0] gen = g2 ^ (g2 << 5);
  wire        none = count_q == 16'd0;

  assign busy    = st_q != F_IDLE;
  assign ptr     = ptr_q;
  assign count   = count_q;
  assign word    = word_q;
  assign m_req   = st_q == F_NEXT && !none && !gen_q && !wr_ctrl;    // a new start: its own first word
  assign n_req   = st_q == F_SNIFF;
  assign b_req   = (st_q == F_PUSH && !tx_full[lane_q]) || st_q == F_FLAG;
  assign b_addr  = (st_q == F_FLAG) ? REG_IRQ_FORCE : REG_TXF0 + {6'd0, lane_q};
  assign b_wdata = (st_q == F_FLAG) ? {24'd0, 8'd1 << flag_q} : word_q;

  always @(posedge clk or negedge rst_n) begin          // rst_n is asynchronous (project.v)
    if (!rst_n) begin
      st_q      <= F_IDLE;
      ptr_q     <= 10'd0;
      count_q   <= 16'd0;
      word_q    <= 32'd0;
      lane_q    <= 2'd0;
      gen_q     <= 1'b0;
      sniff_q   <= 1'b0;
      flag_q    <= 3'd0;
      flag_en_q <= 1'b0;
    end else begin
      case (st_q)
        F_NEXT:
          if (none)       st_q <= flag_en_q ? F_FLAG : F_IDLE;
          else if (gen_q) st_q <= F_PUSH;
          else if (m_ok)  st_q <= F_DATA;
        F_DATA: if (m_valid) begin
          word_q <= m_rdata;
          st_q   <= F_PUSH;
        end
        F_PUSH: if (b_req && b_ok) begin                // the FIFO has it after two more edges: F_NEXT is one
          ptr_q   <= ptr_q + 10'd1;
          count_q <= count_q - 16'd1;
          if (gen_q && !sniff_q) word_q <= gen;
          st_q    <= sniff_q ? F_SNIFF : F_NEXT;
        end
        F_SNIFF: if (n_done) begin
          if (gen_q) word_q <= gen;
          st_q <= F_NEXT;
        end
        F_FLAG: if (b_ok) st_q <= F_IDLE;
        default: ;
      endcase
      if (wr_data) word_q <= wdata;
      if (wr_area) begin
        ptr_q   <= wdata[9:0];
        count_q <= wdata[31:16];
      end
      if (wr_ctrl) begin
        {flag_en_q, flag_q} <= wdata[11:8];
        {sniff_q, gen_q}    <= wdata[5:4];
        lane_q              <= wdata[1:0];
        st_q                <= F_NEXT;
      end
      if (stop || wr_data || wr_area) st_q <= F_IDLE;
    end
  end

endmodule
