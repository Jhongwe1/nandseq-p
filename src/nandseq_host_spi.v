/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P host interface: an SPI target (mode 0, MSB first) that the
 * demo-board microcontroller uses to load programs, configure the lane,
 * feed the TX FIFO and read status. The chip loses all state when it is
 * deselected, so everything a lane needs must be loadable through here.
 *
 * SCK, MOSI and CS_N are sampled with the system clock through two-flop
 * synchronizers, so SCK must stay below about clk / 4 (15 MHz at 60 MHz).
 *
 * A frame starts when CS_N falls. Its first byte is a command:
 *   0x01 WRITE_IMEM  addr, then {hi, lo} pairs; the address auto-increments
 *   0x02 TXF_PUSH    every following byte is pushed into the TX FIFO
 *   0x03 WRITE_CFG   index, then values; the index auto-increments
 *   0x04 READ_STATUS following bytes are ignored
 * MISO sends the status byte during every byte of every frame, so any
 * command also returns status.
 *
 * Config registers:
 *   0 CTRL    bit 0 EN (lane runs), bit 1 RESTART (self-clearing)
 *   1 CLKDIV  high byte       2 CLKDIV low byte
 *   3 OUTCFG  [2:0] OUT base pin, [7:4] OUT pin count (0 to 8)
 *   4 SETCFG  [2:0] SET base pin, [6:4] SET pin count (0 to 5)
 *   5 JMPCFG  [2:0] JMP PIN input
 */

`default_nettype none

module nandseq_host_spi (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        sck_in,
    input  wire        mosi_in,
    input  wire        cs_n_in,
    output wire        miso,

    output reg         imem_we,
    output reg  [4:0]  imem_waddr,
    output reg  [15:0] imem_wdata,

    output reg         txf_push,
    output reg  [7:0]  txf_wdata,

    output reg  [7:0]  ctrl,
    output reg  [15:0] clkdiv,
    output reg  [7:0]  outcfg,
    output reg  [7:0]  setcfg,
    output reg  [7:0]  jmpcfg,
    output reg         restart,     // 1-cycle pulse when CTRL bit 1 is written

    input  wire [7:0]  status
);

  localparam [7:0] CMD_WRITE_IMEM = 8'h01, CMD_TXF_PUSH = 8'h02,
                   CMD_WRITE_CFG  = 8'h03, CMD_READ_STATUS = 8'h04;

  // ------------------------------------------------------ synchronizers
  reg [2:0] sck_s, cs_s;
  reg [1:0] mosi_s;
  always @(posedge clk) begin
    if (!rst_n) begin
      sck_s  <= 3'b000;
      cs_s   <= 3'b111;
      mosi_s <= 2'b00;
    end else begin
      sck_s  <= {sck_s[1:0], sck_in};
      cs_s   <= {cs_s[1:0], cs_n_in};
      mosi_s <= {mosi_s[0], mosi_in};
    end
  end

  wire cs_active  = !cs_s[1];
  wire frame_start = cs_s[2] && !cs_s[1];
  wire sck_rise   = !sck_s[2] && sck_s[1];
  wire sck_fall   = sck_s[2] && !sck_s[1];

  // ------------------------------------------------- bit and byte level
  reg [2:0] bit_q;
  reg [6:0] rx_q;
  reg [7:0] tx_q;
  wire      byte_done = cs_active && sck_rise && (bit_q == 3'd7);
  wire [7:0] rx_byte  = {rx_q, mosi_s[1]};

  assign miso = tx_q[7];

  // ------------------------------------------------- command state
  localparam [2:0] S_CMD = 3'd0, S_ADDR = 3'd1, S_HI = 3'd2, S_LO = 3'd3,
                   S_PUSH = 3'd4, S_CFG_IDX = 3'd5, S_CFG_VAL = 3'd6, S_IGNORE = 3'd7;
  reg [2:0] state_q;
  reg [7:0] hi_q;
  reg [2:0] cfg_idx_q;

  always @(posedge clk) begin
    if (!rst_n) begin
      bit_q      <= 3'd0;
      rx_q       <= 7'd0;
      tx_q       <= 8'd0;
      state_q    <= S_CMD;
      hi_q       <= 8'd0;
      cfg_idx_q  <= 3'd0;
      imem_we    <= 1'b0;
      imem_waddr <= 5'd0;
      imem_wdata <= 16'd0;
      txf_push   <= 1'b0;
      txf_wdata  <= 8'd0;
      ctrl       <= 8'd0;
      clkdiv     <= 16'd1;
      outcfg     <= 8'd0;
      setcfg     <= 8'd0;
      jmpcfg     <= 8'd0;
      restart    <= 1'b0;
    end else begin
      // single-cycle strobes
      imem_we  <= 1'b0;
      txf_push <= 1'b0;
      restart  <= 1'b0;
      if (imem_we) imem_waddr <= imem_waddr + 5'd1;   // auto-increment after each write

      if (!cs_active) begin
        bit_q   <= 3'd0;
        state_q <= S_CMD;
      end

      if (frame_start) begin
        tx_q <= status;                  // first MISO bit is valid before the first SCK edge
      end else if (cs_active && sck_fall && bit_q == 3'd0) begin
        tx_q <= status;                  // a new byte starts: reload the status byte
      end else if (cs_active && sck_fall) begin
        tx_q <= {tx_q[6:0], 1'b0};
      end

      if (cs_active && sck_rise) begin
        bit_q <= bit_q + 3'd1;
        rx_q  <= rx_byte[6:0];
      end

      if (byte_done) begin
        case (state_q)
          S_CMD: begin
            case (rx_byte)
              CMD_WRITE_IMEM:  state_q <= S_ADDR;
              CMD_TXF_PUSH:    state_q <= S_PUSH;
              CMD_WRITE_CFG:   state_q <= S_CFG_IDX;
              CMD_READ_STATUS: state_q <= S_IGNORE;   // status already goes out on MISO
              default:         state_q <= S_IGNORE;   // unknown command: ignore the frame
            endcase
          end
          S_ADDR: begin
            imem_waddr <= rx_byte[4:0];
            state_q    <= S_HI;
          end
          S_HI: begin
            hi_q    <= rx_byte;
            state_q <= S_LO;
          end
          S_LO: begin
            imem_wdata <= {hi_q, rx_byte};
            imem_we    <= 1'b1;
            state_q    <= S_HI;
          end
          S_PUSH: begin
            txf_wdata <= rx_byte;
            txf_push  <= 1'b1;
          end
          S_CFG_IDX: begin
            cfg_idx_q <= rx_byte[2:0];
            state_q   <= S_CFG_VAL;
          end
          S_CFG_VAL: begin
            case (cfg_idx_q)
              3'd0: begin
                ctrl    <= {6'd0, 1'b0, rx_byte[0]};
                restart <= rx_byte[1];
              end
              3'd1: clkdiv[15:8] <= rx_byte;
              3'd2: clkdiv[7:0]  <= rx_byte;
              3'd3: outcfg       <= rx_byte;
              3'd4: setcfg       <= rx_byte;
              3'd5: jmpcfg       <= rx_byte;
              default: ;
            endcase
            cfg_idx_q <= cfg_idx_q + 3'd1;
          end
          default: ;
        endcase
      end
    end
  end

endmodule
