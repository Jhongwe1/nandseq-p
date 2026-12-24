/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * P8: while a script runs, the host cannot change what the chip does on any cycle. Two copies of the host port
 * and the data plane run the same script from the same state, and their hosts send different things, whatever
 * they like except STOP. On every cycle until the script ends, nandseq_core gets the same writes and the same
 * pops from both. So it does the same, which is why one core is enough here: its outputs are inputs that both
 * copies share. (A lane program that reads pins 16-18, the host's own SPI pins, is outside of this.)
 *
 * The first state is any state in which a script runs, not only those a reset leads to.
 *
 * BUF is not modelled word by word. `at` is any one address, and the proof follows the word there in both
 * copies; a read of another address is assumed to return the same in both. As `at` can be every address, that
 * is the induction over time: words that are all equal before an access are all equal after it.
 */
module same_cycles (
    input wire         clk,
    input wire [1:0]   sck, mosi, cs_n,             // the two hosts
    input wire [1:0][31:0] core_rdata,              // each host reads registers of its own choice
    input wire [7:0]   status, irq,
    input wire [127:0] rx_heads,
    input wire [22:0]  pins
);
  logic [1:0]        bus_we, rx_pop, rx_under, hb_req, hb_we, dp_we, dp_we_ok, dp_pop, dp_pop_ok, dp_lock, dp_drain,
                     dp_lost, dp_stop, miso;
  logic [1:0][7:0]   bus_addr, bus_raddr, dp_addr;
  logic [1:0][31:0]  bus_wdata, dp_rdata, hb_wdata, hb_rdata, dp_wdata;
  logic [1:0][1:0]   rx_lane, dp_lane;
  logic [1:0][9:0]   hb_addr;
  genvar i;
  generate
    for (i = 0; i < 2; i = i + 1) begin : c
      nandseq_host_spi #(.HAS_BUF(1)) host (
          .clk, .rst_n(1'b1), .sck_in(sck[i]), .mosi_in(mosi[i]), .cs_n_in(cs_n[i]), .miso(miso[i]),
          .bus_we(bus_we[i]), .bus_addr(bus_addr[i]), .bus_wdata(bus_wdata[i]), .bus_raddr(bus_raddr[i]),
          .bus_rdata(core_rdata[i] | dp_rdata[i]), .rx_pop(rx_pop[i]), .rx_under(rx_under[i]), .rx_lane(rx_lane[i]),
          .rx_nonempty(status[7:4]), .status,
          .hb_req(hb_req[i]), .hb_we(hb_we[i]), .hb_addr(hb_addr[i]), .hb_wdata(hb_wdata[i]), .hb_rdata(hb_rdata[i]),
          .dp_we(dp_we[i]), .dp_addr(dp_addr[i]), .dp_wdata(dp_wdata[i]), .dp_we_ok(dp_we_ok[i]), .dp_pop(dp_pop[i]),
          .dp_lane(dp_lane[i]), .dp_pop_ok(dp_pop_ok[i]), .dp_lock(dp_lock[i]), .dp_drain(dp_drain[i]),
          .dp_lost(dp_lost[i]), .dp_stop(dp_stop[i]));
      nandseq_dp #(.BUF_AW(10)) dp (
          .clk, .rst_n(1'b1), .bus_we(bus_we[i]), .bus_addr(bus_addr[i]), .bus_wdata(bus_wdata[i]),
          .bus_raddr(bus_raddr[i]), .bus_rdata(dp_rdata[i]),
          .hb_req(hb_req[i]), .hb_we(hb_we[i]), .hb_addr(hb_addr[i]), .hb_wdata(hb_wdata[i]), .hb_rdata(hb_rdata[i]),
          .dp_we(dp_we[i]), .dp_addr(dp_addr[i]), .dp_wdata(dp_wdata[i]), .dp_we_ok(dp_we_ok[i]), .dp_pop(dp_pop[i]),
          .dp_lane(dp_lane[i]), .dp_pop_ok(dp_pop_ok[i]), .dp_lock(dp_lock[i]), .dp_drain(dp_drain[i]),
          .dp_lost(dp_lost[i]), .dp_stop(dp_stop[i]), .status, .irq, .rx_heads, .pins);
      // what of the state may not differ: all of the units, and an access to BUF that is theirs
      wire [31:0] din  = dp.g_buf.din_q;
      wire [9:0]  addr = dp.g_buf.addr_q;
      wire [2:0]  mine = dp.g_buf.read1_q[3:1];
      wire        wen  = dp.g_buf.men_q && dp.g_buf.wen_q;
      wire [94:0] script = {dp.g_buf.script.st_q, dp.g_buf.script.pc_q, dp.g_buf.script.rp_q, dp.g_buf.script.ir_q,
                            dp.g_buf.script.v_q, dp.g_buf.script.half_q, dp.g_buf.timeout_q, dp.g_buf.bad_q, 4'd0};
      wire [68:0] feed   = {dp.g_buf.feed.st_q, dp.g_buf.feed.ptr_q, dp.g_buf.feed.count_q, dp.g_buf.feed.word_q,
                            dp.g_buf.feed.lane_q, dp.g_buf.feed.gen_q, dp.g_buf.feed.sniff_q, dp.g_buf.feed.flag_q,
                            dp.g_buf.feed.flag_en_q};
      wire [131:0] drain = {dp.g_buf.drain.st_q, dp.g_buf.drain.ptr_q, dp.g_buf.drain.count_q, dp.g_buf.drain.ref_q,
                            dp.g_buf.drain.byte_q, dp.g_buf.drain.lane_q, dp.g_buf.drain.gen_q, dp.g_buf.drain.sniff_q,
                            dp.g_buf.drain.store_q, dp.g_buf.drain.check_q, dp.g_buf.drain.inv_q, dp.g_buf.drain.flag_q,
                            dp.g_buf.drain.flag_en_q, dp.g_buf.drain.up_q, dp.g_buf.drain.down_q, dp.g_buf.drain.first_q,
                            dp.g_buf.drain.first_byte_q, dp.g_buf.drain.dq_q};
      wire [69:0] sniff  = {dp.g_buf.sniff.poly_q, dp.g_buf.sniff.crc_q, dp.g_buf.sniff.lsb_first_q,
                            dp.g_buf.sniff.high_first_q, dp.g_buf.sniff.n_q, dp.g_buf.sniff.drain_q};
      wire [31:0] trace  = dp.g_buf.trace_q;
      wire [31:0] dout   = dp.g_buf.dout;
      wire [2:0]  valid  = dp.g_buf.read2_q[3:1];
      wire        stop   = host.host_stop;
    end
  endgenerate

  // what nandseq_core gets: a write, a pop, and nothing else
  wire same_core = bus_we[0] == bus_we[1] && (!bus_we[0] || {bus_addr[0], bus_wdata[0]} == {bus_addr[1], bus_wdata[1]})
                && rx_pop[0] == rx_pop[1] && (!rx_pop[0] || rx_lane[0] == rx_lane[1]) && rx_under == 2'b00;
  wire same_units = c[0].script == c[1].script && c[0].feed == c[1].feed && c[0].drain == c[1].drain
                 && c[0].sniff == c[1].sniff && c[0].trace == c[1].trace;
  wire same_access = c[0].mine == c[1].mine && c[0].valid == c[1].valid && c[0].wen == c[1].wen
                  && (!(c[0].wen || c[0].mine != 3'd0) || c[0].addr == c[1].addr)
                  && (!c[0].wen || c[0].din == c[1].din);

  // the word of BUF at any one address, in both copies
  logic [9:0] at;                                 // no first value, so any; and it never changes
  always @(posedge clk) at <= at;
  logic [31:0] word [0:1];
  logic [1:0]  hit;                               // the read that is on dout now was at `at`
  always @(posedge clk) begin
    for (int k = 0; k < 2; k++) hit[k] <= (k == 0 ? c[0].addr : c[1].addr) == at;
    if (c[0].wen && c[0].addr == at) word[0] <= c[0].din;
    if (c[1].wen && c[1].addr == at) word[1] <= c[1].din;
  end
  always @(*) begin
    if (c[0].valid != 3'd0 && hit[0]) assume (c[0].dout == word[0]);
    if (c[1].valid != 3'd0 && hit[1]) assume (c[1].dout == word[1]);
    if (c[0].valid != 3'd0 && !hit[0] && !hit[1]) assume (c[0].dout == c[1].dout);
  end

  wire same = same_core && same_units && same_access && word[0] == word[1] && (c[0].valid == 3'd0 || hit[0] == hit[1]);
  logic first = 1'b1, running = 1'b1;             // running: the script has not ended since the first state
  always @(posedge clk) begin
    first   <= 1'b0;
    running <= running && dp_lock[0];
  end
  always @(*) begin
    assume (!c[0].stop && !c[1].stop && dp_stop == 2'b00);
    if (first) assume (same && dp_lock == 2'b11);
    if (running) assert (same);
  end

  // not vacuous: the two hosts really do different things, and both are told so, before the script ends by itself
  logic [1:0] tried = 2'b00;
  always @(posedge clk) tried <= tried | dp_lost;
  always @(*) cover (!first && running && !dp_lock[0] && tried == 2'b01);
endmodule
