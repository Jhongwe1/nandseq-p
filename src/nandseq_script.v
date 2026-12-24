/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P SCRIPT (v2 draft): it runs an experiment that lies in BUF, in place of the host. A script is a
 * list of 32-bit commands; each does what a host does with a register frame, or decides what comes next.
 *
 *   31:28  command                                 the other fields
 *   0      END    set the IRQ flags MASK and stop   17:10 MASK
 *   1      WRITE  the next N words go to registers  17:10 REG, 25:18 N, 26 PACK: two 16-bit values a word,
 *                 REG, REG + 1, ...                 the low half first, N counts values. 27 SAME: all to REG
 *   2      STORE  registers REG, REG + 1, ... of    17:10 REG, 25:18 N
 *                 the data plane go to BUF at RP, which moves on
 *   3      WAIT   until IRQ flag FLAG is set        12:10 FLAG, 13 CLEAR it then, 14 NONE: only the time.
 *                 The next word is the time limit in clock cycles, 0 for none. DP_STATUS keeps a time-out
 *   4      LOAD   the word at VAR goes to REG       9:0 VAR, 17:10 REG
 *   5      ADD    IMM to the word at VAR            9:0 VAR, 27:10 IMM, signed
 *   6      DJNZ   the word at VAR minus 1; go to    9:0 VAR, 19:10 TARGET
 *                 TARGET unless it is 0 now
 *   7      JUMP   to TARGET if COND                 19:10 TARGET, 2:0 COND: 0 always, 1 CHECK has seen an
 *                 error, 2 it has not, 3 a WAIT has timed out, 4 none has
 *   other  sets BAD in DP_STATUS and stops
 *
 * Every step takes a number of clock cycles that depends only on BUF and on the chip: SCRIPT shares the SRAM
 * and the bus with FEED and DRAIN, in a fixed order, and the host cannot get in its way (nandseq_dp.v).
 */

