/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P lane, ISA v1.2 (docs/isa.md): one PIO-style state machine, with
 * the lane's part of the storage extensions: the TS source, the WAIT timeout,
 * and the byte that a completed IN PINS or OUT PINS hands to the CRC engine.
 *
 * A lane holds its configuration registers, its clock divider, its execution
 * state (PC, X, Y, ISR, OSR, counts, delay, stall flag, EXEC latch), its TX
 * and RX FIFOs and its sticky flags. Shared state (instruction memory, pins,
 * IRQ flags) lives in nandseq_core. The lane reports pin writes as masks,
 * IRQ changes as set/clear vectors.
 *
 * Two registers exist only for timing; neither changes what the lane does:
 *   ir_q    the instruction at PC, fetched on the edge that set PC. The core
 *           reads the memory at the next PC (with the host's write on the same
 *           edge forwarded), so the instruction memory's read multiplexer is
 *           not in front of the execute logic. Invariant: ir_q == imem[pc_q]
 *           (formal/ proves it).
 *   tick_q  whether the divider wraps on the next edge, computed one edge
 *           early from the next divider state. Invariant:
 *           tick_q == en_q && div_q == clkdiv_q - 1.
 *
 * Instructions that move bits share what moves them: IN and OUT one rotator,
 * IN and MOV the choice of the source, and OUT, MOV and SET deliver one value
 * (val). That is for the wires: with six shifters in each lane, four lanes and
 * the SRAM did not fit. A lane does what the lane of tag v1.2-rc1 does, where
 * each instruction has its own: proven by formal/lane_v12.py.
 *
 * The execute logic follows sw/nandseq/iss.py (Core._tick and Core._run) step
 * by step, so that the two can be compared cycle by cycle. Section numbers in
 * comments point to docs/isa.md.
 */

