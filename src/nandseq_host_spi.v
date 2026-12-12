/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P host port: an SPI target (mode 0, MSB first) for the demo
 * board's microcontroller. It turns SPI frames into one-cycle strobes on
 * nandseq_core's host bus. The chip loses all state when it is deselected,
 * so everything a lane needs must be loadable through here.
 *
 * SCK, MOSI and CS_N pass through 2-flop synchronizers, so SCK must stay
 * below clk / 4 for writes and below clk / 8 for reads (MISO latency).
 *
 * A frame starts when CS_N falls. Its first byte is a command:
 *   0x01 WRITE_IMEM   addr, then {hi, lo} pairs; the address auto-increments
 *   0x02 TXF_PUSH8    every following byte is one TX entry, copied to all four byte lanes
 *                     (like an RP2040 narrow write, so 8-bit frames work for either shift direction)
 *   0x03 WRITE_REG    index, then 4 bytes per register (MSB first); the index auto-increments
 *   0x04 READ_STATUS  following bytes are ignored
 *   0x05 TXF_PUSH32   every 4 bytes (MSB first) are one TX entry
 *   0x06 RXF_POP32    MISO returns RX words, 4 bytes each, MSB first; a word is popped
 *                     after its 4th byte, so a frame that stops early loses nothing
 *   0x07 READ_REG     index; MISO returns 4 bytes per register, the index auto-increments
 *   0x08 FORCE        hi, lo: run this instruction on the stopped lane
 * MISO sends the status byte during every byte that returns no data.
 */

