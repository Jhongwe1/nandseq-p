/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * A NAND flash that loses its power, as logic for an FPGA: for a board on which nobody can solder a real one. It sits inside the FPGA, on the pins of the
 * chip, and gives the same answer as the model in C (cosim/onfi.c, cosim/array.c) on every clock cycle. It is a model, as that one is: what a power cut leaves
 * in its cells is an assumption (cosim/README.md, "What a power cut meets"), and not a measurement.
 *
 *   What it can do   reset (FFh), program a page (80h, 10h), read a page (00h, 30h), erase a block (60h, D0h), R/B#, and lose its power at any moment.
 *                    Everything else that one can ask of a NAND sets `wrong`, and so does every mistake on the bus that would change an answer
 *   A page           528 bytes, 32 pages to a block. A program or a read may begin at any byte, and end before the last
 *   How many         2^16 blocks, but it has room for KEEP of them: one for each block number modulo KEEP. A block that is written or erased takes the place of
 *                    the one that was there. Who then asks for that one, or for one with a lower number that had no place, gets `wrong`
 *
 * What is in a cell after a power cut: each bit that has to change has a moment of its own, somewhere in the time that the program or the erase takes. It has
 * changed if the power goes after that moment. The moment is a hash of the operation, the block, the page and the bit. An erase that is cut moves up to
 * 135,168 cells at once, so no cell is worked out when the power goes. The flash keeps what was written, and how far the operation had come. The
 * hashes are worked out when somebody reads, four on a clock cycle, just before the bytes go out.
 *
 * All times are in ns, those of onfi_config_default. They become clock cycles as in the model in C: what the chip's pins do comes at the clock edge, and
 * what the chip samples is what was there just before the edge.
 */

