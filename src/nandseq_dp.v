/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P data plane (v2 draft, docs/isa.md 14). For now only BUF: one IHP SRAM macro of
 * 32-bit words (1024 or 512, BUF_AW) that the host reads and writes through the SPI port,
 * commands 0x09 BUF_WRITE and 0x0A BUF_READ (nandseq_host_spi.v), and DP_INFO, the register
 * that says how many words there are. FEED, DRAIN and SNIFF come later, and will share the
 * macro's one port with the host.
 *
 * The macro takes every input from a flop, and its output goes into a flop before anything
 * uses it: its clock-to-output is 7.3 ns at the slow corner, and the macro has no silicon yet.
 * A host access that hb_req starts on edge E reaches the input flops on E+1 and the macro on
 * E+2; a read's word is in hb_rdata after E+3 and stays there until the next read.
 *
 * BUF_AW = 0 builds no macro: DP_INFO reads 0, the host port does not know the two commands, and
 * the chip is v1.2 (docs/isa.md 14.1, B10; proven in formal/v12.sh).
 */

`default_nettype none

module nandseq_dp #(
    parameter integer BUF_AW = 10     // 10: 1024 words, 9: 512 words, 0: no BUF
) (
    input  wire        clk,
    input  wire        rst_n,

    input  wire [7:0]  bus_raddr,     // the register the host reads (nandseq_host_spi.v)
    output reg  [31:0] bus_rdata,     // its value one edge later; 0 for a register that is not here

    input  wire        hb_req,        // one-cycle strobe from the host port
    input  wire        hb_we,         // with hb_req: 1 writes hb_wdata, 0 reads
    input  wire [9:0]  hb_addr,       // word address; the bits above BUF_AW are ignored
    input  wire [31:0] hb_wdata,
    output wire [31:0] hb_rdata       // the word of the last read
);

  // Registers. They are read through a flop, so that they never lengthen nandseq_core's read
  // multiplexer. The host cannot tell: the port sets bus_raddr at least two edges before it takes
  // the value (half an SCK period).
  localparam [7:0]  REG_DP_INFO = 8'hB0;
  localparam [31:0] DP_INFO     = (BUF_AW > 0) ? (32'd1 << BUF_AW) : 32'd0;     // 15:0 BUF's words
  always @(posedge clk or negedge rst_n) begin          // rst_n is asynchronous (project.v)
    if (!rst_n) bus_rdata <= 32'd0;
    else        bus_rdata <= (bus_raddr == REG_DP_INFO) ? DP_INFO : 32'd0;
  end

  generate
    if (BUF_AW > 0) begin : g_buf
      reg              men_q, wen_q, ren_q;
      reg [BUF_AW-1:0] addr_q;
      reg [31:0]       din_q;
      reg              rd_q;          // the macro read on the last edge: its word is on dout
      reg [31:0]       rdata_q;
      wire [31:0]      dout;

      always @(posedge clk or negedge rst_n) begin      // rst_n is asynchronous (project.v)
        if (!rst_n) begin
          men_q   <= 1'b0;
          wen_q   <= 1'b0;
          ren_q   <= 1'b0;
          addr_q  <= {BUF_AW{1'b0}};
          din_q   <= 32'd0;
          rd_q    <= 1'b0;
          rdata_q <= 32'd0;
        end else begin
          men_q <= hb_req;
          wen_q <= hb_req && hb_we;
          ren_q <= hb_req && !hb_we;
          if (hb_req) begin
            addr_q <= hb_addr[BUF_AW-1:0];
            din_q  <= hb_wdata;
          end
          rd_q <= men_q && ren_q;
          if (rd_q) rdata_q <= dout;
        end
      end

      assign hb_rdata = rdata_q;

      // The instance name (dp.g_buf.sram after flattening) is in MACROS and
      // PDN_MACRO_CONNECTIONS of src/config.json.
      if (BUF_AW == 10) begin : g_mem
        RM_IHPSG13_1P_1024x32_c2_bm_bist sram (
            .A_CLK(clk), .A_MEN(men_q), .A_WEN(wen_q), .A_REN(ren_q),
            .A_ADDR(addr_q), .A_DIN(din_q), .A_BM(32'hFFFFFFFF),
            .A_DLY(1'b1),                                   // must be tied high (datasheet)
            .A_DOUT(dout),
            .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
            .A_BIST_REN(1'b0), .A_BIST_ADDR(10'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
        );
      end else begin : g_mem
        wire _unused = hb_addr[9];                          // 512 words: the address bits above are ignored
        RM_IHPSG13_1P_512x32_c2_bm_bist sram (
            .A_CLK(clk), .A_MEN(men_q), .A_WEN(wen_q), .A_REN(ren_q),
            .A_ADDR(addr_q), .A_DIN(din_q), .A_BM(32'hFFFFFFFF),
            .A_DLY(1'b1),
            .A_DOUT(dout),
            .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
            .A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
        );
      end
    end else begin : g_buf
      assign hb_rdata = 32'd0;
      wire _unused = &{clk, rst_n, hb_req, hb_we, hb_addr, hb_wdata, 1'b0};
    end
  endgenerate

endmodule
