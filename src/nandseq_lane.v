/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P lane, ISA v1 (docs/isa.md). The instruction set is the RP2040
 * PIO instruction set plus three RP2350 additions.
 *
 * This module holds the lane's own state (PC, X, Y, ISR, OSR, counts,
 * delay, stall flag, EXEC latch) and computes, for each clock edge, what
 * the lane does. Shared state (configuration, instruction memory, pins,
 * FIFOs, IRQ flags) lives in nandseq_core. The lane reports pin writes as
 * masks, IRQ changes as set/clear vectors and FIFO traffic as strobes.
 *
 * The structure follows sw/nandseq/iss.py (Core._tick and Core._run) step
 * by step, so that the two can be compared cycle by cycle. Section numbers
 * in comments point to docs/isa.md.
 */

`default_nettype none

module nandseq_lane #(
    parameter [1:0] LANE_ID = 2'd0
) (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        tick,          // a lane tick on this edge (5.1)
    input  wire        restart,       // RESTART on this edge (10.2)
    input  wire        force_valid,   // forced instruction on this edge; the lane is stopped (10.3)
    input  wire [15:0] force_instr,

    // configuration, decoded by the core
    input  wire        side_en,
    input  wire        side_pindir,
    input  wire [4:0]  jmp_pin,
    input  wire [4:0]  wrap_top,
    input  wire [4:0]  wrap_bottom,
    input  wire [1:0]  status_sel,
    input  wire [4:0]  status_n,
    input  wire [5:0]  pull_thresh,   // 1..32
    input  wire [5:0]  push_thresh,   // 1..32
    input  wire        out_right,
    input  wire        in_right,
    input  wire        autopull,
    input  wire        autopush,
    input  wire [5:0]  in_count,      // 1..32
    input  wire [2:0]  sideset_count, // 0..5
    input  wire [2:0]  set_count,     // 0..5
    input  wire [5:0]  out_count,     // 0..32
    input  wire [4:0]  in_base,
    input  wire [4:0]  sideset_base,
    input  wire [4:0]  set_base,
    input  wire [4:0]  out_base,

    // instruction memory (read in the same cycle)
    output wire [4:0]  pc,
    input  wire [15:0] imem_rdata,

    // FIFOs
    input  wire [2:0]  txf_level,
    input  wire [31:0] txf_head,
    output reg         txf_pop,
    input  wire [2:0]  rxf_level,
    output reg         rxf_push,
    output reg  [31:0] rxf_wdata,

    // pins: synchronized inputs, and writes as mask + data (side-set already merged in)
    input  wire [31:0] pins_in,
    output reg  [31:0] pin_mask,
    output reg  [31:0] pin_data,
    output reg  [31:0] dir_mask,
    output reg  [31:0] dir_data,

    // IRQ flags
    input  wire [7:0]  irq_q,
    output reg  [7:0]  irq_set,
    output reg  [7:0]  irq_clr,

    // status
    output reg  [5:0]  fdebug_set,    // TXSTALL, -, -, RXSTALL, ILLEGAL, FORCE_ERR (bit positions as FDEBUG)
    output wire        stalled,
    output wire        exec_valid,
    output wire [4:0]  delay,

    // debug and register reads
    output wire [31:0] x,
    output wire [31:0] y,
    output wire [31:0] isr,
    output wire [31:0] osr,
    output wire [5:0]  isr_count,
    output wire [5:0]  osr_count,
    output wire [15:0] exec_latch
);

  localparam [2:0] OP_JMP = 3'd0, OP_WAIT = 3'd1, OP_IN = 3'd2, OP_OUT = 3'd3,
                   OP_PUSHPULL = 3'd4, OP_MOV = 3'd5, OP_IRQ = 3'd6;    // 7 is SET (the default branch)
  localparam integer FD_TXSTALL = 0, FD_RXSTALL = 3, FD_ILLEGAL = 4, FD_FORCE_ERR = 5;

  // ------------------------------------------------------------ state
  reg [4:0]  pc_q;
  reg [31:0] x_q, y_q, isr_q, osr_q;
  reg [5:0]  isr_cnt_q, osr_cnt_q;
  reg [4:0]  delay_q;
  reg        stalled_q;
  reg        xv_q;                // EXEC latch holds an instruction
  reg [15:0] xl_q;

  assign pc = pc_q;
  assign x = x_q;
  assign y = y_q;
  assign isr = isr_q;
  assign osr = osr_q;
  assign isr_count = isr_cnt_q;
  assign osr_count = osr_cnt_q;
  assign delay = delay_q;
  assign stalled = stalled_q;
  assign exec_valid = xv_q;
  assign exec_latch = xl_q;

  // ------------------------------------------------------- helpers
  function automatic [31:0] rotl32(input [31:0] v, input [4:0] n);
    rotl32 = (v << n) | (v >> (6'd32 - {1'b0, n}));
  endfunction

  function automatic [31:0] rotr32(input [31:0] v, input [4:0] n);
    rotr32 = (v >> n) | (v << (6'd32 - {1'b0, n}));
  endfunction

  function automatic [31:0] bitrev32(input [31:0] v);
    integer k;
    for (k = 0; k < 32; k = k + 1) bitrev32[k] = v[31 - k];
  endfunction

  // mask of the low `count` bits, count 0..32
  function automatic [31:0] low_mask(input [5:0] count);
    low_mask = (count >= 6'd32) ? 32'hFFFF_FFFF : ((32'd1 << count) - 32'd1);
  endfunction

  // IRQ index decode (IRQ and WAIT IRQ): mode 10 = rel adds the lane number
  function automatic [2:0] irq_index(input [4:0] idx5);
    irq_index = (idx5[4:3] == 2'b10) ? {idx5[2], idx5[1:0] + LANE_ID} : idx5[2:0];
  endfunction

  // ------------------------------------------------- next-state logic
  reg [4:0]  pc_n;
  reg [31:0] x_n, y_n, isr_n, osr_n;
  reg [5:0]  isr_cnt_n, osr_cnt_n;
  reg [4:0]  delay_n;
  reg        stalled_n, xv_n;
  reg [15:0] xl_n;

  // instruction select (5.2)
  wire        exec_now  = force_valid || (tick && delay_q == 5'd0);
  wire        from_exec = !force_valid && xv_q;
  wire [15:0] instr     = force_valid ? force_instr : (xv_q ? xl_q : imem_rdata);
  wire        first     = force_valid || !stalled_q;

  wire [2:0]  op = instr[15:13];
  wire [2:0]  a  = instr[7:5];
  wire [4:0]  b  = instr[4:0];
  wire [5:0]  n  = (b == 5'd0) ? 6'd32 : {1'b0, b};

  // delay / side-set split (section 6)
  wire [4:0]  dss = instr[12:8];
  reg  [4:0]  delay_val;
  reg  [4:0]  ss_field;
  reg         ss_on;
  reg  [4:0]  ss_val;
  reg  [2:0]  ss_n;
  always @(*) begin
    delay_val = dss & (5'h1F >> sideset_count);
    ss_field  = (sideset_count == 3'd0) ? 5'd0 : (dss >> (3'd5 - sideset_count));
    if (sideset_count == 3'd0) begin
      ss_on  = 1'b0;
      ss_val = 5'd0;
      ss_n   = 3'd0;
    end else if (side_en) begin
      ss_on  = ss_field[sideset_count - 3'd1];
      ss_val = ss_field & ~(5'd1 << (sideset_count - 3'd1));
      ss_n   = sideset_count - 3'd1;
    end else begin
      ss_on  = 1'b1;
      ss_val = ss_field;
      ss_n   = sideset_count;
    end
  end

  // data sources
  wire [31:0] in_pins = rotr32(pins_in, in_base) & low_mask(in_count);
  reg         status_hit;
  always @(*) begin
    case (status_sel)
      2'd0:    status_hit = {2'b00, txf_level} < status_n;
      2'd1:    status_hit = {2'b00, rxf_level} < status_n;
      2'd2:    status_hit = irq_q[status_n[2:0]];
      default: status_hit = 1'b0;
    endcase
  end
  wire [31:0] status_val = {32{status_hit}};

  wire        txf_empty = (txf_level == 3'd0);
  wire        rxf_full  = (rxf_level >= 3'd4);

  // per-instruction results, before the stall decision
  reg         stall, illegal;
  reg         jump;
  reg  [4:0]  jump_to;
  reg         is_exec;
  reg  [15:0] exec_val;
  reg  [31:0] main_pmask, main_pdata, main_dmask, main_dmask_data;
  reg  [31:0] data, mv, src;
  reg  [31:0] shifted;
  reg  [5:0]  cnt_sum;
  reg  [6:0]  sum7;
  reg         cond, bitv, pol;
  reg  [2:0]  ii;
  reg  [5:0]  fd;
  reg         pop_r, push_r;
  reg  [31:0] push_data;
  reg  [7:0]  iset, iclr;

  always @(*) begin
    // defaults: nothing changes
    pc_n = pc_q; x_n = x_q; y_n = y_q; isr_n = isr_q; osr_n = osr_q;
    isr_cnt_n = isr_cnt_q; osr_cnt_n = osr_cnt_q; delay_n = delay_q;
    stalled_n = stalled_q; xv_n = xv_q; xl_n = xl_q;
    pin_mask = 32'd0; pin_data = 32'd0; dir_mask = 32'd0; dir_data = 32'd0;
    irq_set = 8'd0; irq_clr = 8'd0; fdebug_set = 6'd0;
    txf_pop = 1'b0; rxf_push = 1'b0; rxf_wdata = 32'd0;

    stall = 1'b0; illegal = 1'b0; jump = 1'b0; jump_to = 5'd0;
    is_exec = 1'b0; exec_val = 16'd0;
    main_pmask = 32'd0; main_pdata = 32'd0; main_dmask = 32'd0; main_dmask_data = 32'd0;
    data = 32'd0; mv = 32'd0; src = 32'd0; shifted = 32'd0; cnt_sum = 6'd0; sum7 = 7'd0;
    cond = 1'b0; bitv = 1'b0; pol = 1'b0; ii = 3'd0; fd = 6'd0;
    pop_r = 1'b0; push_r = 1'b0; push_data = 32'd0; iset = 8'd0; iclr = 8'd0;

    if (tick && !force_valid && delay_q != 5'd0) begin
      // ---------------------------------------------- delay tick (5.2)
      delay_n = delay_q - 5'd1;
    end else if (exec_now) begin
      // ---------------------------------------------- execute (5.2)
      case (op)
        OP_JMP: begin
          case (a)
            3'd0: cond = 1'b1;
            3'd1: cond = (x_q == 32'd0);
            3'd2: cond = (x_q != 32'd0);
            3'd3: cond = (y_q == 32'd0);
            3'd4: cond = (y_q != 32'd0);
            3'd5: cond = (x_q != y_q);
            3'd6: cond = pins_in[jmp_pin];
            default: cond = (osr_cnt_q < pull_thresh);
          endcase
          if (a == 3'd2) x_n = x_q - 32'd1;
          if (a == 3'd4) y_n = y_q - 32'd1;
          jump = cond;
          jump_to = b;
        end

        OP_WAIT: begin
          pol = instr[7];
          case (instr[6:5])
            2'd0: bitv = pins_in[b];
            2'd1: bitv = in_pins[b];
            2'd2: begin
              ii = irq_index(b);
              bitv = irq_q[ii];
              if (bitv && pol) iclr[ii] = 1'b1;          // WAIT 1 IRQ clears the flag
            end
            default: begin
              if (b[4:2] != 3'd0) begin
                illegal = 1'b1;
                bitv = pol;
              end else begin
                bitv = pins_in[jmp_pin + {3'd0, b[1:0]}];
              end
            end
          endcase
          stall = (bitv != pol);
        end

        OP_IN: begin
          case (a)
            3'd0: src = in_pins;
            3'd1: src = x_q;
            3'd2: src = y_q;
            3'd3: src = 32'd0;
            3'd5: src = status_val;
            3'd6: src = isr_q;
            3'd7: src = osr_q;
            default: src = 32'd0;
          endcase
          if (a == 3'd4) begin
            illegal = 1'b1;
          end else begin
            data = src & low_mask(n);
            if (in_right) shifted = (isr_q >> n) | (data << (6'd32 - n));
            else          shifted = (isr_q << n) | data;
            sum7 = {1'b0, isr_cnt_q} + {1'b0, n};
            cnt_sum = (sum7 > 7'd32) ? 6'd32 : sum7[5:0];
            if (autopush && cnt_sum >= push_thresh) begin
              if (rxf_full) begin
                stall = 1'b1;
                fd[FD_RXSTALL] = 1'b1;
              end else begin
                push_r = 1'b1;
                push_data = shifted;
                isr_n = 32'd0;
                isr_cnt_n = 6'd0;
              end
            end else begin
              isr_n = shifted;
              isr_cnt_n = cnt_sum;
            end
          end
        end

        OP_OUT: begin
          if (autopull && osr_cnt_q >= pull_thresh) begin
            stall = 1'b1;
            if (txf_empty) fd[FD_TXSTALL] = 1'b1;
          end else begin
            if (out_right) begin
              data  = osr_q & low_mask(n);
              osr_n = osr_q >> n;
            end else begin
              data  = osr_q >> (6'd32 - n);
              osr_n = osr_q << n;
            end
            sum7 = {1'b0, osr_cnt_q} + {1'b0, n};
            osr_cnt_n = (sum7 > 7'd32) ? 6'd32 : sum7[5:0];
            case (a)
              3'd0: begin
                main_pmask = rotl32(low_mask(out_count), out_base);
                main_pdata = rotl32(data, out_base);
              end
              3'd1: x_n = data;
              3'd2: y_n = data;
              3'd3: ;
              3'd4: begin
                main_dmask = rotl32(low_mask(out_count), out_base);
                main_dmask_data = rotl32(data, out_base);
              end
              3'd5: begin
                jump = 1'b1;
                jump_to = data[4:0];
              end
              3'd6: begin
                isr_n = data;
                isr_cnt_n = n;
              end
              default: begin
                is_exec = 1'b1;
                exec_val = data[15:0];
              end
            endcase
          end
        end

        OP_PUSHPULL: begin
          if (b != 5'd0) begin
            illegal = 1'b1;
          end else if (!instr[7]) begin                // PUSH
            if (instr[6] && isr_cnt_q < push_thresh) begin
              // iffull, not full yet: nothing
            end else if (rxf_full) begin
              fd[FD_RXSTALL] = 1'b1;
              if (instr[5]) begin
                stall = 1'b1;
              end else begin
                isr_n = 32'd0;                         // word lost
                isr_cnt_n = 6'd0;
              end
            end else begin
              push_r = 1'b1;
              push_data = isr_q;
              isr_n = 32'd0;
              isr_cnt_n = 6'd0;
            end
          end else begin                               // PULL
            if (instr[6] && osr_cnt_q < pull_thresh) begin
              // ifempty, not empty yet: nothing
            end else if (autopull && osr_cnt_q == 6'd0) begin
              // fence: the OSR is full
            end else if (txf_empty) begin
              if (instr[5]) begin
                stall = 1'b1;
                fd[FD_TXSTALL] = 1'b1;
              end else begin
                osr_n = x_q;
                osr_cnt_n = 6'd0;
              end
            end else begin
              osr_n = txf_head;
              osr_cnt_n = 6'd0;
              pop_r = 1'b1;
            end
          end
        end

        OP_MOV: begin
          if (instr[4:3] == 2'b11 || instr[2:0] == 3'd4) begin
            illegal = 1'b1;
          end else begin
            case (instr[2:0])
              3'd0: mv = in_pins;
              3'd1: mv = x_q;
              3'd2: mv = y_q;
              3'd3: mv = 32'd0;
              3'd5: mv = status_val;
              3'd6: mv = isr_q;
              default: mv = osr_q;
            endcase
            if (instr[4:3] == 2'b01) mv = ~mv;
            else if (instr[4:3] == 2'b10) mv = bitrev32(mv);
            case (a)
              3'd0: begin
                main_pmask = rotl32(low_mask(out_count), out_base);
                main_pdata = rotl32(mv, out_base);
              end
              3'd1: x_n = mv;
              3'd2: y_n = mv;
              3'd3: begin
                main_dmask = rotl32(low_mask(out_count), out_base);
                main_dmask_data = rotl32(mv, out_base);
              end
              3'd4: begin
                is_exec = 1'b1;
                exec_val = mv[15:0];
              end
              3'd5: begin
                jump = 1'b1;
                jump_to = mv[4:0];
              end
              3'd6: begin
                isr_n = mv;
                isr_cnt_n = 6'd0;
              end
              default: begin
                osr_n = mv;
                osr_cnt_n = 6'd0;
              end
            endcase
          end
        end

        OP_IRQ: begin
          if (instr[7]) begin
            illegal = 1'b1;
          end else begin
            ii = irq_index(b);
            if (instr[6]) begin
              iclr[ii] = 1'b1;                          // clear
            end else if (first) begin
              iset[ii] = 1'b1;                          // set, once
              stall = instr[5];                         // with wait: stall at least this tick
            end else begin
              stall = irq_q[ii];                        // waiting for the flag to clear
            end
          end
        end

        default: begin                                  // SET
          case (a)
            3'd0: begin
              main_pmask = rotl32(low_mask({3'd0, set_count}), set_base);
              main_pdata = rotl32({27'd0, b}, set_base);
            end
            3'd1: x_n = {27'd0, b};
            3'd2: y_n = {27'd0, b};
            3'd4: begin
              main_dmask = rotl32(low_mask({3'd0, set_count}), set_base);
              main_dmask_data = rotl32({27'd0, b}, set_base);
            end
            default: illegal = 1'b1;
          endcase
        end
      endcase

      if (force_valid && stall) begin
        // a forced instruction that would stall is dropped (10.3)
        pc_n = pc_q; x_n = x_q; y_n = y_q; isr_n = isr_q; osr_n = osr_q;
        isr_cnt_n = isr_cnt_q; osr_cnt_n = osr_cnt_q;
        fdebug_set[FD_FORCE_ERR] = 1'b1;
      end else begin
        // pin writes: main write first, then side-set over it (5.5)
        pin_mask = main_pmask;
        pin_data = main_pdata & main_pmask;
        dir_mask = main_dmask;
        dir_data = main_dmask_data & main_dmask;
        if (first && ss_on && ss_n != 3'd0) begin
          if (side_pindir) begin
            dir_data = (dir_data & ~rotl32(low_mask({3'd0, ss_n}), sideset_base))
                     | (rotl32({27'd0, ss_val}, sideset_base) & rotl32(low_mask({3'd0, ss_n}), sideset_base));
            dir_mask = dir_mask | rotl32(low_mask({3'd0, ss_n}), sideset_base);
          end else begin
            pin_data = (pin_data & ~rotl32(low_mask({3'd0, ss_n}), sideset_base))
                     | (rotl32({27'd0, ss_val}, sideset_base) & rotl32(low_mask({3'd0, ss_n}), sideset_base));
            pin_mask = pin_mask | rotl32(low_mask({3'd0, ss_n}), sideset_base);
          end
        end
        fdebug_set = fd;
        if (illegal) fdebug_set[FD_ILLEGAL] = 1'b1;
        irq_set = iset;

        if (stall) begin
          // a stalled instruction changes nothing else
          stalled_n = 1'b1;
          x_n = x_q; y_n = y_q; isr_n = isr_q; osr_n = osr_q;
          isr_cnt_n = isr_cnt_q; osr_cnt_n = osr_cnt_q;
        end else begin
          stalled_n = 1'b0;
          irq_clr = iclr;
          txf_pop = pop_r;
          rxf_push = push_r;
          rxf_wdata = push_data;
          if (jump)                                   pc_n = jump_to;
          else if (from_exec || force_valid)          pc_n = pc_q;
          else if (pc_q == wrap_top)                  pc_n = wrap_bottom;
          else                                        pc_n = pc_q + 5'd1;
          delay_n = (is_exec || force_valid) ? 5'd0 : delay_val;
          if (is_exec) begin
            xv_n = 1'b1;
            xl_n = exec_val;
          end else if (from_exec || force_valid) begin
            xv_n = 1'b0;
          end
        end
      end
    end

    // end-of-tick autopull refill (5.6); never on a forced instruction
    if (tick && !force_valid && autopull && osr_cnt_n >= pull_thresh && !txf_empty && !txf_pop) begin
      osr_n = txf_head;
      osr_cnt_n = 6'd0;
      txf_pop = 1'b1;
    end
  end

  // ------------------------------------------------------- registers
  always @(posedge clk) begin
    if (!rst_n || restart) begin
      pc_q      <= 5'd0;
      x_q       <= 32'd0;
      y_q       <= 32'd0;
      isr_q     <= 32'd0;
      osr_q     <= 32'd0;
      isr_cnt_q <= 6'd0;
      osr_cnt_q <= 6'd32;      // the OSR starts empty
      delay_q   <= 5'd0;
      stalled_q <= 1'b0;
      xv_q      <= 1'b0;
      xl_q      <= 16'd0;
    end else begin
      pc_q      <= pc_n;
      x_q       <= x_n;
      y_q       <= y_n;
      isr_q     <= isr_n;
      osr_q     <= osr_n;
      isr_cnt_q <= isr_cnt_n;
      osr_cnt_q <= osr_cnt_n;
      delay_q   <= delay_n;
      stalled_q <= stalled_n;
      xv_q      <= xv_n;
      xl_q      <= xl_n;
    end
  end

endmodule