`default_nettype none

module fpga_nand #(
    parameter [63:0]  SEED   = 64'd0,      // another number is another flash: every cell gets another moment
    parameter integer KEEP_W = 3,          // KEEP is 2^KEEP_W
    parameter integer T_WB   = 110,        // from a command to R/B# low, and so to the time when the cells begin to move
    parameter integer T_R    = 10_000,
    parameter integer T_PROG = 50_000,
    parameter integer T_BERS = 100_000,
    parameter integer T_RST  = 5_000,
    parameter integer T_POR  = 2_000,      // from the supply to R/B# high
    parameter integer T_UP   = 50_000      // from the supply until it listens
) (
    input  wire       clk,                 // 40 MHz, as the chip
    input  wire       fresh,               // 1: it becomes another flash of the same kind, all of it erased, and has no supply
    input  wire       power,               // the supply
    input  wire       cle, ale, we_n, re_n, ce_n, wp_n,
    input  wire [7:0] dq, dq_en,           // what the chip drives
    output wire [7:0] q,                   // what the flash drives, while q_en is 1
    output wire       q_en,
    output wire       rb_n,
    output reg        wrong                // stays 1 until `fresh`
);
  localparam integer CLK = 25, PAGE = 528, PAGES_W = 5, BLOCK_W = 16;
  localparam integer TAG_W = BLOCK_W - KEEP_W, SLOT_W = KEEP_W + PAGES_W;      // a slot is the place of a page
  genvar i;

  // ------------------------------------------------- the pins one clock cycle ago. The difference is an edge
  reg        power_q, cle_q, ale_q, we_n_q, re_n_q, ce_n_q, wp_n_q;
  reg  [7:0] dq_q, dq_en_q;
  always @(posedge clk) begin
    power_q <= power && !fresh;
    {cle_q, ale_q, we_n_q, re_n_q, ce_n_q, wp_n_q, dq_q, dq_en_q} <= {cle, ale, we_n, re_n, ce_n, wp_n, dq, dq_en};
  end

  localparam [15:0] UP = (T_UP + CLK - 1) / CLK;
  reg  [15:0] up_q;                        // clock cycles since the supply is there, UP at most
  wire        off   = !power || !power_q;
  wire        hears = !off && up_q == UP;
  always @(posedge clk)
    if (!power || fresh) up_q <= 16'd0;
    else if (up_q != UP) up_q <= up_q + 1'b1;

  // WE# rises: the other pins count as they were just before
  wire       latch   = hears && we_n && !we_n_q && !ce_n_q;
  wire       command = latch && cle_q && !ale_q;
  wire       address = latch && ale_q && !cle_q;
  wire       data    = latch && !cle_q && !ale_q;
  wire       reset   = command && dq_q == 8'hFF;

  // ------------------------------------------------- what it is busy with, and for how long
  localparam [2:0] NOTHING = 3'd0, POWER_UP = 3'd1, RESET = 3'd2, READ = 3'd3, PROGRAM = 3'd4, ERASE = 3'd5;
  reg  [2:0]  op_q;
  reg  [15:0] age_q;                       // clock cycles since the command, or since the supply is there
  reg         low_q;                       // R/B#
  function integer ends_at(input [2:0] op);                                    // ns
    ends_at = op == POWER_UP ? T_POR : T_WB + (op == RESET ? T_RST : op == READ ? T_R : op == PROGRAM ? T_PROG : T_BERS);
  endfunction
  // The chip sees R/B# low with the first clock edge after T_WB, and for the last time with the last edge that is not behind the end. And what comes at the
  // first edge that is not before the end finds the operation done
  localparam integer FIRST = T_WB / CLK + 1;
  wire [15:0] next_age = age_q + 1'b1, seen_next = age_q + 2'd2;
  wire        ends  = op_q != NOTHING && next_age == (ends_at(op_q) + CLK - 1) / CLK;
  wire        stops = off || reset;        // in the middle of whatever it is
  assign rb_n = !off && (!low_q || reset);

  // How far a program or an erase has come, in parts of 2^24, rounded up: (age * CLK - T_WB) / T. A cell has changed if its moment is a smaller number. Nothing is
  // divided here: each clock cycle adds what one clock cycle is worth, and counts what is left over
  localparam integer PART = CLK << 24, PART_1 = (FIRST * CLK - T_WB) << 24;
  reg  [23:0] far_q;
  reg  [19:0] rest_q;
  wire        erases = op_q == ERASE;
  wire [19:0] whole  = erases ? T_BERS : T_PROG;
  wire [20:0] rest   = rest_q + (erases ? PART % T_BERS : PART % T_PROG);
  wire        carry  = rest >= {1'b0, whole};
  always @(posedge clk)
    if (next_age == FIRST) begin
      far_q  <= erases ? PART_1 / T_BERS : PART_1 / T_PROG;
      rest_q <= erases ? PART_1 % T_BERS : PART_1 % T_PROG;
    end else begin
      far_q  <= far_q + (erases ? PART / T_BERS : PART / T_PROG) + carry;
      rest_q <= carry ? rest - whole : rest;
    end
  wire        begun  = age_q >= FIRST;
  wire        writes = (op_q == PROGRAM || erases) && (ends || (stops && begun));                  // there is something to remember about the cells
  wire [24:0] far    = stops ? far_q + (rest_q != 20'd0) : 25'h100_0000;

  // ------------------------------------------------- commands and addresses
  localparam [1:0] IDLE = 2'd0, ADDRESS = 2'd1, DATA_IN = 2'd2, DATA_OUT = 2'd3;
  reg  [1:0]         phase_q;
  reg  [2:0]         first_q;              // the operation whose first command has come: READ, PROGRAM, ERASE or NOTHING
  reg  [2:0]         cycles_q;             // and how many address cycles
  reg                asleep_q;             // since the supply is there, nobody has sent a reset
  reg                opens_q;              // the address of a program is there
  reg  [15:0]        begin_q, column_q;    // the address, and where the next byte goes or comes from
  reg  [23:0]        row_q;
  wire [PAGES_W-1:0] page   = row_q[PAGES_W-1:0];
  wire [BLOCK_W-1:0] block  = row_q[PAGES_W +: BLOCK_W];
  wire               exists = row_q[23:PAGES_W+BLOCK_W] == 0;
  wire [KEEP_W-1:0]  place  = block[KEEP_W-1:0];
  wire [SLOT_W-1:0]  slot   = {place, page};
  wire               fits   = column_q < PAGE;
  wire               idle   = op_q == NOTHING && !asleep_q;
  wire               to_read    = command && idle && dq_q == 8'h30 && first_q == READ && cycles_q == 3'd5;
  wire               to_program = command && idle && dq_q == 8'h10 && first_q == PROGRAM && cycles_q == 3'd5;
  wire               to_erase   = command && idle && dq_q == 8'hD0 && first_q == ERASE && cycles_q == 3'd3;
  wire               reads      = to_read && exists;
  wire               begins     = reads || ((to_program || to_erase) && exists && wp_n_q);
  wire               read_begins, read_ends;

  always @(posedge clk) begin
    opens_q <= 1'b0;
    age_q   <= next_age;
    low_q   <= op_q != NOTHING && seen_next <= ends_at(op_q) / CLK && (op_q == POWER_UP || seen_next >= FIRST);
    if (ends) op_q <= NOTHING;
    if (address && phase_q == ADDRESS && cycles_q != 3'd5) begin
      {row_q, begin_q} <= {dq_q, row_q, begin_q[15:8]};
      cycles_q <= cycles_q + 1'b1;
      if (first_q == PROGRAM && cycles_q == 3'd4) {phase_q, opens_q} <= {DATA_IN, 1'b1};
    end
    if (opens_q || reads) column_q <= begin_q;
    else if ((data && phase_q == DATA_IN) || (read_ends && phase_q == DATA_OUT)) column_q <= column_q + 1'b1;
    if (command && idle) begin
      if (dq_q == 8'h00 || dq_q == 8'h80 || dq_q == 8'h60) begin
        phase_q  <= ADDRESS;
        first_q  <= dq_q == 8'h00 ? READ : dq_q == 8'h80 ? PROGRAM : ERASE;
        cycles_q <= 3'd0;
      end
      if (to_read || to_program || to_erase) {phase_q, first_q} <= {reads ? DATA_OUT : IDLE, NOTHING};
      if (begins) {op_q, age_q} <= {first_q, 16'd1};
    end
    if (reset) begin
      {phase_q, first_q, asleep_q} <= {IDLE, NOTHING, 1'b0};
      {op_q, age_q, low_q} <= {RESET, 16'd1, 1'b0};
    end
    if (off || fresh) begin
      {phase_q, first_q, asleep_q} <= {IDLE, NOTHING, 1'b1};
      {op_q, age_q, low_q} <= {POWER_UP, 16'd1, 1'b1};
    end
  end

  // ------------------------------------------------- what it remembers of a block
  // Pages are written in order, so one number tells which ones are. `harm` is how far an erase had come that was cut; of several the one that came furthest counts
  localparam integer KEEP = 1 << KEEP_W;
  reg  [KEEP-1:0]  used_q;
  reg  [KEEP-1:0]  gone_q;                 // a block with something in it had to leave this place
  (* ram_style = "registers" *) reg [TAG_W-1:0] tag_q  [0:KEEP-1];
  (* ram_style = "registers" *) reg [PAGES_W:0] next_q [0:KEEP-1];             // the page that comes next
  (* ram_style = "registers" *) reg [24:0]      harm_q [0:KEEP-1];
  (* ram_style = "registers" *) reg [TAG_W-1:0] high_q [0:KEEP-1];             // the highest one of those that had to leave
  reg              lost_q;                 // the block that is erased now may be one of them
  wire [TAG_W-1:0] tag   = block[BLOCK_W-1:KEEP_W], old = tag_q[place], high = high_q[place];
  wire [PAGES_W:0] next  = next_q[place];
  wire [24:0]      harm  = harm_q[place];
  wire             here  = used_q[place] && old == tag;
  wire             lost  = !here && gone_q[place] && tag <= high;
  wire             blank = !here || {1'b0, page} >= next;
  always @(posedge clk) begin
    if (exists && !here && (opens_q || (to_erase && wp_n_q))) begin
      used_q[place] <= 1'b1;
      tag_q[place]  <= tag;
      next_q[place] <= 0;
      harm_q[place] <= 25'd0;
      if (used_q[place] && (next != 0 || harm != 25'd0)) begin
        gone_q[place] <= 1'b1;
        if (!gone_q[place] || old > high) high_q[place] <= old;
      end
    end
    if (to_erase) lost_q <= lost;
    if (writes) begin
      if (!erases)          next_q[place] <= next + 1'b1;
      else if (!stops)      {next_q[place], harm_q[place]} <= 0;
      else if (far > harm)  harm_q[place] <= far;
    end
    if (fresh) {used_q, gone_q} <= 0;
  end

  // ------------------------------------------------- what it remembers of a page
  // How far its program had come, and which bytes of it were written. The others are FFh
  reg  [9:0]  end_q;
  wire [47:0] about, about_now = {3'd0, far, begin_q[9:0], end_q};
  wire        _unused = &{about[47:45], 1'b0};
  always @(posedge clk)
    if (opens_q)                         end_q <= begin_q[9:0];
    else if (data && phase_q == DATA_IN) end_q <= column_q[9:0] + 1'b1;
  generate
    for (i = 0; i < 6; i = i + 1) begin : pages
      fpga_nand_ram ram (.clk(clk), .we(writes && !erases), .wa({{11-SLOT_W{1'b0}}, slot}), .wd(about_now[8*i +: 8]),
                         .re(1'b1), .ra({{11-SLOT_W{1'b0}}, slot}), .rd(about[8*i +: 8]));
    end
  endgenerate

  // The bytes as the chip sent them. They go in while they come: until 10h the page counts as blank, whatever is in here
  localparam integer BYTES_W = SLOT_W + 10, RAMS = ((PAGE << SLOT_W) + 2047) / 2048;
  reg                put_q;
  reg  [7:0]         put_byte_q;
  reg  [BYTES_W-1:0] put_at_q, page_at_q;
  wire               get;
  wire [BYTES_W-1:0] get_at;
  wire [8*RAMS-1:0]  got;
  always @(posedge clk) begin
    page_at_q  <= slot * PAGE;
    put_q      <= data && phase_q == DATA_IN && fits;
    put_at_q   <= page_at_q + column_q[9:0];
    put_byte_q <= dq_q;
  end
  generate
    for (i = 0; i < RAMS; i = i + 1) begin : bytes
      fpga_nand_ram ram (.clk(clk), .we(put_q && put_at_q[BYTES_W-1:11] == i), .wa(put_at_q[10:0]), .wd(put_byte_q),
                         .re(get), .ra(get_at[10:0]), .rd(got[8*i +: 8]));
    end
  endgenerate

  // ------------------------------------------------- a page on its way out: the cells
  // Each byte takes four steps: the low four bits and the high ones, when would the program have changed them? And the same for the erase. A step is a clock
  // cycle, and nobody can read a byte in less than four (tRC is 100 ns). The first ones have all of T_R.
  // An answer is there twelve clock cycles after its step. That is three bytes: what comes out belongs to the third byte before the one that goes in
  reg                walks_q;
  reg  [1:0]         step_q;
  reg  [9:0]         in_q;                 // the byte that goes in
  reg  [1:0]         ahead_q;              // how many went in before it, 3 at most
  reg                blank_q;
  reg  [24:0]        far_read_q, harm_read_q;
  reg  [9:0]         begin_read_q, end_read_q;
  reg  [23:0]        row_read_q;
  reg  [BYTES_W-1:0] page_read_q;
  wire [9:0]         at    = in_q - 2'd3;                                      // the byte that comes out
  wire               comes = walks_q && ahead_q == 2'd3;
  wire [3:0]         moved;                // the moments of its four cells were before the end
  wire [1:0]         next_step = step_q + 1'b1;
  generate
    for (i = 0; i < 4; i = i + 1) begin : cells
      wire [1:0] bits = i;
      fpga_nand_moment #(.SEED(SEED)) m (.clk(clk), .on(walks_q), .erase(step_q[1]), .moved(moved[i]), .limit(next_step[1] ? harm_read_q : far_read_q),
                                         .which({5'd0, row_read_q[23:PAGES_W], 11'd0, row_read_q[PAGES_W-1:0], 11'd0, in_q, step_q[0], bits}));
    end
  endgenerate

  reg  [BYTES_W-12:0] got_from_q;
  reg  [7:0]          sent_q;              // the byte as the chip sent it
  reg  [11:0]         moved_q;             // the answers of the first three steps
  reg                 keep_q;
  reg  [9:0]          keep_at_q;
  reg  [7:0]          keep_byte_q;
  assign get    = comes && step_q == 2'd0;
  assign get_at = page_read_q + at;
  always @(posedge clk) begin
    got_from_q <= get_at[BYTES_W-1:11];
    if (step_q == 2'd1) sent_q <= at >= begin_read_q && at < end_read_q ? got[8*got_from_q +: 8] : 8'hFF;
    if (step_q != 2'd3) moved_q[4*step_q +: 4] <= moved;
    keep_q      <= comes && step_q == 2'd3;
    keep_at_q   <= at;
    keep_byte_q <= blank_q ? 8'hFF : sent_q | ~moved_q[7:0] | {moved, moved_q[11:8]};
    step_q      <= next_step;
    if (walks_q && step_q == 2'd3) begin
      in_q <= in_q + 1'b1;
      if (!comes) ahead_q <= ahead_q + 1'b1;
      if (comes && at == PAGE - 1) walks_q <= 1'b0;
    end
    if (reads) begin
      {walks_q, step_q, ahead_q, in_q} <= {begin_q < PAGE, 2'd0, 2'd0, begin_q[9:0]};
      {blank_q, harm_read_q, row_read_q, page_read_q} <= {blank, harm, row_q, page_at_q};
      {far_read_q, begin_read_q, end_read_q} <= about[44:0];
    end
    if (off || fresh) walks_q <= 1'b0;
  end

  // ------------------------------------------------- DQ
  // CE# and RE# are low: a read. Before the byte is ready, and for a while after the end of the read, there is a wrong one on DQ: that is for a chip which
  // samples too early or too late
  localparam [3:0] T_RHZ = 200 / CLK - 1, T_CHZ = 100 / CLK - 1;               // for how long, after the first clock cycle
  localparam [2:0] T_CEA = 100 / CLK;
  reg        reading_q;
  reg  [3:0] hold_q;
  reg  [2:0] chosen_q;                     // clock cycles since CE# is low, T_CEA at most
  reg  [7:0] byte_q;
  wire [7:0] coming;                       // the byte at column_q, already in the first clock cycle after the end of the read before
  fpga_nand_ram buffer (.clk(clk), .we(keep_q), .wa({1'b0, keep_at_q}), .wd(keep_byte_q),
                        .re(1'b1), .ra({1'b0, column_q[9:0] + {9'd0, read_ends}}), .rd(coming));
  wire       has     = phase_q == DATA_OUT && op_q == NOTHING && fits;
  wire       reading = hears && !ce_n && !re_n && (reading_q || ce_n_q || re_n_q);
  wire [7:0] now     = !read_begins ? byte_q : has ? coming : 8'h00;
  assign read_begins = reading && !reading_q;
  assign read_ends   = !reading && reading_q;
  assign q_en        = !off && (reading || reading_q || hold_q != 4'd0);
  assign q           = reading && reading_q && chosen_q == T_CEA ? now : now ^ 8'hA5;
  always @(posedge clk) begin
    reading_q <= reading;
    byte_q    <= now;
    if (read_ends && re_n)   hold_q <= T_RHZ;
    else if (hold_q != 4'd0) hold_q <= hold_q - 1'b1;
    if (ce_n && !ce_n_q && (read_ends || hold_q > T_CHZ)) hold_q <= T_CHZ;
    if (ce_n)                     chosen_q <= 3'd0;
    else if (chosen_q != T_CEA)   chosen_q <= chosen_q + 1'b1;
    if (off || fresh) {reading_q, hold_q} <= 5'd0;
  end

  // ------------------------------------------------- what it cannot do, and what nobody should
  wire known = dq_q == 8'h00 || dq_q == 8'h80 || dq_q == 8'h60 || to_read || to_program || to_erase;
  always @(posedge clk)
    if (fresh) wrong <= 1'b0;
    else if ((latch && (dq_en_q != 8'hFF || !re_n_q || (cle_q && ale_q)))
          || (command && !reset && (!idle || !known))
          || (address && (phase_q != ADDRESS || cycles_q == 3'd5))
          || ((to_read || to_program || to_erase) && !exists)
          || (data && (phase_q != DATA_IN || !fits || (exists && !blank)))     // not blank: its old bytes are gone now, and there may never be a 10h
          || (to_program && begins && ({1'b0, page} != next || harm != 25'd0))                     // ONFI: a page once after an erase, and in order
          || (read_begins && !has)
          || (exists && lost && (opens_q || to_read))
          || (lost_q && erases && writes && stops)
          || (q_en && dq_en != 8'h00))                                         // both drive DQ
      wrong <= 1'b1;
endmodule

// A block RAM of the FPGA, 2,048 bytes: one port writes, and one reads
module fpga_nand_ram (
    input  wire        clk,
    input  wire        we,
    input  wire [10:0] wa,
    input  wire [7:0]  wd,
    input  wire        re,
    input  wire [10:0] ra,
    output reg  [7:0]  rd
);
  (* ram_style = "block" *) reg [7:0] mem [0:2047];
  always @(posedge clk) begin
    if (we) mem[wa] <= wd;
    if (re) rd <= mem[ra];
  end
endmodule

// The moment of a cell, and whether it is before the limit: cell_when of cosim/array.c. That is splitmix64 of the seed and the operation, and once more of that and
// of the cell. Twelve clock cycles, and while `on` is 0 nothing moves. `limit` belongs to the cell that is through with the next clock edge
module fpga_nand_moment #(
    parameter [63:0] SEED = 64'd0
) (
    input  wire        clk,
    input  wire        on,
    input  wire        erase,
    input  wire [63:0] which,              // {block[23:0], page[15:0], bit[23:0]}
    input  wire [24:0] limit,
    output reg         moved
);
  localparam [63:0] GOLDEN = 64'h9E3779B97F4A7C15, C1 = 64'hBF58476D1CE4E5B9, C2 = 64'h94D049BB133111EB;
  function [63:0] splitmix(input [63:0] state);
    reg [63:0] z;
    begin
      z = state + GOLDEN;
      z = (z ^ z >> 30) * C1;
      z = (z ^ z >> 27) * C2;
      splitmix = z ^ z >> 31;
    end
  endfunction
  localparam [63:0] PROGRAM = splitmix(SEED), ERASE = splitmix(SEED + 64'd1);

  reg  [63:0] z_q;
  wire [63:0] a, b;
  fpga_nand_times #(.C(C1)) one (.clk(clk), .on(on), .x(z_q ^ z_q >> 30), .y(a));
  fpga_nand_times #(.C(C2)) two (.clk(clk), .on(on), .x(a ^ a >> 27), .y(b));
  always @(posedge clk)
    if (on) begin
      z_q   <= ((erase ? ERASE : PROGRAM) ^ which) + GOLDEN;
      moved <= {1'b0, b[63:40]} < limit;                       // the last step of splitmix64 leaves these bits as they are
    end
  wire _unused = &{b[39:0], 1'b0};
endmodule

// x times a constant, modulo 2^64, with adders only: a product for each hex digit of the constant, and then the sixteen are added in pairs. Five clock cycles
module fpga_nand_times #(
    parameter [63:0] C = 64'd1
) (
    input  wire        clk,
    input  wire        on,
    input  wire [63:0] x,
    output wire [63:0] y
);
  function [63:0] times(input [3:0] digit, input [63:0] v);
    case (digit)
      4'd0:  times = 64'd0;
      4'd1:  times = v;
      4'd2:  times = v << 1;
      4'd3:  times = v + (v << 1);
      4'd4:  times = v << 2;
      4'd5:  times = v + (v << 2);
      4'd6:  times = (v + (v << 1)) << 1;
      4'd7:  times = (v << 3) - v;
      4'd8:  times = v << 3;
      4'd9:  times = v + (v << 3);
      4'd10: times = (v + (v << 2)) << 1;
      4'd11: times = (v + (v << 1)) + (v << 3);
      4'd12: times = (v + (v << 1)) << 2;
      4'd13: times = (v << 4) - (v + (v << 1));
      4'd14: times = ((v << 3) - v) << 1;
      4'd15: times = (v << 4) - v;
    endcase
  endfunction
  // A tree: 31 to 16 are the products, each other one is the sum of two, and 1 is all of it
  genvar i;
  generate
    for (i = 31; i > 0; i = i - 1) begin : node
      reg [63:0] q;
      if (i >= 16) begin : digit
        always @(posedge clk) if (on) q <= times(C[4*(i-16) +: 4], x) << 4 * (i - 16);
      end else begin : pair
        always @(posedge clk) if (on) q <= node[2*i].q + node[2*i+1].q;
      end
    end
  endgenerate
  assign y = node[1].q;
endmodule
