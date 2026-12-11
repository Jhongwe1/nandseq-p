/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P lane, spike version (ISA v0 subset: JMP, OUT, PULL, SET).
 *
 * A lane is a tiny deterministic core. Every instruction takes exactly
 * 1 + delay lane ticks, except a blocking PULL, which waits on an empty
 * TX FIFO and only then starts its delay. One lane tick happens every
 * `clkdiv` clock cycles (0 and 1 both mean every cycle). Because nothing
 * else changes timing, a Python model (sw/nandseq/iss.py) can predict the
 * pins cycle by cycle, and the tests compare the two.
 *
 * Encoding (16 bits): [15:13] opcode, [12:8] delay, [7:0] operands.
 *   JMP  000 ddddd ccc aaaaa   c: 0 always, 1 !X, 2 X--, 3 !Y, 4 Y--,
 *                              5 X!=Y, 6 PIN, 7 !OSRE; a: target in window
 *   OUT  011 ddddd sss nnnnn   s: 0 PINS, 1 X, 2 Y, 3 NULL; n: bits, 0 = 16
 *   PULL 100 ddddd 1 f b 00000 f: only if the OSR is empty; b: block
 *   SET  111 ddddd sss vvvvv   s: 0 PINS, 1 X, 2 Y; v: 5-bit value
 * Other opcodes and destinations are not in the spike: they act as a
 * NOP that still takes 1 + delay ticks, and raise `illegal` so a test can
 * notice them.
 */

