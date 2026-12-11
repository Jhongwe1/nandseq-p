/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P top level, spike version: one lane, a 32-word instruction
 * memory and a 4-entry TX FIFO, loaded through an SPI target.
 *
 * Pins
 *   ui_in[0]  HOST_SCK     ui_in[1]  HOST_MOSI    ui_in[2]  HOST_CS_N
 *   ui_in[7:0] are also the lane's input pins (JMP PIN)
 *   uo_out[6:0] lane output pins 0-6               uo_out[7] HOST_MISO
 *   uio: unused in the spike (inputs)
 *
 * Status byte, returned on MISO during every SPI byte:
 *   [7] TX FIFO overflow (sticky)  [6] lane stalled on PULL  [5] lane enabled
 *   [4] illegal instruction seen (sticky)  [3] 0  [2:0] TX FIFO level
 */

`default_nettype none

module tt_um_jhongwe1_nandseq (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // ----------------------------------------------------------- host side
  wire        imem_we;
  wire [4:0]  imem_waddr;
  wire [15:0] imem_wdata;
  wire        txf_push;
  wire [7:0]  txf_wdata;
  wire [7:0]  ctrl, outcfg, setcfg, jmpcfg;
  wire [15:0] clkdiv;
  wire        restart;
  wire        miso;
  wire [7:0]  status;

  nandseq_host_spi host (
      .clk(clk), .rst_n(rst_n),
      .sck_in(ui_in[0]), .mosi_in(ui_in[1]), .cs_n_in(ui_in[2]), .miso(miso),
      .imem_we(imem_we), .imem_waddr(imem_waddr), .imem_wdata(imem_wdata),
      .txf_push(txf_push), .txf_wdata(txf_wdata),
      .ctrl(ctrl), .clkdiv(clkdiv), .outcfg(outcfg), .setcfg(setcfg), .jmpcfg(jmpcfg),
      .restart(restart), .status(status)
  );

  // ------------------------------------------------- instruction memory
  // 32 x 16 flip-flops with a defined reset value: after power-up or a
  // deselect the host reloads the program, and until then every word is
  // 0x0000 (JMP 0), so a lane enabled too early spins in place.
  reg [15:0] imem [0:31];
  wire [4:0] pc;
  integer i;
  always @(posedge clk) begin
    if (!rst_n) begin
      for (i = 0; i < 32; i = i + 1) imem[i] <= 16'd0;
    end else if (imem_we) begin
      imem[imem_waddr] <= imem_wdata;
    end
  end

  // ---------------------------------------------------------- TX FIFO
  wire [15:0] txf_rdata;
  wire        txf_empty, txf_full, txf_pop, txf_overflow;
  wire [2:0]  txf_level;

  nandseq_fifo #(.W(16)) txf (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .push(txf_push), .wdata({8'd0, txf_wdata}),
      .pop(txf_pop), .rdata(txf_rdata),
      .empty(txf_empty), .full(txf_full), .level(txf_level), .overflow(txf_overflow)
  );

  // ------------------------------------------------------------- lane
  wire [7:0] lane_pins;
  wire       lane_stalled, lane_illegal;

  nandseq_lane lane0 (
      .clk(clk), .rst_n(rst_n),
      .enable(ctrl[0]), .restart(restart), .clkdiv(clkdiv),
      .out_base(outcfg[2:0]), .out_count(outcfg[7:4]),
      .set_base(setcfg[2:0]), .set_count(setcfg[6:4]),
      .jmp_pin(jmpcfg[2:0]),
      .pc(pc), .instr(imem[pc]),
      .txf_empty(txf_empty), .txf_data(txf_rdata), .txf_pop(txf_pop),
      .pins_in(ui_in), .pins_out(lane_pins),
      .stalled(lane_stalled), .illegal(lane_illegal)
  );

  assign status  = {txf_overflow, lane_stalled, ctrl[0], lane_illegal, 1'b0, txf_level};

  // ------------------------------------------------------------- pins
  assign uo_out  = {miso, lane_pins[6:0]};
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, uio_in, txf_full, lane_pins[7], ctrl[7:1], outcfg[3],
                   setcfg[7], setcfg[3], jmpcfg[7:3], 1'b0};

endmodule
