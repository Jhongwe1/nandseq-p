/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P core, ISA v1.1 (docs/isa.md): the shared 32-word instruction
 * memory, LANES lanes (nandseq_lane), the pin registers, the input
 * synchronizer, the IRQ flags and the register map. Register indexes are the
 * RP2040 PIO register offsets divided by 4, so values the Pico SDK computes
 * are written unchanged. The host reaches the core through a simple
 * synchronous bus (one write and one RX pop per cycle at most), which the SPI
 * target in nandseq_host_spi drives on the chip and a test bench drives in
 * the differential test. sw/nandseq/iss.py (class Core) models this module
 * edge by edge.
 */

`default_nettype none

module nandseq_core #(
    parameter integer LANES = 4          // 1 to 4
) (
    input  wire        clk,
    input  wire        rst_n,

    // host bus
    input  wire        bus_we,
    input  wire [7:0]  bus_addr,
    input  wire [31:0] bus_wdata,
    input  wire [7:0]  bus_raddr,
    output reg  [31:0] bus_rdata,
    input  wire        rx_pop,          // pop the RX head of rx_lane (the host has read it)
    input  wire        rx_under,        // the host read rx_lane's RX FIFO while it was empty
    input  wire [1:0]  rx_lane,
    output wire [3:0]  rx_nonempty,
    output wire [7:0]  status_byte,

    // pins
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,
    output wire [7:0]  uio_out,
    output wire [7:0]  uio_oe,
    output wire [6:0]  uo_lane,

    // whole state, for the differential test only (unused on the chip)
    output wire [551 + 584 * LANES - 1:0] dbg_state
);

  localparam [7:0] REG_CTRL = 8'd0, REG_FSTAT = 8'd1, REG_FDEBUG = 8'd2, REG_FLEVEL = 8'd3,
                   REG_TXF0 = 8'd4, REG_RXF0 = 8'd8, REG_IRQ = 8'd12, REG_IRQ_FORCE = 8'd13,
                   REG_DBG_PADOUT = 8'd15, REG_DBG_PADOE = 8'd16, REG_DBG_CFGINFO = 8'd17,
                   REG_INSTR_MEM0 = 8'd18, REG_SM0 = 8'd50, REG_ID = 8'h80, REG_NSDEBUG = 8'h81,
                   REG_PAD_OEINV = 8'h82, REG_LANE_DBG0 = 8'h90;
  localparam [31:0] ID_VALUE = 32'h4E53_0101;
  localparam [3:0]  NLANES = LANES[3:0];

  // ------------------------------------------------- instruction memory
  // 32 words of 16 flops (docs/isa.md D3). Each word is a register with its own write enable, so
  // its reset is the flops' asynchronous reset (project.v), not a memory with a reset port.
  wire         imem_we    = bus_we && bus_addr >= REG_INSTR_MEM0 && bus_addr < REG_INSTR_MEM0 + 8'd32;
  wire [4:0]   imem_waddr = bus_addr[4:0] - REG_INSTR_MEM0[4:0];
  wire [511:0] imem_flat;                         // word w at [16 w +: 16]

  genvar w;
  generate
    for (w = 0; w < 32; w = w + 1) begin : imem
      reg [15:0] word_q;
      always @(posedge clk or negedge rst_n) begin
        if (!rst_n)                               word_q <= 16'd0;
        else if (imem_we && imem_waddr == w[4:0]) word_q <= bus_wdata[15:0];
      end
      assign imem_flat[16 * w +: 16] = word_q;
    end
  endgenerate

  // ------------------------------------------------- pins and synchronizer (section 4)
  reg  [14:0] pins_q;
  reg  [7:0]  dirs_q;
  reg  [7:0]  oeinv_q;            // PAD_OEINV: inverts uio_oe per pin, as RP2040's GPIO OEOVER can
  reg  [31:0] sync1_q, sync2_q;
  wire [31:0] raw_in = {8'd0, ui_in, 1'b0, pins_q[14:8], uio_in};

  assign uio_out = pins_q[7:0];
  assign uio_oe  = dirs_q ^ oeinv_q;
  assign uo_lane = pins_q[14:8];

  reg  [7:0]  irq_q;

  // ------------------------------------------------- host write decode
  wire        wr_ctrl = bus_we && bus_addr == REG_CTRL;
  wire [3:0]  restart = wr_ctrl ? bus_wdata[7:4] : 4'd0;

  // ------------------------------------------------- lanes
  wire [4:0]  fetch_addr  [0:LANES-1];
  wire [15:0] fetch_data  [0:LANES-1];
  wire [31:0] l_pmask [0:LANES-1], l_pdata [0:LANES-1], l_dmask [0:LANES-1], l_ddata [0:LANES-1];
  wire [7:0]  l_iset  [0:LANES-1], l_iclr [0:LANES-1];
  wire        l_en    [0:LANES-1];
  wire [31:0] l_clkdiv [0:LANES-1], l_execctrl [0:LANES-1], l_shiftctrl [0:LANES-1], l_pinctrl [0:LANES-1];
  wire [4:0]  l_pc    [0:LANES-1];
  wire [15:0] l_instr [0:LANES-1];
  /* verilator lint_off UNUSEDSIGNAL */
  wire [15:0] l_ir    [0:LANES-1];     // read only by the formal properties (P1)
  /* verilator lint_on UNUSEDSIGNAL */
  wire [31:0] l_x [0:LANES-1], l_y [0:LANES-1], l_isr [0:LANES-1], l_osr [0:LANES-1];
  wire [5:0]  l_ic [0:LANES-1], l_oc [0:LANES-1];
  wire [31:0] l_state [0:LANES-1];
  wire [15:0] l_div [0:LANES-1];
  wire [2:0]  l_txl [0:LANES-1], l_rxl [0:LANES-1];
  wire [31:0] l_rxhead [0:LANES-1];
  wire [5:0]  l_fd [0:LANES-1];
  wire [583:0] l_dbg [0:LANES-1];

  genvar g;
  generate
    for (g = 0; g < LANES; g = g + 1) begin : lane
      localparam [7:0] SM = REG_SM0 + 8'd6 * g;
      // FDEBUG (PIO layout) and NSDEBUG bits of this lane, in the lane's fdebug order
      wire [5:0] clr_fdebug = {6{bus_we && bus_addr == REG_FDEBUG}}
                            & {1'b0, 1'b0, bus_wdata[g], bus_wdata[8 + g], bus_wdata[16 + g], bus_wdata[24 + g]};
      wire [5:0] clr_nsdebug = {6{bus_we && bus_addr == REG_NSDEBUG}}
                             & {bus_wdata[8 + g], bus_wdata[g], 4'd0};

      nandseq_lane #(.LANE_ID(g[1:0])) u (
          .clk(clk), .rst_n(rst_n),
          .en_we(wr_ctrl), .en_val(bus_wdata[g]), .restart(restart[g]),
          .div_restart(wr_ctrl && bus_wdata[8 + g]),
          .wr_clkdiv(bus_we && bus_addr == SM), .wr_execctrl(bus_we && bus_addr == SM + 8'd1),
          .wr_shiftctrl(bus_we && bus_addr == SM + 8'd2), .wr_pinctrl(bus_we && bus_addr == SM + 8'd5),
          .force_we(bus_we && bus_addr == SM + 8'd4),
          .txf_push(bus_we && bus_addr == REG_TXF0 + g), .wdata(bus_wdata),
          .rxf_pop(rx_pop && rx_lane == g), .rxf_under(rx_under && rx_lane == g),
          .fdebug_clr(clr_fdebug | clr_nsdebug),
          .fetch_addr(fetch_addr[g]), .fetch_data(fetch_data[g]),
          .pins_in(sync2_q), .irq_q(irq_q),
          .pin_mask(l_pmask[g]), .pin_data(l_pdata[g]), .dir_mask(l_dmask[g]), .dir_data(l_ddata[g]),
          .irq_set(l_iset[g]), .irq_clr(l_iclr[g]),
          .en(l_en[g]), .clkdiv_reg(l_clkdiv[g]), .execctrl_reg(l_execctrl[g]),
          .shiftctrl_reg(l_shiftctrl[g]), .pinctrl_reg(l_pinctrl[g]), .pc(l_pc[g]), .instr_reg(l_instr[g]), .ir(l_ir[g]),
          .x(l_x[g]), .y(l_y[g]), .isr(l_isr[g]), .osr(l_osr[g]), .isr_count(l_ic[g]), .osr_count(l_oc[g]),
          .state_reg(l_state[g]), .div(l_div[g]), .txf_level(l_txl[g]), .rxf_level(l_rxl[g]),
          .rxf_head(l_rxhead[g]), .fdebug(l_fd[g]), .dbg_state(l_dbg[g])
      );

      // the instruction at the lane's next PC, with this edge's host write forwarded
      assign fetch_data[g] = (imem_we && imem_waddr == fetch_addr[g]) ? bus_wdata[15:0]
                                                                      : imem_flat[{fetch_addr[g], 4'd0} +: 16];
    end
  endgenerate

  // ------------------------------------------------- shared state updates
  // Pins: lanes in order, so the highest-numbered lane wins a pin written by several (5.8).
  reg [14:0] pins_n;
  reg [7:0]  dirs_n;
  reg [7:0]  irq_set_all, irq_clr_all;
  integer k;
  always @(*) begin
    pins_n = pins_q;
    dirs_n = dirs_q;
    irq_set_all = (bus_we && bus_addr == REG_IRQ_FORCE) ? bus_wdata[7:0] : 8'd0;
    irq_clr_all = (bus_we && bus_addr == REG_IRQ) ? bus_wdata[7:0] : 8'd0;
    for (k = 0; k < LANES; k = k + 1) begin
      if (!restart[k]) begin                           // a RESTART edge discards the lane's results
        pins_n = (pins_n & ~l_pmask[k][14:0]) | (l_pdata[k][14:0] & l_pmask[k][14:0]);
        dirs_n = (dirs_n & ~l_dmask[k][7:0]) | (l_ddata[k][7:0] & l_dmask[k][7:0]);
        irq_set_all = irq_set_all | l_iset[k];
        irq_clr_all = irq_clr_all | l_iclr[k];
      end
    end
  end

  always @(posedge clk or negedge rst_n) begin      // rst_n is asynchronous (project.v)
    if (!rst_n) begin
      pins_q  <= 15'd0;
      dirs_q  <= 8'd0;
      oeinv_q <= 8'd0;
      sync1_q <= 32'd0;
      sync2_q <= 32'd0;
      irq_q   <= 8'd0;
    end else begin
      pins_q  <= pins_n;
      dirs_q  <= dirs_n;
      irq_q   <= (irq_q & ~irq_clr_all) | irq_set_all;      // set wins (5.8)
      if (bus_we && bus_addr == REG_PAD_OEINV) oeinv_q <= bus_wdata[7:0];
      sync1_q <= raw_in;
      sync2_q <= sync1_q;
    end
  end

  // ------------------------------------------------- register reads
  // Per-lane views, padded to four lanes (a lane that does not exist reads as empty and stopped)
  wire [3:0] en_v, txfull_v, txempty_v, rxfull_v, rxempty_v;
  wire [3:0] fd_txstall, fd_txover, fd_rxunder, fd_rxstall, fd_illegal, fd_forceerr;
  wire [31:0] flevel_v;
  generate
    for (g = 0; g < 4; g = g + 1) begin : view
      if (g < LANES) begin : on
        assign en_v[g] = l_en[g];
        assign txfull_v[g] = l_txl[g] == 3'd4;
        assign txempty_v[g] = l_txl[g] == 3'd0;
        assign rxfull_v[g] = l_rxl[g] == 3'd4;
        assign rxempty_v[g] = l_rxl[g] == 3'd0;
        assign {fd_forceerr[g], fd_illegal[g], fd_rxstall[g], fd_rxunder[g], fd_txover[g], fd_txstall[g]} = l_fd[g];
        assign flevel_v[8 * g +: 8] = {1'b0, l_rxl[g], 1'b0, l_txl[g]};
      end else begin : off
        assign en_v[g] = 1'b0;
        assign txfull_v[g] = 1'b1;
        assign txempty_v[g] = 1'b1;
        assign rxfull_v[g] = 1'b0;
        assign rxempty_v[g] = 1'b1;
        assign {fd_forceerr[g], fd_illegal[g], fd_rxstall[g], fd_rxunder[g], fd_txover[g], fd_txstall[g]} = 6'd0;
        assign flevel_v[8 * g +: 8] = 8'd0;
      end
    end
  endgenerate

  assign rx_nonempty = ~rxempty_v;
  // MISO status byte: RX not empty for lanes 3..0, TX full for lanes 3..0
  assign status_byte = {~rxempty_v, txfull_v};

  wire [7:0] sm_off  = bus_raddr - REG_SM0;           // SMn registers: 50 + 6n + r
  wire [7:0] dbg_off = bus_raddr - REG_LANE_DBG0;     // lane debug: 0x90 + 8n + r
  integer s;
  always @(*) begin
    bus_rdata = 32'd0;
    case (bus_raddr)
      REG_CTRL:        bus_rdata = {28'd0, en_v};
      REG_FSTAT:       bus_rdata = {4'd0, txempty_v, 4'd0, txfull_v, 4'd0, rxempty_v, 4'd0, rxfull_v};
      REG_FDEBUG:      bus_rdata = {4'd0, fd_txstall, 4'd0, fd_txover, 4'd0, fd_rxunder, 4'd0, fd_rxstall};
      REG_FLEVEL:      bus_rdata = flevel_v;
      REG_IRQ:         bus_rdata = {24'd0, irq_q};
      REG_DBG_PADOUT:  bus_rdata = {17'd0, pins_q};
      REG_DBG_PADOE:   bus_rdata = {17'd0, 7'h7F, dirs_q};
      REG_DBG_CFGINFO: bus_rdata = {10'd0, 6'd32, 4'd0, NLANES, 2'd0, 6'd4};
      REG_ID:          bus_rdata = ID_VALUE;
      REG_NSDEBUG:     bus_rdata = {20'd0, fd_forceerr, 4'd0, fd_illegal};
      REG_PAD_OEINV:   bus_rdata = {24'd0, oeinv_q};
      default: ;
    endcase
    for (s = 0; s < LANES; s = s + 1) begin
      if (bus_raddr == REG_RXF0 + s[7:0]) bus_rdata = l_rxhead[s];
      if (sm_off == 8'd6 * s[7:0])        bus_rdata = l_clkdiv[s];
      if (sm_off == 8'd6 * s[7:0] + 8'd1) bus_rdata = l_execctrl[s];
      if (sm_off == 8'd6 * s[7:0] + 8'd2) bus_rdata = l_shiftctrl[s];
      if (sm_off == 8'd6 * s[7:0] + 8'd3) bus_rdata = {27'd0, l_pc[s]};
      if (sm_off == 8'd6 * s[7:0] + 8'd4) bus_rdata = {16'd0, l_instr[s]};
      if (sm_off == 8'd6 * s[7:0] + 8'd5) bus_rdata = l_pinctrl[s];
      if (dbg_off == 8'd8 * s[7:0])        bus_rdata = l_x[s];
      if (dbg_off == 8'd8 * s[7:0] + 8'd1) bus_rdata = l_y[s];
      if (dbg_off == 8'd8 * s[7:0] + 8'd2) bus_rdata = l_isr[s];
      if (dbg_off == 8'd8 * s[7:0] + 8'd3) bus_rdata = l_osr[s];
      if (dbg_off == 8'd8 * s[7:0] + 8'd4) bus_rdata = {18'd0, l_oc[s], 2'd0, l_ic[s]};
      if (dbg_off == 8'd8 * s[7:0] + 8'd5) bus_rdata = l_state[s];
      if (dbg_off == 8'd8 * s[7:0] + 8'd6) bus_rdata = {16'd0, l_div[s]};
    end
  end

  // ------------------------------------------------- differential-test view
  generate
    for (g = 0; g < LANES; g = g + 1) begin : dbg
      assign dbg_state[584 * g +: 584] = l_dbg[g];
    end
  endgenerate
  assign dbg_state[584 * LANES +: 551] = {imem_flat, pins_q, dirs_q, oeinv_q, irq_q};

`ifdef FORMAL
  // formal/core.sby proves these for every input sequence (k-induction); formal/README.md says why.
  reg f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @(*) if (!f_past_valid) assume(!rst_n);

  // P1: the prefetch is invisible. Each lane's prefetched word is the memory word at its PC.
  generate
    for (g = 0; g < LANES; g = g + 1) begin : f_prefetch
      always @(*) if (f_past_valid) assert(l_ir[g] == imem_flat[{l_pc[g], 4'd0} +: 16]);
    end
  endgenerate

  // P4: quiet until told. Until the host enables a lane, forces an instruction or inverts a pad's
  // output enable, no bidirectional pin is driven and every lane output stays 0.
  reg f_force;
  always @(*) begin
    f_force = 1'b0;
    for (k = 0; k < LANES; k = k + 1)
      if (bus_addr == REG_SM0 + 8'd6 * k[7:0] + 8'd4) f_force = 1'b1;
  end
  wire f_wakes = bus_we && ((bus_addr == REG_CTRL && bus_wdata[3:0] != 4'd0) || bus_addr == REG_PAD_OEINV || f_force);
  reg f_awake = 1'b0;
  always @(posedge clk) begin
    if (!rst_n) f_awake <= 1'b0;
    else if (f_wakes) f_awake <= 1'b1;
  end
  generate
    for (g = 0; g < LANES; g = g + 1) begin : f_quiet
      always @(*) if (f_past_valid && !f_awake) assert(!l_en[g]);
    end
  endgenerate
  always @(*) if (f_past_valid && !f_awake) assert(uio_oe == 8'd0 && pins_q == 15'd0);

  // the proofs are not vacuous: a program can be loaded and fetched, and a pin can be driven
  always @(*) if (f_past_valid && rst_n) cover(l_ir[0] != 16'd0);
  always @(*) if (f_past_valid && rst_n) cover(uio_oe != 8'd0);
`endif

endmodule