`default_nettype none

module nandseq_lane #(
    parameter [1:0] LANE_ID = 2'd0
) (
    input  wire        clk,
    input  wire        rst_n,

    // host writes for this lane, decoded by the core (one-cycle strobes)
    input  wire        en_we,           // CTRL written: EN takes en_val
    input  wire        en_val,
    input  wire        restart,         // CTRL RESTART bit for this lane (10.2)
    input  wire        div_restart,     // CTRL CLKDIV_RESTART bit for this lane
    input  wire        wr_clkdiv,
    input  wire        wr_execctrl,
    input  wire        wr_shiftctrl,
    input  wire        wr_pinctrl,
    input  wire        force_we,        // SMn_INSTR written (10.3)
    input  wire        txf_push,        // TXFn written
    input  wire [31:0] wdata,
    input  wire        rxf_pop,         // the host read the RX head; pop it
    input  wire        rxf_under,       // the host read an empty RX FIFO
    input  wire [5:0]  fdebug_clr,      // write 1 to clear, in fdebug bit order

    // instruction fetch: the core returns imem[fetch_addr] after this edge's host write
    output wire [4:0]  fetch_addr,
    input  wire [15:0] fetch_data,

    // shared state
    input  wire [31:0] pins_in,         // synchronized pins (section 4)
    input  wire [7:0]  irq_q,
    input  wire [31:0] ts,              // the timestamp, IN and MOV source 100 (9.1)
    input  wire        wait_timeout,    // NSCTRL WAIT_TIMEOUT bit of this lane (9.2)

    // pin writes as mask + data (side-set already merged in), IRQ changes
    output reg  [31:0] pin_mask,
    output reg  [31:0] pin_data,
    output reg  [31:0] dir_mask,
    output reg  [31:0] dir_data,
    output reg  [7:0]  irq_set,
    output reg  [7:0]  irq_clr,

    // the byte a completed IN PINS (tap_in) or OUT PINS (tap_out) moved, for the CRC engine (9.5)
    output reg         tap_in,
    output reg         tap_out,
    output reg  [7:0]  tap_byte,

    // register reads
    output wire        en,
    output wire [31:0] clkdiv_reg,
    output wire [31:0] execctrl_reg,
    output wire [31:0] shiftctrl_reg,
    output wire [31:0] pinctrl_reg,
    output wire [4:0]  pc,
    output wire [15:0] instr_reg,       // the instruction that runs next (SMn_INSTR read)
    output wire [15:0] ir,              // the prefetched word, imem[pc] (formal/ checks it)
    output wire [31:0] x,
    output wire [31:0] y,
    output wire [31:0] isr,
    output wire [31:0] osr,
    output wire [5:0]  isr_count,
    output wire [5:0]  osr_count,
    output wire [31:0] state_reg,       // delay, stalled, EXEC latch (lane debug STATE)
    output wire [15:0] div,
    output wire [2:0]  txf_level,
    output wire [2:0]  rxf_level,
    output wire [31:0] rxf_head,        // 0 when empty
    output wire [5:0]  fdebug,

    // whole state, for the differential test only (unused on the chip)
    output wire [600:0] dbg_state
);

  localparam [2:0] OP_JMP = 3'd0, OP_WAIT = 3'd1, OP_IN = 3'd2, OP_OUT = 3'd3,
                   OP_PUSHPULL = 3'd4, OP_MOV = 3'd5, OP_IRQ = 3'd6;    // 7 is SET (the default branch)
  localparam integer FD_TXSTALL = 0, FD_TXOVER = 1, FD_RXUNDER = 2, FD_RXSTALL = 3, FD_ILLEGAL = 4,
                     FD_FORCE_ERR = 5;

  // ------------------------------------------------- configuration (10.1)
  reg        en_q;
  reg [15:0] clkdiv_q;
  reg [30:0] execctrl_q;      // only the writable bits are kept (masks in sw/nandseq/isa.py)
  reg [31:0] shiftctrl_q;
  reg [31:0] pinctrl_q;

  wire       side_en     = execctrl_q[30];
  wire       side_pindir = execctrl_q[29];
  wire [4:0] jmp_pin     = execctrl_q[28:24];
  wire [4:0] wrap_top    = execctrl_q[16:12];
  wire [4:0] wrap_bottom = execctrl_q[11:7];
  wire [1:0] status_sel  = execctrl_q[6:5];
  wire [4:0] status_n    = execctrl_q[4:0];
  wire [5:0] pull_thresh = (shiftctrl_q[29:25] == 5'd0) ? 6'd32 : {1'b0, shiftctrl_q[29:25]};
  wire [5:0] push_thresh = (shiftctrl_q[24:20] == 5'd0) ? 6'd32 : {1'b0, shiftctrl_q[24:20]};
  wire       out_right   = shiftctrl_q[19];
  wire       in_right    = shiftctrl_q[18];
  wire       autopull    = shiftctrl_q[17];
  wire       autopush    = shiftctrl_q[16];
  wire [5:0] in_count    = (shiftctrl_q[4:0] == 5'd0) ? 6'd32 : {1'b0, shiftctrl_q[4:0]};
  wire [2:0] sideset_count = (pinctrl_q[31:29] > 3'd5) ? 3'd5 : pinctrl_q[31:29];
  wire [2:0] set_count     = (pinctrl_q[28:26] > 3'd5) ? 3'd5 : pinctrl_q[28:26];
  wire [5:0] out_count     = (pinctrl_q[25:20] > 6'd32) ? 6'd32 : pinctrl_q[25:20];
  wire [4:0] in_base       = pinctrl_q[19:15];
  wire [4:0] sideset_base  = pinctrl_q[14:10];
  wire [4:0] set_base      = pinctrl_q[9:5];
  wire [4:0] out_base      = pinctrl_q[4:0];

  // ------------------------------------------------------------ state
  reg [4:0]  pc_q;
  reg [15:0] ir_q;                // imem[pc_q], see the header
  reg [31:0] x_q, y_q, isr_q, osr_q;
  reg [5:0]  isr_cnt_q, osr_cnt_q;
  reg [4:0]  delay_q;
  reg        stalled_q;
  reg        xv_q;                // EXEC latch holds an instruction
  reg [15:0] xl_q;
  reg        fv_q;                // a forced instruction, written on the edge before, runs now (10.3)
  reg [15:0] fi_q;
  reg [15:0] div_q;
  reg        tick_q;              // a lane tick on this edge (5.1), see the header
  reg [5:0]  fdebug_q;

  // ------------------------------------------------------------ FIFOs
  wire [31:0] txf_head, rxf_rdata;
  wire        txf_empty, txf_full, rxf_empty, rxf_full_w;
  wire [1:0]  txf_rd, rxf_rd;
  wire [127:0] txf_store, rxf_store;
  reg         txf_pop, rxf_push;
  reg  [31:0] rxf_wdata;

  nandseq_fifo #(.W(32)) txf (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .push(txf_push), .wdata(wdata), .pop(txf_pop), .rdata(txf_head),
      .empty(txf_empty), .full(txf_full), .level(txf_level), .rd_ptr(txf_rd), .storage(txf_store)
  );

  nandseq_fifo #(.W(32)) rxf (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .push(rxf_push), .wdata(rxf_wdata), .pop(rxf_pop), .rdata(rxf_rdata),
      .empty(rxf_empty), .full(rxf_full_w), .level(rxf_level), .rd_ptr(rxf_rd), .storage(rxf_store)
  );

  // ------------------------------------------------------- helpers
  // rotate by 0 to 31: five rows of 2-to-1 multiplexers
  function automatic [31:0] rotl32(input [31:0] v, input [4:0] n);
    integer k;
    begin
      rotl32 = v;
      for (k = 0; k < 5; k = k + 1)
        if (n[k]) rotl32 = (rotl32 << (1 << k)) | (rotl32 >> (32 - (1 << k)));
    end
  endfunction

  function automatic [31:0] rotr32(input [31:0] v, input [4:0] n);
    integer k;
    begin
      rotr32 = v;
      for (k = 0; k < 5; k = k + 1)
        if (n[k]) rotr32 = (rotr32 >> (1 << k)) | (rotr32 << (32 - (1 << k)));
    end
  endfunction

  function automatic [31:0] bitrev32(input [31:0] v);
    integer k;
    for (k = 0; k < 32; k = k + 1) bitrev32[k] = v[31 - k];
  endfunction

  // mask of the low `count` bits, count 0..32
  function automatic [31:0] low_mask(input [5:0] count);
    integer k;
    for (k = 0; k < 32; k = k + 1) low_mask[k] = count > k[5:0];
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

  // instruction select (5.2). A forced instruction is accepted only on a stopped lane and runs on
  // the edge after its write (10.3), from fi_q: the host's bus is not in front of the execute logic.
  // The lane is still stopped on that edge, since a host write that enables it would be a second
  // write on the first edge, so there is no tick to compete with.
  wire        force_valid = fv_q;
  wire        exec_now    = force_valid || (tick_q && delay_q == 5'd0);
  wire        from_exec   = !force_valid && xv_q;
  wire [15:0] instr       = force_valid ? fi_q : (xv_q ? xl_q : ir_q);
  wire        first       = force_valid || !stalled_q;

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

  wire        rxf_full = (rxf_level >= 3'd4);

  // the source of IN and of MOV: the same eight, named in different bits of the instruction
  reg  [31:0] src;
  always @(*)
    case (op[2] ? instr[2:0] : a)                       // MOV is 101, IN is 010
      3'd0: src = in_pins;
      3'd1: src = x_q;
      3'd2: src = y_q;
      3'd3: src = 32'd0;
      3'd4: src = ts;
      3'd5: src = status_val;
      3'd6: src = isr_q;
      default: src = osr_q;
    endcase

  // IN and OUT move n bits at one end of a register. One rotator does it for both: right by n, or left by n, which is
  // right by 32 - n. What does not belong to the result is masked off, before it (IN to the right) or behind it.
  wire [31:0] low     = low_mask(n);
  wire [31:0] in_data = src & low;
  wire        is_out  = op[0];                          // 011, against 010 for IN
  wire        right   = is_out ? out_right : in_right;
  wire [31:0] rot     = rotr32(is_out ? osr_q : right ? (isr_q & ~low) | in_data : isr_q, right ? b : 5'd0 - b);

  // OUT, MOV and SET deliver one value, to a register or, turned into place, to the pins
  wire [31:0] out_data = (out_right ? osr_q : rot) & low;
  reg  [31:0] val;
  always @(*)
    case (op[2:1])
      2'b01:   val = out_data;                          // OUT is 011
      2'b10:   val = instr[4] ? bitrev32(src) : instr[3] ? ~src : src;     // MOV is 101
      default: val = {27'd0, b};                        // SET is 111
    endcase
  wire        is_set   = op[1] && op[2];
  wire [4:0]  pad_base = is_set ? set_base : out_base;
  wire [31:0] pad_mask = rotl32(low_mask(is_set ? {3'd0, set_count} : out_count), pad_base);
  wire [31:0] pad_val  = rotl32(val, pad_base);

  // the one pin that JMP PIN or WAIT looks at
  reg  [4:0]  pin_sel;
  always @(*)
    if (!op[0])                   pin_sel = jmp_pin;                      // JMP is 000, WAIT is 001
    else if (instr[6:5] == 2'd0)  pin_sel = b;                            // GPIO
    else if (instr[6:5] == 2'd1)  pin_sel = in_base + b;                  // PIN: bit b of in_pins
    else                          pin_sel = jmp_pin + {3'd0, b[1:0]};     // JMPPIN
  wire        one_pin = pins_in[pin_sel];

  // per-instruction results, before the stall decision
  reg         stall, illegal;
  reg         jump;
  reg  [4:0]  jump_to;
  reg         is_exec;
  reg  [15:0] exec_val;
  reg  [31:0] main_pmask, main_pdata, main_dmask, main_dmask_data;
  reg  [31:0] data;
  reg  [31:0] shifted;
  reg  [5:0]  cnt_sum;
  reg  [6:0]  sum7;
  reg         cond, bitv, pol;
  reg  [2:0]  ii;
  reg  [5:0]  fd;
  reg         pop_r, push_r;
  reg  [31:0] push_data;
  reg  [7:0]  iset, iclr;
  reg  [5:0]  lane_fd;
  reg         wait_dec;           // a WAIT with the timeout spends X on a stalled tick (9.2)
  reg         tap_in_r, tap_out_r;

  always @(*) begin
    // defaults: nothing changes
    pc_n = pc_q; x_n = x_q; y_n = y_q; isr_n = isr_q; osr_n = osr_q;
    isr_cnt_n = isr_cnt_q; osr_cnt_n = osr_cnt_q; delay_n = delay_q;
    stalled_n = stalled_q; xv_n = xv_q; xl_n = xl_q;
    pin_mask = 32'd0; pin_data = 32'd0; dir_mask = 32'd0; dir_data = 32'd0;
    irq_set = 8'd0; irq_clr = 8'd0; lane_fd = 6'd0;
    txf_pop = 1'b0; rxf_push = 1'b0; rxf_wdata = 32'd0;

    stall = 1'b0; illegal = 1'b0; jump = 1'b0; jump_to = 5'd0;
    is_exec = 1'b0; exec_val = 16'd0;
    main_pmask = 32'd0; main_pdata = 32'd0; main_dmask = 32'd0; main_dmask_data = 32'd0;
    data = 32'd0; shifted = 32'd0; cnt_sum = 6'd0; sum7 = 7'd0;
    cond = 1'b0; bitv = 1'b0; pol = 1'b0; ii = 3'd0; fd = 6'd0;
    pop_r = 1'b0; push_r = 1'b0; push_data = 32'd0; iset = 8'd0; iclr = 8'd0;
    wait_dec = 1'b0; tap_in_r = 1'b0; tap_out_r = 1'b0; tap_in = 1'b0; tap_out = 1'b0;

    if (tick_q && !force_valid && delay_q != 5'd0) begin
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
            3'd6: cond = one_pin;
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
            2'd0: bitv = one_pin;
            2'd1: bitv = one_pin && {1'b0, b} < in_count;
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
                bitv = one_pin;
              end
            end
          endcase
          stall = (bitv != pol);
          if (stall && wait_timeout) begin              // X is the budget (9.2)
            if (x_q == 32'd0) stall = 1'b0;             // timed out
            else              wait_dec = 1'b1;
          end
        end

        OP_IN: begin
          data = in_data;
          tap_in_r = (a == 3'd0);
          shifted = in_right ? rot : (rot & ~low) | in_data;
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

        OP_OUT: begin
          if (autopull && osr_cnt_q >= pull_thresh) begin
            stall = 1'b1;
            if (txf_empty) fd[FD_TXSTALL] = 1'b1;
          end else begin
            data  = out_data;
            osr_n = rot & ~(out_right ? bitrev32(low) : low);
            sum7 = {1'b0, osr_cnt_q} + {1'b0, n};
            osr_cnt_n = (sum7 > 7'd32) ? 6'd32 : sum7[5:0];
            case (a)
              3'd0: begin
                main_pmask = pad_mask;
                main_pdata = pad_val;
                tap_out_r = 1'b1;
              end
              3'd1: x_n = val;
              3'd2: y_n = val;
              3'd3: ;
              3'd4: begin
                main_dmask = pad_mask;
                main_dmask_data = pad_val;
              end
              3'd5: begin
                jump = 1'b1;
                jump_to = val[4:0];
              end
              3'd6: begin
                isr_n = val;
                isr_cnt_n = n;
              end
              default: begin
                is_exec = 1'b1;
                exec_val = val[15:0];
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
          if (instr[4:3] == 2'b11) begin
            illegal = 1'b1;
          end else begin
            case (a)
              3'd0: begin
                main_pmask = pad_mask;
                main_pdata = pad_val;
              end
              3'd1: x_n = val;
              3'd2: y_n = val;
              3'd3: begin
                main_dmask = pad_mask;
                main_dmask_data = pad_val;
              end
              3'd4: begin
                is_exec = 1'b1;
                exec_val = val[15:0];
              end
              3'd5: begin
                jump = 1'b1;
                jump_to = val[4:0];
              end
              3'd6: begin
                isr_n = val;
                isr_cnt_n = 6'd0;
              end
              default: begin
                osr_n = val;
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
              main_pmask = pad_mask;
              main_pdata = pad_val;
            end
            3'd1: x_n = val;
            3'd2: y_n = val;
            3'd4: begin
              main_dmask = pad_mask;
              main_dmask_data = pad_val;
            end
            default: illegal = 1'b1;
          endcase
        end
      endcase

      if (force_valid && stall) begin
        // a forced instruction that would stall is dropped (10.3)
        pc_n = pc_q; x_n = x_q; y_n = y_q; isr_n = isr_q; osr_n = osr_q;
        isr_cnt_n = isr_cnt_q; osr_cnt_n = osr_cnt_q;
        lane_fd[FD_FORCE_ERR] = 1'b1;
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
        lane_fd = fd;
        if (illegal) lane_fd[FD_ILLEGAL] = 1'b1;
        irq_set = iset;

        if (stall) begin
          // a stalled instruction changes nothing else, but a WAIT with the timeout spends X
          stalled_n = 1'b1;
          x_n = wait_dec ? x_q - 32'd1 : x_q;
          y_n = y_q; isr_n = isr_q; osr_n = osr_q;
          isr_cnt_n = isr_cnt_q; osr_cnt_n = osr_cnt_q;
        end else begin
          stalled_n = 1'b0;
          irq_clr = iclr;
          tap_in = tap_in_r;
          tap_out = tap_out_r;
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

    tap_byte = data[7:0];

    // end-of-tick autopull refill (5.6); never on a forced instruction
    if (tick_q && !force_valid && autopull && osr_cnt_n >= pull_thresh && !txf_empty && !txf_pop) begin
      osr_n = txf_head;
      osr_cnt_n = 6'd0;
      txf_pop = 1'b1;
    end
  end

  // ------------------------------------------------- fetch and divider
  // The PC after this edge; RESTART sends it to 0. The core answers with the instruction there.
  wire [4:0]  pc_next   = restart ? 5'd0 : pc_n;
  assign fetch_addr = pc_next;

  wire        en_next     = en_we ? en_val : en_q;
  wire [15:0] clkdiv_next = wr_clkdiv ? wdata[31:16] : clkdiv_q;
  wire [15:0] div_next    = (restart || div_restart) ? 16'd0
                          : (en_q ? (tick_q ? 16'd0 : div_q + 16'd1) : div_q);
  // INT = 0 means 65536, so "div == INT - 1" is "div + 1 == INT" in 16 bits
  wire        tick_next   = en_next && (div_next + 16'd1 == clkdiv_next);

  // ------------------------------------------------- sticky flags (10.4)
  wire [5:0] fd_host = ({5'd0, txf_push && txf_full && !txf_pop} << FD_TXOVER)
                     | ({5'd0, (rxf_pop && rxf_empty) || rxf_under} << FD_RXUNDER)
                     | ({5'd0, force_we && en_q} << FD_FORCE_ERR);

  // ------------------------------------------------------- registers
  // rst_n is asynchronous (project.v); RESTART is synchronous
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      en_q        <= 1'b0;
      clkdiv_q    <= 16'd1;
      execctrl_q  <= 31'h0001_F000;
      shiftctrl_q <= 32'h000C_0000;
      pinctrl_q   <= 32'h1400_0000;
      tick_q      <= 1'b0;
      div_q       <= 16'd0;
      fdebug_q    <= 6'd0;
      ir_q        <= 16'd0;          // the memory resets to 0 and PC to 0
      fv_q        <= 1'b0;
      fi_q        <= 16'd0;
    end else begin
      en_q     <= en_next;
      clkdiv_q <= clkdiv_next;
      if (wr_execctrl)  execctrl_q  <= wdata[30:0] & 31'h7F01_FFFF;
      if (wr_shiftctrl) shiftctrl_q <= wdata & 32'h3FFF_001F;
      if (wr_pinctrl)   pinctrl_q   <= wdata;
      tick_q   <= tick_next;
      div_q    <= div_next;
      fdebug_q <= restart ? 6'd0 : ((fdebug_q | lane_fd | fd_host) & ~fdebug_clr);
      ir_q     <= fetch_data;
      fv_q     <= force_we && !en_q;
      if (force_we && !en_q) fi_q <= wdata[15:0];
    end
  end

  // RESTART sets the same values as rst_n (10.2): the list is written twice because rst_n acts
  // at once and RESTART on the clock edge
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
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
    end else if (restart) begin
      pc_q      <= 5'd0;
      x_q       <= 32'd0;
      y_q       <= 32'd0;
      isr_q     <= 32'd0;
      osr_q     <= 32'd0;
      isr_cnt_q <= 6'd0;
      osr_cnt_q <= 6'd32;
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

  // ------------------------------------------------------- read-out
  assign en            = en_q;
  assign clkdiv_reg    = {clkdiv_q, 16'd0};
  assign execctrl_reg  = {stalled_q, execctrl_q};
  assign shiftctrl_reg = shiftctrl_q;
  assign pinctrl_reg   = pinctrl_q;
  assign pc            = pc_q;
  assign instr_reg     = fv_q ? fi_q : (xv_q ? xl_q : ir_q);
  assign ir            = ir_q;
  assign x             = x_q;
  assign y             = y_q;
  assign isr           = isr_q;
  assign osr           = osr_q;
  assign isr_count     = isr_cnt_q;
  assign osr_count     = osr_cnt_q;
  assign state_reg     = {xv_q ? xl_q : 16'd0, 6'd0, xv_q, stalled_q, 3'd0, delay_q};
  assign div           = div_q;
  assign rxf_head      = rxf_empty ? 32'd0 : rxf_rdata;
  assign fdebug        = fdebug_q;

  assign dbg_state = {en_q, pc_q, delay_q, stalled_q, xv_q, xl_q, x_q, y_q, isr_q, isr_cnt_q, osr_q,
                      osr_cnt_q, div_q, fdebug_q, clkdiv_q, execctrl_q, shiftctrl_q, pinctrl_q, ir_q,
                      txf_level, txf_rd, txf_store, rxf_level, rxf_rd, rxf_store, fv_q, fi_q};

  wire _unused = &{1'b0, rxf_full_w};

`ifdef FORMAL
  // formal/lane.sby proves these for every input sequence (k-induction); formal/README.md says why.
  reg f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @(*) if (!f_past_valid) assume(!rst_n);

  // What the core guarantees a lane: one host bus write per cycle (CTRL carries EN, RESTART and
  // CLKDIV_RESTART together), and a read either pops or reports an empty read.
  always @(*) begin
    assume($onehot0({en_we, wr_clkdiv, wr_execctrl, wr_shiftctrl, wr_pinctrl, force_we, txf_push, |fdebug_clr}));
    assume(en_we || !(restart || div_restart));
    assume(!(rxf_pop && rxf_under));
  end

  always @(*) begin
    if (f_past_valid) begin
      // the early tick is the tick (header): INT = 0 means 65536
      assert(tick_q == (en_q && div_q + 16'd1 == clkdiv_q));
      // the lane never pushes into a full RX FIFO; it stalls or flags RXSTALL instead
      assert(!(rxf_push && rxf_full));
      assert(txf_level <= 3'd4 && rxf_level <= 3'd4);
    end
  end

  // a host push into a full TX FIFO is either taken (the lane pops on the same edge) or flagged
  // (unless rst_n is low now: the reset is asynchronous and clears the flag at once)
  always @(posedge clk) begin
    if (f_past_valid && rst_n && $past(rst_n) && !$past(restart) && $past(txf_push) && $past(txf_full) && !$past(txf_pop))
      assert(fdebug_q[FD_TXOVER]);
  end

`ifdef FORMAL_LANE
  // the proof is not vacuous: these states are reachable (checked when the lane is the top)
  always @(*) if (f_past_valid && rst_n) cover(fdebug_q[FD_TXOVER] && !restart);
  always @(*) if (f_past_valid && rst_n) cover(tick_q && clkdiv_q == 16'd3 && delay_q == 5'd0);
`endif
`endif

endmodule