`default_nettype none

module nandseq_host_spi (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        sck_in,
    input  wire        mosi_in,
    input  wire        cs_n_in,
    output wire        miso,

    output reg         bus_we,
    output reg  [3:0]  bus_addr,
    output reg  [31:0] bus_wdata,
    output wire [3:0]  bus_raddr,
    input  wire [31:0] bus_rdata,
    output reg         imem_we,
    output reg  [4:0]  imem_waddr,
    output reg  [15:0] imem_wdata,
    output reg         txf_push,
    output reg  [31:0] txf_wdata,
    output reg         rxf_pop,
    output reg         rxf_under,
    input  wire [31:0] rxf_head,
    input  wire        rxf_empty,
    output reg         force_we,
    output reg  [15:0] force_instr,
    input  wire [7:0]  status
);

  localparam [7:0] CMD_WRITE_IMEM = 8'h01, CMD_TXF_PUSH8 = 8'h02, CMD_WRITE_REG = 8'h03,
                   CMD_READ_STATUS = 8'h04, CMD_TXF_PUSH32 = 8'h05, CMD_RXF_POP32 = 8'h06,
                   CMD_READ_REG = 8'h07, CMD_FORCE = 8'h08;

  localparam [3:0] S_CMD = 4'd0, S_IMEM_ADDR = 4'd1, S_IMEM_HI = 4'd2, S_IMEM_LO = 4'd3,
                   S_PUSH8 = 4'd4, S_REG_IDX = 4'd5, S_REG_VAL = 4'd6, S_IGNORE = 4'd7,
                   S_PUSH32 = 4'd8, S_POP = 4'd9, S_RREG_IDX = 4'd10, S_RREG = 4'd11,
                   S_FORCE_HI = 4'd12, S_FORCE_LO = 4'd13;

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

  wire cs_active   = !cs_s[1];
  wire frame_start = cs_s[2] && !cs_s[1];
  wire sck_rise    = !sck_s[2] && sck_s[1];
  wire sck_fall    = sck_s[2] && !sck_s[1];

  // ------------------------------------------------- bit and byte level
  reg  [2:0] bit_q;
  reg  [6:0] rx_q;
  reg  [7:0] tx_q;
  wire       byte_done = cs_active && sck_rise && (bit_q == 3'd7);
  wire [7:0] rx_byte   = {rx_q, mosi_s[1]};

  assign miso = tx_q[7];

  // ------------------------------------------------- command state
  reg [3:0]  state_q;
  reg [7:0]  hi_q;
  reg [23:0] acc_q;       // first three bytes of a 32-bit value
  reg [1:0]  nbyte_q;     // byte index within a 32-bit value
  reg [3:0]  idx_q;       // register index for WRITE_REG and READ_REG
  reg [23:0] rd_q;        // low three bytes of the word being returned on MISO
  reg        rd_valid_q;  // the RX word being returned was really in the FIFO

  assign bus_raddr = idx_q;

  // the next MISO byte, chosen when a byte starts
  wire       data_out  = (state_q == S_POP) || (state_q == S_RREG);
  wire [7:0] word_byte = (nbyte_q == 2'd0) ? ((state_q == S_POP) ? rxf_head[31:24] : bus_rdata[31:24])
                       : (nbyte_q == 2'd1) ? rd_q[23:16]
                       : (nbyte_q == 2'd2) ? rd_q[15:8] : rd_q[7:0];

  always @(posedge clk) begin
    if (!rst_n) begin
      bit_q       <= 3'd0;
      rx_q        <= 7'd0;
      tx_q        <= 8'd0;
      state_q     <= S_CMD;
      hi_q        <= 8'd0;
      acc_q       <= 24'd0;
      nbyte_q     <= 2'd0;
      idx_q       <= 4'd0;
      rd_q        <= 24'd0;
      rd_valid_q  <= 1'b0;
      bus_we      <= 1'b0;
      bus_addr    <= 4'd0;
      bus_wdata   <= 32'd0;
      imem_we     <= 1'b0;
      imem_waddr  <= 5'd0;
      imem_wdata  <= 16'd0;
      txf_push    <= 1'b0;
      txf_wdata   <= 32'd0;
      rxf_pop     <= 1'b0;
      rxf_under   <= 1'b0;
      force_we    <= 1'b0;
      force_instr <= 16'd0;
    end else begin
      // one-cycle strobes
      bus_we    <= 1'b0;
      imem_we   <= 1'b0;
      txf_push  <= 1'b0;
      rxf_pop   <= 1'b0;
      rxf_under <= 1'b0;
      force_we  <= 1'b0;
      if (imem_we) imem_waddr <= imem_waddr + 5'd1;     // auto-increment after each write
      if (bus_we) idx_q <= idx_q + 4'd1;               // after each register write

      if (!cs_active) begin
        bit_q   <= 3'd0;
        state_q <= S_CMD;
        nbyte_q <= 2'd0;
      end

      // MISO: load a byte when a byte starts, shift on falling SCK
      if (frame_start) begin
        tx_q <= status;
      end else if (cs_active && sck_fall && bit_q == 3'd0) begin
        if (data_out) begin
          tx_q <= word_byte;
          if (nbyte_q == 2'd0) begin
            rd_q       <= (state_q == S_POP) ? rxf_head[23:0] : bus_rdata[23:0];
            rd_valid_q <= !rxf_empty;
          end
        end else begin
          tx_q <= status;
        end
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
            nbyte_q <= 2'd0;
            case (rx_byte)
              CMD_WRITE_IMEM:  state_q <= S_IMEM_ADDR;
              CMD_TXF_PUSH8:   state_q <= S_PUSH8;
              CMD_WRITE_REG:   state_q <= S_REG_IDX;
              CMD_TXF_PUSH32:  state_q <= S_PUSH32;
              CMD_RXF_POP32:   state_q <= S_POP;
              CMD_READ_REG:    state_q <= S_RREG_IDX;
              CMD_FORCE:       state_q <= S_FORCE_HI;
              CMD_READ_STATUS: state_q <= S_IGNORE;     // status goes out on MISO anyway
              default:         state_q <= S_IGNORE;     // unknown command: ignore the frame
            endcase
          end
          S_IMEM_ADDR: begin
            imem_waddr <= rx_byte[4:0];
            state_q    <= S_IMEM_HI;
          end
          S_IMEM_HI: begin
            hi_q    <= rx_byte;
            state_q <= S_IMEM_LO;
          end
          S_IMEM_LO: begin
            imem_wdata <= {hi_q, rx_byte};
            imem_we    <= 1'b1;
            state_q    <= S_IMEM_HI;
          end
          S_PUSH8: begin
            txf_wdata <= {4{rx_byte}};
            txf_push  <= 1'b1;
          end
          S_PUSH32: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              txf_wdata <= {acc_q, rx_byte};
              txf_push  <= 1'b1;
            end else begin
              acc_q <= {acc_q[15:0], rx_byte};
            end
          end
          S_REG_IDX: begin
            idx_q   <= rx_byte[3:0];
            state_q <= S_REG_VAL;
          end
          S_REG_VAL: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              bus_addr  <= idx_q;
              bus_wdata <= {acc_q, rx_byte};
              bus_we    <= 1'b1;
            end else begin
              acc_q <= {acc_q[15:0], rx_byte};
            end
          end
          S_POP: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              if (rd_valid_q) rxf_pop   <= 1'b1;        // commit after the whole word went out
              else            rxf_under <= 1'b1;
            end
          end
          S_RREG_IDX: begin
            idx_q   <= rx_byte[3:0];
            state_q <= S_RREG;
          end
          S_RREG: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) idx_q <= idx_q + 4'd1;
          end
          S_FORCE_HI: begin
            hi_q    <= rx_byte;
            state_q <= S_FORCE_LO;
          end
          S_FORCE_LO: begin
            force_instr <= {hi_q, rx_byte};
            force_we    <= 1'b1;
            state_q     <= S_IGNORE;
          end
          default: ;
        endcase
      end
    end
  end

endmodule