`default_nettype none

module nandseq_script (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        go,            // start at go_addr (ignored while it runs)
    input  wire [9:0]  go_addr,
    input  wire        stop,
    output wire        run,
    output wire [9:0]  pc,

    input  wire        rp_we,         // the host or the script sets RP
    input  wire [9:0]  rp_wdata,
    output wire [9:0]  rp,

    // BUF: a request is taken on an edge where m_ok is 1; m_valid, two edges later, marks a read's word
    output wire        m_req,
    output wire        m_we,
    output wire [9:0]  m_addr,
    output wire [31:0] m_wdata,
    input  wire        m_ok,
    input  wire        m_valid,
    input  wire [31:0] m_rdata,

    // nandseq_core's bus
    output wire        b_req,
    output wire [7:0]  b_addr,
    output wire [31:0] b_wdata,
    input  wire        b_ok,

    // the data plane's registers: r_data is register r_addr while r_sel is 1
    output wire        r_sel,
    output wire [7:0]  r_addr,
    input  wire [31:0] r_data,

    input  wire [7:0]  irq,
    input  wire        errors,        // CHECK has seen a wrong bit
    input  wire        timed_out,     // DP_STATUS
    output wire        set_timeout,
    output wire        set_bad
);

  localparam [3:0] OP_END = 4'd0, OP_WRITE = 4'd1, OP_STORE = 4'd2, OP_WAIT = 4'd3, OP_LOAD = 4'd4,
                   OP_ADD = 4'd5, OP_DJNZ = 4'd6, OP_JUMP = 4'd7;
  localparam [7:0] REG_IRQ = 8'd12, REG_IRQ_FORCE = 8'd13;

  localparam [3:0] S_IDLE = 4'd0, S_FETCH = 4'd1, S_IR = 4'd2, S_DO = 4'd3,      // a command
                   S_NEXT = 4'd4, S_WORD = 4'd5,                                 // the word after it
                   S_VAR = 4'd6, S_VAL = 4'd7, S_BACK = 4'd8,                    // a word it names
                   S_BUS = 4'd9, S_REG = 4'd10, S_PUT = 4'd11, S_WAIT = 4'd12, S_CLEAR = 4'd13,
                   S_REST = 4'd14;                                               // leaves BUF to the host
  reg [3:0]  st_q;
  reg [9:0]  pc_q, rp_q;
  reg [31:0] ir_q;                    // the command; REG counts up and N down in place
  reg [31:0] v_q;                     // the word at work: a value, or the time left
  reg        half_q;                  // PACK: the high half is next

  wire [3:0] op      = ir_q[31:28];
  wire [9:0] var_a   = ir_q[9:0];
  wire [9:0] target  = ir_q[19:10];
  wire [7:0] count   = ir_q[25:18];
  wire       pack    = ir_q[26] && op == OP_WRITE;
  wire       same    = ir_q[27] && op == OP_WRITE;
  wire       last    = count == 8'd1 || op == OP_LOAD;

  assign run = st_q != S_IDLE;
  assign pc  = pc_q;
  assign rp  = rp_q;

  // one adder: ADD's sum, DJNZ's and the time's minus one, and STORE's word as it is
  wire [31:0] addend = (op == OP_ADD) ? {{14{ir_q[27]}}, ir_q[27:10]} : (op == OP_STORE) ? 32'd0 : 32'hFFFFFFFF;
  wire [31:0] sum    = v_q + addend;
  wire        one    = v_q[31:1] == 31'd0 && v_q[0];
  wire        zero   = v_q == 32'd0;

  assign m_req   = st_q == S_FETCH || st_q == S_NEXT || st_q == S_VAR || st_q == S_BACK || st_q == S_PUT;
  assign m_we    = st_q == S_BACK || st_q == S_PUT;
  assign m_addr  = (st_q == S_FETCH || st_q == S_NEXT) ? pc_q : (st_q == S_PUT) ? rp_q : var_a;
  assign m_wdata = sum;

  assign b_req   = st_q == S_BUS || st_q == S_CLEAR || (st_q == S_DO && op == OP_END);
  assign b_addr  = (st_q == S_BUS) ? ir_q[17:10] : (st_q == S_CLEAR) ? REG_IRQ : REG_IRQ_FORCE;
  assign b_wdata = (st_q == S_CLEAR) ? {24'd0, 8'd1 << ir_q[12:10]}
                 : (st_q == S_DO)    ? {24'd0, ir_q[17:10]}
                 : pack              ? {16'd0, half_q ? v_q[31:16] : v_q[15:0]} : v_q;

  assign r_sel   = st_q == S_REG;
  assign r_addr  = ir_q[17:10];

  wire only_time = ir_q[14];
  wire hit       = !only_time && irq[ir_q[12:10]];
  wire time_up   = one || (only_time && zero);
  assign set_timeout = st_q == S_WAIT && !hit && one && !only_time;
  assign set_bad     = st_q == S_DO && op[3];

  reg cond;
  always @(*)
    case (ir_q[2:0])
      3'd0:    cond = 1'b1;
      3'd1:    cond = errors;
      3'd2:    cond = !errors;
      3'd3:    cond = timed_out;
      default: cond = !timed_out;
    endcase

  always @(posedge clk or negedge rst_n) begin          // rst_n is asynchronous (project.v)
    if (!rst_n) begin
      st_q   <= S_IDLE;
      pc_q   <= 10'd0;
      rp_q   <= 10'd0;
      ir_q   <= 32'd0;
      v_q    <= 32'd0;
      half_q <= 1'b0;
    end else begin
      if (rp_we) rp_q <= rp_wdata;
      case (st_q)
        S_IDLE: if (go) begin
          pc_q <= go_addr;
          st_q <= S_FETCH;
        end
        S_FETCH: if (m_ok) begin
          pc_q <= pc_q + 10'd1;
          st_q <= S_IR;
        end
        S_IR: if (m_valid) begin
          ir_q   <= m_rdata;
          half_q <= 1'b0;
          st_q   <= S_DO;
        end
        S_DO: case (op)
          OP_END:                    if (b_ok) st_q <= S_IDLE;
          OP_WRITE, OP_WAIT:         st_q <= S_NEXT;
          OP_STORE:                  st_q <= S_REG;
          OP_LOAD, OP_ADD, OP_DJNZ:  st_q <= S_VAR;
          OP_JUMP: begin
            if (cond) pc_q <= target;
            st_q <= S_FETCH;
          end
          default:                   st_q <= S_IDLE;
        endcase
        S_NEXT: if (m_ok) begin
          pc_q <= pc_q + 10'd1;
          st_q <= S_WORD;
        end
        S_WORD: if (m_valid) begin
          v_q  <= m_rdata;
          st_q <= (op == OP_WAIT) ? S_WAIT : S_BUS;
        end
        S_VAR: if (m_ok) st_q <= S_VAL;
        S_VAL: if (m_valid) begin
          v_q  <= m_rdata;
          st_q <= (op == OP_LOAD) ? S_BUS : S_BACK;
        end
        S_BACK: if (m_ok) begin
          if (op == OP_DJNZ && !one) pc_q <= target;
          st_q <= S_FETCH;
        end
        S_BUS: if (b_ok) begin
          if (!same) ir_q[17:10] <= ir_q[17:10] + 8'd1;
          ir_q[25:18] <= ir_q[25:18] - 8'd1;
          half_q      <= pack && !half_q;
          if (last)                 st_q <= S_FETCH;
          else if (!pack || half_q) st_q <= S_NEXT;
        end
        S_REG: begin
          v_q  <= r_data;
          st_q <= S_PUT;
        end
        S_PUT: if (m_ok) begin
          rp_q        <= rp_q + 10'd1;
          ir_q[17:10] <= ir_q[17:10] + 8'd1;
          ir_q[25:18] <= ir_q[25:18] - 8'd1;
          st_q        <= last ? S_FETCH : S_REST;
        end
        S_REST: st_q <= S_REG;
        S_WAIT:
          if (hit)          st_q <= ir_q[13] ? S_CLEAR : S_FETCH;
          else if (time_up) st_q <= S_FETCH;
          else if (!zero)   v_q  <= sum;
        S_CLEAR: if (b_ok) st_q <= S_FETCH;
        default: st_q <= S_IDLE;
      endcase
      if (stop) st_q <= S_IDLE;
    end
  end

endmodule
