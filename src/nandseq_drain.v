/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P DRAIN and CHECK (v2): COUNT words out of one lane's RX FIFO, then, with FLAG_EN, an IRQ flag. With each
 * word it does what DRAIN_CTRL asks for: STORE puts it into BUF at PTR; CHECK compares it with the word in
 * BUF at PTR, or with the generator's (GEN; seed DRAIN_DATA, see nandseq_feed.v), or with the inverse of
 * either (INV: seed 0 with INV is an erased page). With neither the word is dropped. With both, CHECK reads
 * the expected word before STORE overwrites it.
 *
 * CHECK counts wrong bits in two sums, as a flash fails in two ways: bits that should be 0 and read 1, and
 * bits that should be 1 and read 0. A sum stays at 65535 when it gets there. It also keeps which bits of a
 * byte (DQ lines) were ever wrong, and where the first wrong byte was.
 *
 * A write to DRAIN_DATA or DRAIN_AREA stops a transfer that is still in work, without its flag; the write to
 * DRAIN_CTRL starts the next.
 *
 * The word stays in the FIFO until all of that is done; only then DRAIN pops it, the way the host does.
 * When a word is there and nobody else wants the SRAM or the bus, a word takes 3 clock cycles, one more
 * with STORE, 3 more with CHECK, 2 more if CHECK reads BUF, and 8 more with SNIFF.
 */