`default_nettype none

module nandseq_lane (
    input  wire        clk,
    input  wire        rst_n,

    // Control, written by the host
    input  wire        enable,      // the lane runs while this is 1
    input  wire        restart,     // 1-cycle pulse: back to the reset state
    input  wire [15:0] clkdiv,      // clock cycles per lane tick
    input  wire [2:0]  out_base,    // first pin written by OUT PINS
    input  wire [3:0]  out_count,   // pins written by OUT PINS, 0 to 8
    input  wire [2:0]  set_base,    // first pin written by SET PINS
    input  wire [2:0]  set_count,   // pins written by SET PINS, 0 to 5
    input  wire [2:0]  jmp_pin,     // input pin tested by JMP PIN

    // Instruction fetch: the memory answers in the same cycle
    output wire [4:0]  pc,
    input  wire [15:0] instr,

    // TX FIFO, host to lane
    input  wire        txf_empty,
    input  wire [15:0] txf_data,
    output wire        txf_pop,

    // Pins
    input  wire [7:0]  pins_in,
    output reg  [7:0]  pins_out,

    // Status
    output wire        stalled,     // a blocking PULL is waiting for data
    output reg         illegal      // sticky: an instruction outside the spike subset ran
);

  localparam [2:0] OP_JMP = 3'b000, OP_OUT = 3'b011, OP_PULL = 3'b100, OP_SET = 3'b111;

  // ---------------------------------------------------------------- state
  reg [4:0]  pc_q;
  reg [15:0] x_q, y_q, osr_q;
  reg [4:0]  osr_count_q;   // bits shifted out of the OSR since the last PULL; 16 = empty
  reg [4:0]  delay_q;       // delay ticks still to wait before the next fetch
  reg [15:0] div_q;         // clock divider counter

  assign pc = pc_q;

  // ------------------------------------------------------------ lane tick
  // tick is 1 on the cycles where the lane advances.
  wire div_bypass = (clkdiv[15:1] == 15'd0);          // clkdiv 0 or 1
  wire div_wrap   = (div_q == clkdiv - 16'd1);
  wire tick       = enable && (div_bypass || div_wrap);

  // --------------------------------------------------------------- decode
  wire [2:0] op       = instr[15:13];
  wire [4:0] delay    = instr[12:8];
  wire [2:0] sel      = instr[7:5];    // JMP condition, OUT or SET destination
  wire [4:0] low5     = instr[4:0];    // JMP target, OUT bit count, SET value
  wire       is_pull  = instr[7];      // PUSH/PULL class: 1 = PULL
  wire       if_empty = instr[6];
  wire       blocking = instr[5];

  wire       osr_empty = (osr_count_q >= 5'd16);
  wire       executing = tick && (delay_q == 5'd0);    // an instruction runs this cycle

  // A PULL that must take data but finds the FIFO empty.
  wire pull_takes = (op == OP_PULL) && is_pull && !(if_empty && !osr_empty);
  wire pull_waits = pull_takes && txf_empty && blocking;

  assign stalled = enable && (delay_q == 5'd0) && pull_waits;
  assign txf_pop = executing && pull_takes && !txf_empty;

  // JMP condition
  reg cond;
  always @(*) begin
    case (sel)
      3'd0:    cond = 1'b1;
      3'd1:    cond = (x_q == 16'd0);
      3'd2:    cond = (x_q != 16'd0);
      3'd3:    cond = (y_q == 16'd0);
      3'd4:    cond = (y_q != 16'd0);
      3'd5:    cond = (x_q != y_q);
      3'd6:    cond = pins_in[jmp_pin];
      default: cond = !osr_empty;
    endcase
  end

  // OUT: take n bits from the bottom of the OSR (shift right, LSB first).
  wire [4:0]  out_n    = (low5 == 5'd0 || low5 > 5'd16) ? 5'd16 : low5;
  wire [15:0] out_mask = (out_n == 5'd16) ? 16'hFFFF : ((16'd1 << out_n) - 16'd1);
  wire [15:0] out_val  = osr_q & out_mask;
  wire [15:0] osr_shr  = (out_n == 5'd16) ? 16'd0 : (osr_q >> out_n);
  wire [5:0]  osr_cnt_sum = {1'b0, osr_count_q} + {1'b0, out_n};

  // Write `count` pins starting at `base` (wrapping at 8) with the bottom
  // bits of `val`. Pins outside the range keep their value.
  function automatic [7:0] write_pins(input [7:0] old, input [2:0] base,
                                      input [3:0] count, input [15:0] val);
    integer i;
    reg [2:0] p;
    begin
      write_pins = old;
      for (i = 0; i < 8; i = i + 1) begin
        p = base + i[2:0];
        if (i < count) write_pins[p] = val[i];
      end
    end
  endfunction

  // ---------------------------------------------------------------- update
  always @(posedge clk) begin
    if (!rst_n || restart) begin
      pc_q        <= 5'd0;
      x_q         <= 16'd0;
      y_q         <= 16'd0;
      osr_q       <= 16'd0;
      osr_count_q <= 5'd16;     // the OSR starts empty
      delay_q     <= 5'd0;
      div_q       <= 16'd0;
      pins_out    <= 8'd0;
      illegal     <= 1'b0;
    end else if (enable) begin
      div_q <= (div_bypass || div_wrap) ? 16'd0 : div_q + 16'd1;

      if (tick && delay_q != 5'd0) begin
        delay_q <= delay_q - 5'd1;
      end else if (executing && !pull_waits) begin
        // Every instruction that runs: next PC by default, then its delay.
        pc_q    <= pc_q + 5'd1;
        delay_q <= delay;

        case (op)
          OP_JMP: begin
            if (cond) pc_q <= low5;
            if (sel == 3'd2) x_q <= x_q - 16'd1;   // X-- decrements whether or not it jumps
            if (sel == 3'd4) y_q <= y_q - 16'd1;
          end

          OP_OUT: begin
            osr_q       <= osr_shr;
            osr_count_q <= (osr_cnt_sum > 6'd16) ? 5'd16 : osr_cnt_sum[4:0];
            case (sel)
              3'd0:    pins_out <= write_pins(pins_out, out_base, out_count, out_val);
              3'd1:    x_q <= out_val;
              3'd2:    y_q <= out_val;
              3'd3:    ;                              // NULL: discard
              default: illegal <= 1'b1;
            endcase
          end

          OP_PULL: begin
            if (!is_pull) begin
              illegal <= 1'b1;                        // PUSH is not in the spike
            end else if (pull_takes) begin
              osr_count_q <= 5'd0;
              osr_q       <= txf_empty ? x_q : txf_data;   // non-blocking PULL on empty copies X
            end
          end

          OP_SET: begin
            case (sel)
              3'd0:    pins_out <= write_pins(pins_out, set_base, {1'b0, set_count}, {11'd0, low5});
              3'd1:    x_q <= {11'd0, low5};
              3'd2:    y_q <= {11'd0, low5};
              default: illegal <= 1'b1;
            endcase
          end

          default: illegal <= 1'b1;                   // not in the spike: NOP (1 + delay ticks)
        endcase
      end
    end
  end

endmodule
