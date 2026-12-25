/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P core, sections 1 to 13 of docs/isa.md: the shared 32-word
 * instruction memory, LANES lanes (nandseq_lane), the pin registers, the
 * input synchronizer, the IRQ flags, the storage extensions (timestamp, WAIT
 * timeout switches, trigger, match, CRC engine; section 9) and the register
 * map. It is the core of v1.2, but for the number in ID (formal/core_v12.sh).
 * Register indexes are RP2040 PIO's register offsets divided by 4, so values the
 * Pico SDK computes are written unchanged. The host and the data plane reach the
 * core through one simple synchronous bus (one write and one RX pop per cycle at
 * most), which nandseq_host_spi drives on the chip and a test bench drives in the
 * differential test. sw/nandseq/iss.py (class Core) models this module edge by
 * edge.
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
    input  wire        rx_pop,          // pop the RX head of rx_lane (the host has read it, or DRAIN is done with it)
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

    // for the data plane (nandseq_dp.v): the IRQ flags, and the oldest word in each lane's RX FIFO, lane 0 in
    // 31:0, which is 0 when the FIFO is empty
    output wire [7:0]  irq_flags,
    output wire [127:0] rx_heads,

    // whole state, for the differential tests only (unused on the chip)
    output wire [752 + 601 * LANES - 1:0] dbg_state
);

  localparam [7:0] REG_CTRL = 8'd0, REG_FSTAT = 8'd1, REG_FDEBUG = 8'd2, REG_FLEVEL = 8'd3,
                   REG_TXF0 = 8'd4, REG_RXF0 = 8'd8, REG_IRQ = 8'd12, REG_IRQ_FORCE = 8'd13,
                   REG_DBG_PADOUT = 8'd15, REG_DBG_PADOE = 8'd16, REG_DBG_CFGINFO = 8'd17,
                   REG_INSTR_MEM0 = 8'd18, REG_SM0 = 8'd50, REG_ID = 8'h80, REG_NSDEBUG = 8'h81,
                   REG_PAD_OEINV = 8'h82, REG_TS = 8'h83, REG_NSCTRL = 8'h84, REG_TRIG_CTRL = 8'h85,
                   REG_TRIG_DELAY = 8'h86, REG_TRIG_WIDTH = 8'h87, REG_MATCH_CTRL = 8'h88,
                   REG_CRC_CTRL = 8'h89, REG_CRC = 8'h8A, REG_LANE_DBG0 = 8'h90;
  localparam [31:0] ID_VALUE = 32'h4E53_0200;
  localparam [2:0]  T_OFF = 3'd0, T_ARMED = 3'd1, T_DELAY = 3'd2, T_PULSE = 3'd3, T_DONE = 3'd4;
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
  reg  [7:0]  irq_q;

  // ------------------------------------------------- storage extensions: state (section 9)
  reg  [31:0] ts_q;               // 9.1: clock edges since reset
  reg  [3:0]  nsctrl_q;           // 9.2: WAIT_TIMEOUT, one bit per lane
  reg  [11:0] trig_ctrl_q;        // 9.3: ARM 0, FLAG 6:4, PIN 10:8, INVERT 11 (the other bits are 0)
  reg  [23:0] trig_delay_q, trig_width_q, trig_cnt_q;
  reg  [2:0]  trig_state_q;
  reg  [31:0] match_ctrl_q;       // 9.4
  reg         match_last_q;       // the strobe pin on the edge before
  reg  [3:0]  crc_ctrl_q;         // 9.5: EN 0, LANE 2:1, OUT 3
  reg  [31:0] crc_q;              // the CRC register; the host reads ~crc_q
  reg         crc_valid_q;        // crc_byte_q is folded in on the next edge
  reg  [7:0]  crc_byte_q;

  // Every output pin is a flip-flop, with no logic behind it (section 4). Its next value is worked out from
  // the next state. A decoder behind the state registers has the right level in every cycle, and still
  // glitches: when the trigger goes from armed (001) to delay (010) two bits change, and if bit 1 is
  // the faster one the pin sees pulse (011) for a moment. That pin cuts a power supply.
  reg  [6:0]  uo_q;               // pins 14:8: the lanes' level, or the trigger's on its pin (9.3)
  reg  [7:0]  oe_q;               // dirs_q ^ oeinv_q

  wire [31:0] raw_in = {8'd0, ui_in, 1'b0, uo_q, uio_in};    // lanes read their outputs back

  assign uio_out = pins_q[7:0];
  assign uio_oe  = oe_q;
  assign uo_lane = uo_q;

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
  wire [600:0] l_dbg [0:LANES-1];
  wire        l_tap_in [0:LANES-1], l_tap_out [0:LANES-1];
  wire [7:0]  l_tap_byte [0:LANES-1];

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
          .pins_in(sync2_q), .irq_q(irq_q), .ts(ts_q), .wait_timeout(nsctrl_q[g]),
          .pin_mask(l_pmask[g]), .pin_data(l_pdata[g]), .dir_mask(l_dmask[g]), .dir_data(l_ddata[g]),
          .irq_set(l_iset[g]), .irq_clr(l_iclr[g]),
          .tap_in(l_tap_in[g]), .tap_out(l_tap_out[g]), .tap_byte(l_tap_byte[g]),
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

  // ------------------------------------------------- storage extensions: next state (section 9)
  // Every decision uses the state from before the edge; a host write to a unit's register wins.
  wire wr_trig = bus_we && bus_addr == REG_TRIG_CTRL;

  // 9.3 trigger: armed -> (flag FLAG set) -> delay -> pulse (clears FLAG) -> done
  reg  [2:0]  trig_state_n;
  reg  [23:0] trig_cnt_n;
  reg         trig_clr;
  always @(*) begin
    trig_state_n = trig_state_q;
    trig_cnt_n   = trig_cnt_q;
    trig_clr     = 1'b0;
    case (trig_state_q)
      T_ARMED: if (irq_q[trig_ctrl_q[6:4]]) begin
        trig_state_n = T_DELAY;
        trig_cnt_n   = trig_delay_q;
      end
      T_DELAY: if (trig_cnt_q == 24'd0) begin
        trig_state_n = T_PULSE;
        trig_cnt_n   = trig_width_q;
        trig_clr     = 1'b1;
      end else begin
        trig_cnt_n = trig_cnt_q - 24'd1;
      end
      T_PULSE: if (trig_width_q != 24'd0) begin       // WIDTH 0 holds the pulse
        if (trig_cnt_q == 24'd1) trig_state_n = T_DONE;
        trig_cnt_n = trig_cnt_q - 24'd1;
      end
      default: ;                                       // off and done stay
    endcase
    if (wr_trig) begin
      trig_state_n = bus_wdata[0] ? T_ARMED : T_OFF;
      trig_cnt_n   = 24'd0;
      trig_clr     = 1'b0;
    end
  end

  // The trigger's pin wins over the lanes' level
  wire [11:0] trig_ctrl_n  = wr_trig ? (bus_wdata[11:0] & 12'hF71) : trig_ctrl_q;
  wire        trig_level_n = (trig_state_n == T_PULSE) ^ trig_ctrl_n[11];
  wire [6:0]  trig_sel_n   = (trig_ctrl_n[10:8] == 3'd7) ? 7'd0 : (7'd1 << trig_ctrl_n[10:8]);
  wire [7:0]  oeinv_n      = (bus_we && bus_addr == REG_PAD_OEINV) ? bus_wdata[7:0] : oeinv_q;

  // 9.4 match: an edge of the strobe pin, the qualifier at its level, pins 7:0 equal to the pattern
  wire       m_strobe = sync2_q[match_ctrl_q[8:4]];
  wire       m_hit    = match_ctrl_q[0] && m_strobe != match_last_q && m_strobe == !match_ctrl_q[9]
                     && sync2_q[match_ctrl_q[14:10]] == match_ctrl_q[15]
                     && ((sync2_q[7:0] ^ match_ctrl_q[23:16]) & match_ctrl_q[31:24]) == 8'd0;

  // 9.5 CRC engine: the selected lane's byte goes into a one-byte stage and is folded in on the next
  // edge. CRC-32C, reflected: polynomial 0x82F63B78, least significant bit first.
  function automatic [31:0] crc32c_byte(input [31:0] c, input [7:0] d);
    integer i;
    reg [31:0] v;
    begin
      v = c ^ {24'd0, d};
      for (i = 0; i < 8; i = i + 1) v = (v >> 1) ^ (v[0] ? 32'h82F6_3B78 : 32'd0);
      crc32c_byte = v;
    end
  endfunction

  wire [3:0]  tap_in_v, tap_out_v;    // padded to four lanes; a lane restarted on this edge has none
  wire [31:0] tap_byte_v;
  generate
    for (g = 0; g < 4; g = g + 1) begin : tap
      if (g < LANES) begin : on
        assign tap_in_v[g]          = l_tap_in[g] && !restart[g];
        assign tap_out_v[g]         = l_tap_out[g] && !restart[g];
        assign tap_byte_v[8 * g +: 8] = l_tap_byte[g];
      end else begin : off
        assign tap_in_v[g]          = 1'b0;
        assign tap_out_v[g]         = 1'b0;
        assign tap_byte_v[8 * g +: 8] = 8'd0;
      end
    end
  endgenerate
  wire [1:0]  crc_lane = crc_ctrl_q[2:1];
  wire        crc_tap  = crc_ctrl_q[0] && (crc_ctrl_q[3] ? tap_out_v[crc_lane] : tap_in_v[crc_lane]);

  // ------------------------------------------------- shared state updates
  // Pins: lanes in order, so the highest-numbered lane wins a pin written by several (5.8).
  reg [14:0] pins_n;
  reg [7:0]  dirs_n;
  reg [7:0]  irq_set_all, irq_clr_all;
  integer k;
  always @(*) begin
    pins_n = pins_q;
    dirs_n = dirs_q;
    irq_set_all = ((bus_we && bus_addr == REG_IRQ_FORCE) ? bus_wdata[7:0] : 8'd0)
                | (m_hit ? (8'd1 << match_ctrl_q[3:1]) : 8'd0);
    irq_clr_all = ((bus_we && bus_addr == REG_IRQ) ? bus_wdata[7:0] : 8'd0)
                | (trig_clr ? (8'd1 << trig_ctrl_q[6:4]) : 8'd0);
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
      uo_q    <= 7'd0;
      oe_q    <= 8'd0;
      sync1_q <= 32'd0;
      sync2_q <= 32'd0;
      irq_q   <= 8'd0;
      ts_q         <= 32'd0;
      nsctrl_q     <= 4'd0;
      trig_ctrl_q  <= 12'h700;          // PIN 7: the trigger drives no pin
      trig_delay_q <= 24'd0;
      trig_width_q <= 24'd0;
      trig_state_q <= T_OFF;
      trig_cnt_q   <= 24'd0;
      match_ctrl_q <= 32'd0;
      match_last_q <= 1'b0;
      crc_ctrl_q   <= 4'd0;
      crc_q        <= 32'hFFFF_FFFF;    // the CRC of nothing reads 0
      crc_valid_q  <= 1'b0;
      crc_byte_q   <= 8'd0;
    end else begin
      pins_q  <= pins_n;
      dirs_q  <= dirs_n;
      irq_q   <= (irq_q & ~irq_clr_all) | irq_set_all;      // set wins (5.8)
      oeinv_q <= oeinv_n;
      uo_q    <= (pins_n[14:8] & ~trig_sel_n) | ({7{trig_level_n}} & trig_sel_n);
      oe_q    <= dirs_n ^ oeinv_n;
      sync1_q <= raw_in;
      sync2_q <= sync1_q;
      ts_q    <= ts_q + 32'd1;
      if (bus_we && bus_addr == REG_NSCTRL)     nsctrl_q     <= bus_wdata[3:0];
      trig_ctrl_q  <= trig_ctrl_n;
      if (bus_we && bus_addr == REG_TRIG_DELAY) trig_delay_q <= bus_wdata[23:0];
      if (bus_we && bus_addr == REG_TRIG_WIDTH) trig_width_q <= bus_wdata[23:0];
      trig_state_q <= trig_state_n;
      trig_cnt_q   <= trig_cnt_n;
      if (bus_we && bus_addr == REG_MATCH_CTRL) match_ctrl_q <= bus_wdata;
      match_last_q <= m_strobe;
      if (bus_we && bus_addr == REG_CRC_CTRL)   crc_ctrl_q   <= bus_wdata[3:0];
      if (bus_we && bus_addr == REG_CRC)        crc_q        <= ~bus_wdata;
      else if (crc_valid_q)                     crc_q        <= crc32c_byte(crc_q, crc_byte_q);
      crc_valid_q <= crc_tap;
      if (crc_tap) crc_byte_q <= tap_byte_v[{crc_lane, 3'd0} +: 8];
    end
  end

  // ------------------------------------------------- register reads
  // Per-lane views, padded to four lanes. A lane that is not there reads as stopped, empty and TX full (14.2, L2)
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
        assign rx_heads[32 * g +: 32] = l_rxhead[g];
      end else begin : off
        assign en_v[g] = 1'b0;
        assign txfull_v[g] = 1'b1;
        assign txempty_v[g] = 1'b1;
        assign rxfull_v[g] = 1'b0;
        assign rxempty_v[g] = 1'b1;
        assign {fd_forceerr[g], fd_illegal[g], fd_rxstall[g], fd_rxunder[g], fd_txover[g], fd_txstall[g]} = 6'd0;
        assign flevel_v[8 * g +: 8] = 8'd0;
        assign rx_heads[32 * g +: 32] = 32'd0;
      end
    end
  endgenerate

  assign irq_flags   = irq_q;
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
      REG_TS:          bus_rdata = ts_q;
      REG_NSCTRL:      bus_rdata = {28'd0, nsctrl_q};
      REG_TRIG_CTRL:   bus_rdata = {13'd0, trig_state_q, 4'd0, trig_ctrl_q};
      REG_TRIG_DELAY:  bus_rdata = {8'd0, trig_delay_q};
      REG_TRIG_WIDTH:  bus_rdata = {8'd0, trig_width_q};
      REG_MATCH_CTRL:  bus_rdata = match_ctrl_q;
      REG_CRC_CTRL:    bus_rdata = {28'd0, crc_ctrl_q};
      REG_CRC:         bus_rdata = ~crc_q;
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
      assign dbg_state[601 * g +: 601] = l_dbg[g];
    end
  endgenerate
  assign dbg_state[601 * LANES +: 752] = {imem_flat, pins_q, dirs_q, oeinv_q, irq_q, ts_q, nsctrl_q,
                                          trig_ctrl_q, trig_delay_q, trig_width_q, trig_state_q,
                                          trig_cnt_q, match_ctrl_q, match_last_q, crc_ctrl_q, crc_q,
                                          crc_valid_q, crc_byte_q};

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

  // P4: quiet until told. Until a lane is enabled, an instruction is forced, a pad's output enable is
  // inverted or the trigger is set up, no bidirectional pin is driven and every output pin stays 0.
  reg f_force;
  always @(*) begin
    f_force = 1'b0;
    for (k = 0; k < LANES; k = k + 1)
      if (bus_addr == REG_SM0 + 8'd6 * k[7:0] + 8'd4) f_force = 1'b1;
  end
  wire f_wakes = bus_we && ((bus_addr == REG_CTRL && bus_wdata[3:0] != 4'd0) || bus_addr == REG_PAD_OEINV || f_force
                            || bus_addr == REG_TRIG_CTRL);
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
  always @(*) if (f_past_valid && !f_awake) assert(trig_ctrl_q == 12'h700 && uo_lane == 7'd0);

  // P6: one cut per arming. Once the trigger's pulse has ended, the trigger stays done, its pin inactive,
  // until the host or a script writes TRIG_CTRL: a lane program that loops cannot cut power twice.
  reg f_cut_ended = 1'b0;
  always @(posedge clk) begin
    if (!rst_n || wr_trig)                                 f_cut_ended <= 1'b0;
    else if (trig_state_q == T_PULSE && trig_state_n != T_PULSE) f_cut_ended <= 1'b1;
  end
  always @(*) if (f_past_valid) assert(trig_state_q <= T_DONE);
  always @(*) if (f_past_valid && rst_n && f_cut_ended) assert(trig_state_q == T_DONE);
  always @(*) if (f_past_valid && rst_n) cover(f_cut_ended);

  // P6 at the pin: the flip-flops behind the output pins always hold what the registers of sections 4
  // and 9.3 ask for, so the pin shows the pulse state and nothing else.
  wire [6:0] f_trig_sel = (trig_ctrl_q[10:8] == 3'd7) ? 7'd0 : (7'd1 << trig_ctrl_q[10:8]);
  always @(*) if (f_past_valid) assert(uo_q == ((trig_state_q == T_PULSE) ^ trig_ctrl_q[11]
                                                ? pins_q[14:8] | f_trig_sel : pins_q[14:8] & ~f_trig_sel));
  always @(*) if (f_past_valid) assert(oe_q == (dirs_q ^ oeinv_q));

  // the proofs are not vacuous: a program can be loaded and fetched, and a pin can be driven
  always @(*) if (f_past_valid && rst_n) cover(l_ir[0] != 16'd0);
  always @(*) if (f_past_valid && rst_n) cover(uio_oe != 8'd0);
`endif

endmodule
