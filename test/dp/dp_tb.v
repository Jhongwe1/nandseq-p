/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The whole chip, for test_lockstep.py. uio_in is the pad: a pin that the chip drives reads back its own level.
 * Five vectors show the inside, so that the test reads the whole state with five accesses on a clock cycle.
 * Their layouts are in test_lockstep.py.
 */
`default_nettype none
`timescale 1ns / 1ps

module dp_tb #(
    parameter integer LANES  = 4,
    parameter integer BUF_AW = 10
) ();
  reg        clk, rst_n;
  reg  [7:0] ui_in, uio_ext;
  wire [7:0] uo_out, uio_out, uio_oe;
  wire [7:0] uio_in = (uio_oe & uio_out) | (~uio_oe & uio_ext);

  tt_um_jhongwe1_nandseq #(.LANES(LANES), .BUF_AW(BUF_AW)) chip (
      .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(1'b1), .clk(clk), .rst_n(rst_n));

  wire [752 + 601 * LANES - 1:0] core = chip.dbg_state;

  // what the host does on the next edge
  wire [6:0] host = {chip.host.host_we, chip.host.host_pop, chip.host.rd_valid_q, chip.host.host_stop,
                     chip.dp.g_buf.r_sel, chip.host.idx_q[1:0]};
  // what the host port's flip-flops hold: what reaches the chip on the next edge, and what the host reads
  wire [161:0] port = {chip.bus_we, chip.bus_addr, chip.bus_wdata, chip.rx_pop, chip.rx_under, chip.rx_lane,
                       chip.hb_req, chip.hb_we, chip.hb_addr, chip.hb_wdata, chip.dp_stop, chip.hb_rdata, chip.dp_rdata,
                       chip.bus_raddr};
  // the SRAM's inputs: what the last edge asked of BUF
  wire [9:0]   addr = chip.dp.g_buf.addr_q;
  wire [43:0]  sram = {chip.dp.g_buf.men_q, chip.dp.g_buf.wen_q, addr, chip.dp.g_buf.din_q};
  // the units
  wire [303:0] units = {chip.dp.g_buf.run, chip.dp.g_buf.script.pc_q, chip.dp.g_buf.script.rp_q,
                        chip.dp.g_buf.feed_busy, chip.dp.g_buf.feed.word_q, chip.dp.g_buf.feed.ptr_q,
                        chip.dp.g_buf.feed.count_q,
                        chip.dp.g_buf.drain_busy, chip.dp.g_buf.drain.ref_q, chip.dp.g_buf.drain.ptr_q,
                        chip.dp.g_buf.drain.count_q,
                        chip.dp.g_buf.check_count, chip.dp.g_buf.check_first,
                        chip.dp.g_buf.sniff.poly_q, chip.dp.g_buf.sniff.crc_q, chip.dp.g_buf.sniff.high_first_q,
                        chip.dp.g_buf.sniff.lsb_first_q,
                        chip.dp.g_buf.trace_q, chip.dp.g_buf.timeout_q, chip.dp.g_buf.bad_q, chip.dp.g_buf.lost_q};
endmodule