`default_nettype none

module nandseq_drain (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        wr_data,       // DRAIN_DATA: the seed
    input  wire        wr_area,       // DRAIN_AREA: 9:0 PTR, 31:16 COUNT
    input  wire        wr_ctrl,       // DRAIN_CTRL: 1:0 LANE, 4 GEN, 5 SNIFF, 6 STORE, 7 CHECK, 10:8 FLAG,
                                      // 11 FLAG_EN, 12 INV, 13 CLEAR (CHECK starts from nothing); starts
    input  wire        wr_check,      // CHECK_COUNT: any write is a CLEAR
    input  wire [31:0] wdata,
    input  wire        stop,
    output wire        busy,
    output wire [9:0]  ptr,           // of the word in work, and how many are left with it
    output wire [15:0] count,
    output wire [31:0] check_count,   // 15:0 bits that read 1 for a 0, 31:16 bits that read 0 for a 1
    output wire [31:0] check_first,   // 7:0 DQ lines ever wrong; the first wrong byte: 9:8 which byte of its
                                      // word, 31:16 COUNT when it came
    output wire        errors,

    // the lane's RX FIFO: rx_word is its oldest word when rx_some is 1
    output wire [1:0]  lane,
    input  wire        rx_some,
    input  wire [31:0] rx_word,
    output wire        pop,
    input  wire        pop_ok,

    // BUF: an access is taken on an edge where m_ok is 1; m_valid, two edges later, marks a read's word.
    // What is written is rx_word
    output wire        m_req,
    output wire        m_we,
    input  wire        m_ok,
    input  wire        m_valid,
    input  wire [31:0] m_rdata,

    // nandseq_core's bus: IRQ_FORCE, to set the flag
    output wire        b_req,
    output wire [2:0]  b_flag,
    input  wire        b_ok,

    // SNIFF: takes rx_word while n_req is 1, until n_done
    output wire        n_req,
    input  wire        n_done
);

  localparam [2:0] D_IDLE = 3'd0, D_NEXT = 3'd1, D_REF = 3'd2, D_WORD = 3'd3, D_SNIFF = 3'd4, D_STORE = 3'd5,
                   D_POP = 3'd6, D_FLAG = 3'd7;

  reg [2:0]  st_q;
  reg [9:0]  ptr_q;
  reg [15:0] count_q;
  reg [31:0] ref_q;                   // the expected word
  reg [1:0]  byte_q;                  // CHECK compares one byte on an edge
  reg [1:0]  lane_q;
  reg        gen_q, sniff_q, store_q, check_q, inv_q, flag_en_q;
  reg [2:0]  flag_q;
  reg [15:0] up_q, down_q, first_q;
  reg [1:0]  first_byte_q;
  reg [7:0]  dq_q;

  wire [31:0] g1  = ref_q ^ (ref_q << 13);
  wire [31:0] g2  = g1 ^ (g1 >> 17);
  wire [31:0] gen = g2 ^ (g2 << 5);
  wire        none = count_q == 16'd0;

  // ------------------------------------------------- CHECK
  wire [7:0]  got  = rx_word[{byte_q, 3'd0} +: 8];
  wire [7:0]  want = ref_q[{byte_q, 3'd0} +: 8] ^ {8{inv_q}};
  wire [7:0]  up   = got & ~want;
  wire [7:0]  down = want & ~got;

  function automatic [15:0] add_ones(input [15:0] sum, input [7:0] bits);
    reg [16:0] s;
    begin
      s = {1'b0, sum} + {13'd0, {3'd0, bits[0]} + {3'd0, bits[1]} + {3'd0, bits[2]} + {3'd0, bits[3]}
                              + {3'd0, bits[4]} + {3'd0, bits[5]} + {3'd0, bits[6]} + {3'd0, bits[7]}};
      add_ones = s[16] ? 16'hFFFF : s[15:0];
    end
  endfunction

  assign busy        = st_q != D_IDLE;
  assign ptr         = ptr_q;
  assign count       = count_q;
  assign errors      = dq_q != 8'd0;
  assign check_count = {down_q, up_q};
  assign check_first = {first_q, 6'd0, first_byte_q, dq_q};
  assign lane        = lane_q;
  assign pop         = st_q == D_POP;
  assign m_we        = st_q == D_STORE;
  assign m_req       = (st_q == D_NEXT && !none && check_q && !gen_q && !wr_ctrl) || st_q == D_STORE;
  assign b_req       = st_q == D_FLAG;
  assign b_flag      = flag_q;
  assign n_req       = st_q == D_SNIFF;

  always @(posedge clk or negedge rst_n) begin          // rst_n is asynchronous (project.v)
    if (!rst_n) begin
      st_q         <= D_IDLE;
      ptr_q        <= 10'd0;
      count_q      <= 16'd0;
      ref_q        <= 32'd0;
      byte_q       <= 2'd0;
      lane_q       <= 2'd0;
      gen_q        <= 1'b0;
      sniff_q      <= 1'b0;
      store_q      <= 1'b0;
      check_q      <= 1'b0;
      inv_q        <= 1'b0;
      flag_q       <= 3'd0;
      flag_en_q    <= 1'b0;
      up_q         <= 16'd0;
      down_q       <= 16'd0;
      first_q      <= 16'd0;
      first_byte_q <= 2'd0;
      dq_q         <= 8'd0;
    end else begin
      case (st_q)
        D_NEXT:                                         // a pop has reached the FIFO when this state ends
          if (none)                   st_q <= flag_en_q ? D_FLAG : D_IDLE;
          else if (!check_q || gen_q) st_q <= D_WORD;
          else if (m_ok)              st_q <= D_REF;
        D_REF: if (m_valid) begin
          ref_q <= m_rdata;
          st_q  <= D_WORD;
        end
        D_WORD: if (rx_some) begin
          if (check_q) begin
            byte_q <= byte_q + 2'd1;
            up_q   <= add_ones(up_q, up);
            down_q <= add_ones(down_q, down);
            dq_q   <= dq_q | up | down;
            if (!errors && (up | down) != 8'd0) {first_q, first_byte_q} <= {count_q, byte_q};
          end
          if (!check_q || byte_q == 2'd3) st_q <= sniff_q ? D_SNIFF : store_q ? D_STORE : D_POP;
        end
        D_SNIFF: if (n_done) st_q <= store_q ? D_STORE : D_POP;
        D_STORE: if (m_ok) st_q <= D_POP;
        D_POP: if (pop_ok) begin
          ptr_q   <= ptr_q + 10'd1;
          count_q <= count_q - 16'd1;
          if (gen_q) ref_q <= gen;
          st_q    <= D_NEXT;
        end
        D_FLAG: if (b_ok) st_q <= D_IDLE;
        default: ;
      endcase
      if (wr_data) ref_q <= wdata;
      if (wr_area) begin
        ptr_q   <= wdata[9:0];
        count_q <= wdata[31:16];
      end
      if (wr_ctrl) begin
        inv_q                              <= wdata[12];
        {flag_en_q, flag_q}                <= wdata[11:8];
        {check_q, store_q, sniff_q, gen_q} <= wdata[7:4];
        lane_q                             <= wdata[1:0];
        byte_q                             <= 2'd0;
        st_q                               <= D_NEXT;
      end
      if (wr_check || (wr_ctrl && wdata[13])) begin
        up_q         <= 16'd0;
        down_q       <= 16'd0;
        first_q      <= 16'd0;
        first_byte_q <= 2'd0;
        dq_q         <= 8'd0;
      end
      if (stop || wr_data || wr_area) st_q <= D_IDLE;
    end
  end

endmodule
