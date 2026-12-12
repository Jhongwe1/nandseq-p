/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P core, ISA v1 (docs/isa.md): configuration registers, the
 * 32-word instruction memory, one lane, its TX and RX FIFOs, the pin
 * registers, the input synchronizer and the IRQ flags. The host reaches it
 * through a simple synchronous bus (strobes last one cycle), which the SPI
 * target in nandseq_host_spi drives on the chip and a test bench drives in
 * the differential test. sw/nandseq/iss.py (class Core) models this module
 * edge by edge.
 */

`default_nettype none

module nandseq_core (
    input  wire        clk,
    input  wire        rst_n,

    // host bus
    input  wire        bus_we,
    input  wire [3:0]  bus_addr,
    input  wire [31:0] bus_wdata,
    input  wire [3:0]  bus_raddr,
    output reg  [31:0] bus_rdata,
    input  wire        imem_we,
    input  wire [4:0]  imem_waddr,
    input  wire [15:0] imem_wdata,
    input  wire        txf_push,
    input  wire [31:0] txf_wdata,
    input  wire        rxf_pop,       // pop the head; on an empty FIFO this sets RXUNDER
    output wire [31:0] rxf_head,
    output wire        rxf_empty,
    input  wire        rxf_under,     // the SPI port read an empty FIFO without popping
    input  wire        force_we,
    input  wire [15:0] force_instr,
    output wire [7:0]  status_byte,

    // pins
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,
    output wire [7:0]  uio_out,
    output wire [7:0]  uio_oe,
    output wire [6:0]  uo_lane,

    // whole state, for the differential test only (unused on the chip)
    output wire [487:0] dbg_state
);

  localparam [3:0] REG_CTRL = 4'd0, REG_CLKDIV = 4'd1, REG_EXECCTRL = 4'd2, REG_SHIFTCTRL = 4'd3,
                   REG_PINCTRL = 4'd4, REG_IRQ = 4'd5, REG_IRQ_FORCE = 4'd6, REG_FSTAT = 4'd7,
                   REG_FDEBUG = 4'd8, REG_ID = 4'd9, REG_X = 4'd10, REG_Y = 4'd11, REG_ISR = 4'd12,
                   REG_OSR = 4'd13, REG_SHIFTCNT = 4'd14;
  localparam [31:0] ID_VALUE = 32'h4E53_0100;
  localparam integer FD_TXOVER = 1, FD_RXUNDER = 2, FD_FORCE_ERR = 5;

  // ------------------------------------------------- configuration
  reg        en_q;
  reg [15:0] clkdiv_q;
  reg [30:0] execctrl_q;      // only the writable bits are kept (masks in sw/nandseq/isa.py)
  reg [31:0] shiftctrl_q;
  reg [31:0] pinctrl_q;

  wire wr_ctrl     = bus_we && bus_addr == REG_CTRL;
  wire restart     = wr_ctrl && bus_wdata[1];
  wire div_restart = wr_ctrl && bus_wdata[2];

  // decoded fields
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

  // ------------------------------------------------- clock divider (5.1)
  reg  [15:0] div_q;
  wire        div_wrap = (div_q == clkdiv_q - 16'd1);    // INT = 0 means 65536
  wire        tick     = en_q && div_wrap;

  // ------------------------------------------------- instruction memory
  reg  [15:0] imem [0:31];
  wire [4:0]  pc;

  // ------------------------------------------------- pins and synchronizer (section 4)
  reg  [14:0] pins_q;
  reg  [7:0]  dirs_q;
  reg  [31:0] sync1_q, sync2_q;
  wire [31:0] raw_in = {8'd0, ui_in, 1'b0, pins_q[14:8], uio_in};

  assign uio_out = pins_q[7:0];
  assign uio_oe  = dirs_q;
  assign uo_lane = pins_q[14:8];

  // ------------------------------------------------- IRQ flags, FDEBUG
  reg [7:0] irq_q;
  reg [5:0] fdebug_q;

  // ------------------------------------------------- FIFOs
  wire [31:0] txf_head, rxf_rdata;
  wire        txf_empty, txf_full, rxf_full;
  wire [2:0]  txf_level, rxf_level;
  wire [1:0]  txf_rd, rxf_rd;
  wire [127:0] txf_store, rxf_store;
  wire        lane_txf_pop, lane_rxf_push;
  wire [31:0] lane_rxf_wdata;

  nandseq_fifo #(.W(32)) txf (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .push(txf_push), .wdata(txf_wdata), .pop(lane_txf_pop), .rdata(txf_head),
      .empty(txf_empty), .full(txf_full), .level(txf_level), .rd_ptr(txf_rd), .storage(txf_store)
  );

  nandseq_fifo #(.W(32)) rxf (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .push(lane_rxf_push), .wdata(lane_rxf_wdata), .pop(rxf_pop), .rdata(rxf_rdata),
      .empty(rxf_empty), .full(rxf_full), .level(rxf_level), .rd_ptr(rxf_rd), .storage(rxf_store)
  );

  assign rxf_head = rxf_empty ? 32'd0 : rxf_rdata;

  // ------------------------------------------------- the lane
  wire [31:0] pin_mask, pin_data, dir_mask, dir_data;
  wire [7:0]  irq_set, irq_clr;
  wire [5:0]  lane_fd;
  wire        stalled, exec_valid;
  wire [4:0]  delay;
  wire [31:0] x, y, isr, osr;
  wire [5:0]  isr_count, osr_count;
  wire [15:0] exec_latch;
  wire        force_ok = force_we && !en_q;

  nandseq_lane #(.LANE_ID(2'd0)) lane0 (
      .clk(clk), .rst_n(rst_n), .tick(tick), .restart(restart),
      .force_valid(force_ok), .force_instr(force_instr),
      .side_en(side_en), .side_pindir(side_pindir), .jmp_pin(jmp_pin), .wrap_top(wrap_top),
      .wrap_bottom(wrap_bottom), .status_sel(status_sel), .status_n(status_n),
      .pull_thresh(pull_thresh), .push_thresh(push_thresh), .out_right(out_right), .in_right(in_right),
      .autopull(autopull), .autopush(autopush), .in_count(in_count), .sideset_count(sideset_count),
      .set_count(set_count), .out_count(out_count), .in_base(in_base), .sideset_base(sideset_base),
      .set_base(set_base), .out_base(out_base),
      .pc(pc), .imem_rdata(imem[pc]),
      .txf_level(txf_level), .txf_head(txf_head), .txf_pop(lane_txf_pop),
      .rxf_level(rxf_level), .rxf_push(lane_rxf_push), .rxf_wdata(lane_rxf_wdata),
      .pins_in(sync2_q), .pin_mask(pin_mask), .pin_data(pin_data), .dir_mask(dir_mask), .dir_data(dir_data),
      .irq_q(irq_q), .irq_set(irq_set), .irq_clr(irq_clr),
      .fdebug_set(lane_fd), .stalled(stalled), .exec_valid(exec_valid), .delay(delay),
      .x(x), .y(y), .isr(isr), .osr(osr), .isr_count(isr_count), .osr_count(osr_count),
      .exec_latch(exec_latch)
  );

  // ------------------------------------------------- state updates
  wire [5:0] fd_set = lane_fd
                    | ({5'd0, txf_push && txf_full && !lane_txf_pop} << FD_TXOVER)
                    | ({5'd0, (rxf_pop && rxf_empty) || rxf_under} << FD_RXUNDER)
                    | ({5'd0, force_we && en_q} << FD_FORCE_ERR);
  wire [7:0] host_irq_clr = (bus_we && bus_addr == REG_IRQ) ? bus_wdata[7:0] : 8'd0;
  wire [7:0] host_irq_set = (bus_we && bus_addr == REG_IRQ_FORCE) ? bus_wdata[7:0] : 8'd0;
  wire [5:0] host_fd_clr  = (bus_we && bus_addr == REG_FDEBUG) ? bus_wdata[5:0] : 6'd0;

  integer i;
  always @(posedge clk) begin
    if (!rst_n) begin
      en_q        <= 1'b0;
      clkdiv_q    <= 16'd1;
      execctrl_q  <= 31'h0001_F000;
      shiftctrl_q <= 32'h000C_0000;
      pinctrl_q   <= 32'h1400_0000;
      div_q       <= 16'd0;
      pins_q      <= 15'd0;
      dirs_q      <= 8'd0;
      sync1_q     <= 32'd0;
      sync2_q     <= 32'd0;
      irq_q       <= 8'd0;
      fdebug_q    <= 6'd0;
      for (i = 0; i < 32; i = i + 1) imem[i] <= 16'd0;
    end else begin
      // lane results; a RESTART edge discards them (10.2)
      if (!restart) begin
        pins_q <= (pins_q & ~pin_mask[14:0]) | (pin_data[14:0] & pin_mask[14:0]);
        dirs_q <= (dirs_q & ~dir_mask[7:0]) | (dir_data[7:0] & dir_mask[7:0]);
      end
      irq_q <= (irq_q & ~((restart ? 8'd0 : irq_clr) | host_irq_clr)) | (restart ? 8'd0 : irq_set) | host_irq_set;
      fdebug_q <= restart ? 6'd0 : ((fdebug_q | fd_set) & ~host_fd_clr);

      // divider
      if (restart || div_restart) div_q <= 16'd0;
      else if (en_q)              div_q <= div_wrap ? 16'd0 : div_q + 16'd1;

      // host writes
      if (imem_we) imem[imem_waddr] <= imem_wdata;
      if (bus_we) begin
        case (bus_addr)
          REG_CTRL:      en_q        <= bus_wdata[0];
          REG_CLKDIV:    clkdiv_q    <= bus_wdata[31:16];
          REG_EXECCTRL:  execctrl_q  <= bus_wdata[30:0] & 31'h7F01_FFFF;
          REG_SHIFTCTRL: shiftctrl_q <= bus_wdata & 32'h3FFF_001F;
          REG_PINCTRL:   pinctrl_q   <= bus_wdata;
          default: ;
        endcase
      end

      // input synchronizer
      sync1_q <= raw_in;
      sync2_q <= sync1_q;
    end
  end

  // ------------------------------------------------- register reads
  always @(*) begin
    case (bus_raddr)
      REG_CTRL:      bus_rdata = {31'd0, en_q};
      REG_CLKDIV:    bus_rdata = {clkdiv_q, 16'd0};
      REG_EXECCTRL:  bus_rdata = {stalled, execctrl_q[30:0]};
      REG_SHIFTCTRL: bus_rdata = shiftctrl_q;
      REG_PINCTRL:   bus_rdata = pinctrl_q;
      REG_IRQ,
      REG_IRQ_FORCE: bus_rdata = {24'd0, irq_q};
      REG_FSTAT:     bus_rdata = {8'd0, delay, exec_valid, stalled, en_q, 1'b0, rxf_level, 1'b0, txf_level, 3'd0, pc};
      REG_FDEBUG:    bus_rdata = {26'd0, fdebug_q};
      REG_ID:        bus_rdata = ID_VALUE;
      REG_X:         bus_rdata = x;
      REG_Y:         bus_rdata = y;
      REG_ISR:       bus_rdata = isr;
      REG_OSR:       bus_rdata = osr;
      REG_SHIFTCNT:  bus_rdata = {18'd0, osr_count, 2'd0, isr_count};
      default:       bus_rdata = 32'd0;
    endcase
  end

  // status byte on MISO: TXOVER, stalled, EN, ILLEGAL, RX not empty, TX level
  assign status_byte = {fdebug_q[FD_TXOVER], stalled, en_q, fdebug_q[4], !rxf_empty, txf_level};

  assign dbg_state = {en_q, pc, delay, stalled, exec_valid, exec_latch, x, y, isr, isr_count, osr, osr_count,
                      div_q, pins_q, dirs_q, irq_q, fdebug_q, txf_level, txf_rd, txf_store,
                      rxf_level, rxf_rd, rxf_store};

  wire _unused = &{1'b0, txf_empty, rxf_full, pin_mask[31:15], pin_data[31:15], dir_mask[31:8], dir_data[31:8]};

endmodule
