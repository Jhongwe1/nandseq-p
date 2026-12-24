/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P top level, ISA v1.2 with four lanes (docs/isa.md, docs/info.md), and the v2 draft's
 * data plane (nandseq_dp.v): an SRAM, and the units that run a whole experiment out of it.
 *
 * Pins
 *   ui_in[0]  HOST_SCK    ui_in[1]  HOST_MOSI    ui_in[2]  HOST_CS_N
 *   ui_in[7:0]   lane pins 16-23 (inputs; 16-18 are also the host pins)
 *   uo_out[6:0]  lane pins 8-14 (outputs)           uo_out[7] HOST_MISO
 *   uio[7:0]     lane pins 0-7 (bidirectional, direction set by the lanes)
 */

`default_nettype none

module tt_um_jhongwe1_nandseq #(
    parameter integer LANES  = 4,
    parameter integer BUF_AW = 10     // BUF: 10 = 1024 words, 9 = 512, 0 = none (v1.2)
) (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  wire        bus_we, rx_pop, rx_under, miso;
  wire [7:0]  bus_addr, bus_raddr, status;
  wire [31:0] bus_wdata, bus_rdata, dp_rdata;
  wire [1:0]  rx_lane;
  wire [3:0]  rx_nonempty;
  wire [6:0]  uo_lane;
  wire [752 + 601 * LANES - 1:0] dbg_state;
  wire        hb_req, hb_we;
  wire [9:0]  hb_addr;
  wire [31:0] hb_wdata, hb_rdata;
  wire        dp_we, dp_we_ok, dp_pop, dp_pop_ok, dp_lock, dp_drain, dp_lost, dp_stop;
  wire [7:0]  dp_addr;
  wire [31:0] dp_wdata;
  wire [1:0]  dp_lane;

  // Reset (docs/isa.md 10.2). rst_n comes from the demo board's microcontroller and is not in
  // step with clk. It clears every flop at once through the flops' asynchronous reset pins, and
  // it is released on a clock edge, the second one after rst_n rises, so that no flop leaves
  // reset a cycle before another. The reset value never depends on a flop's D logic, so a
  // gate-level simulation cannot keep an X through reset either.
  reg  rst_meta_q, rst_core_q;      // two flops: the first may go metastable when rst_n rises
  wire rst_core_n = rst_core_q;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      rst_meta_q <= 1'b0;
      rst_core_q <= 1'b0;
    end else begin
      rst_meta_q <= 1'b1;
      rst_core_q <= rst_meta_q;
    end
  end

  nandseq_host_spi #(.HAS_BUF(BUF_AW != 0 ? 1 : 0)) host (
      .clk(clk), .rst_n(rst_core_n),
      .sck_in(ui_in[0]), .mosi_in(ui_in[1]), .cs_n_in(ui_in[2]), .miso(miso),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(bus_rdata | dp_rdata), .rx_pop(rx_pop), .rx_under(rx_under), .rx_lane(rx_lane),
      .rx_nonempty(rx_nonempty), .status(status),
      .hb_req(hb_req), .hb_we(hb_we), .hb_addr(hb_addr), .hb_wdata(hb_wdata), .hb_rdata(hb_rdata),
      .dp_we(dp_we), .dp_addr(dp_addr), .dp_wdata(dp_wdata), .dp_we_ok(dp_we_ok), .dp_pop(dp_pop),
      .dp_lane(dp_lane), .dp_pop_ok(dp_pop_ok), .dp_lock(dp_lock), .dp_drain(dp_drain), .dp_lost(dp_lost), .dp_stop(dp_stop)
  );

  // What the data plane sees of the core, besides `status`: the IRQ flags, and the oldest word in each
  // lane's RX FIFO. Both are on the debug bus, at the places nandseq_core.v and nandseq_lane.v give them, so
  // the core stays the file of v1.2. The multiplexer is nandseq_fifo.v's: synthesis finds that and keeps one.
  wire [7:0]   irq = dbg_state[601 * LANES + 201 +: 8];
  wire [127:0] rx_heads;
  genvar g;
  generate
    for (g = 0; g < 4; g = g + 1) begin : head
      if (g < LANES) begin : on
        wire [127:0] mem = dbg_state[601 * g + 17 +: 128];
        wire [1:0]   rd  = dbg_state[601 * g + 145 +: 2];
        assign rx_heads[32 * g +: 32] = (rd == 2'd0) ? mem[31:0] : (rd == 2'd1) ? mem[63:32]
                                      : (rd == 2'd2) ? mem[95:64] : mem[127:96];
      end else begin : off
        assign rx_heads[32 * g +: 32] = 32'd0;
      end
    end
  endgenerate

  nandseq_dp #(.BUF_AW(BUF_AW)) dp (
      .clk(clk), .rst_n(rst_core_n),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr), .bus_rdata(dp_rdata),
      .hb_req(hb_req), .hb_we(hb_we), .hb_addr(hb_addr), .hb_wdata(hb_wdata), .hb_rdata(hb_rdata),
      .dp_we(dp_we), .dp_addr(dp_addr), .dp_wdata(dp_wdata), .dp_we_ok(dp_we_ok), .dp_pop(dp_pop),
      .dp_lane(dp_lane), .dp_pop_ok(dp_pop_ok), .dp_lock(dp_lock), .dp_drain(dp_drain), .dp_lost(dp_lost), .dp_stop(dp_stop),
      .status(status), .irq(irq), .rx_heads(rx_heads), .pins({uo_lane, uio_oe, uio_out})
  );

  nandseq_core #(.LANES(LANES)) core (
      .clk(clk), .rst_n(rst_core_n),
      .bus_we(bus_we), .bus_addr(bus_addr), .bus_wdata(bus_wdata), .bus_raddr(bus_raddr),
      .bus_rdata(bus_rdata), .rx_pop(rx_pop), .rx_under(rx_under), .rx_lane(rx_lane),
      .rx_nonempty(rx_nonempty), .status_byte(status),
      .ui_in(ui_in), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe), .uo_lane(uo_lane),
      .dbg_state(dbg_state)
  );

  assign uo_out = {miso, uo_lane};

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, dbg_state, 1'b0};

endmodule
