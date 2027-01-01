/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * A host for the chip's SPI port that takes plain text, so that the board needs nothing but its USB cable: the frames
 * of docs/info.md, typed or sent by a script, over the board's USB serial port.
 *
 *   two hex digits   one byte of a frame. The first one takes CS_N low. What MISO says in the meantime is
 *                    answered in the same form
 *   end of line      the end of the frame: CS_N high. Answered by an end of line
 *   #                a comment, to the end of the line
 *   R                resets the chip (not the board)
 *   N, S, I, L, O    who gets the chip's pins and the power switch: the NAND, the SPI flash, the I2C EEPROM, the SPI flash of
 *                    another controller, to which the chip only listens, or nobody, which is how it starts
 *   X                from the next character on the port runs at the fast rate, until the board is reset
 *   U                only where LEND is not 0: the chip has the two wires of this port for LEND clock cycles. Then they come back by
 *                    themselves, and nobody has the chip's pins. In the meantime nothing is heard here. First wait for all answers
 *
 * Everything else is ignored. A line "07 b0 00 00 00 00" is answered by "000000000400" and the end of the line: the four last
 * bytes are the size of BUF. An answer is as long as the question without its blanks, so the FIFO here only has to take
 * up the difference between two clocks. A character with a bad stop bit is dropped, so one that comes at the wrong
 * rate does nothing.
 *
 * SCK is clk/8, the fastest at which the chip promises what it says on MISO (docs/isa.md 14.1, B7).
 */

`default_nettype none

module text_host #(
    parameter integer SLOW = 347,      // clock cycles per bit: 115200 baud at 40 MHz
    parameter integer FAST = 40,       // 1 Mbaud
    parameter integer LEND = 0
) (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        rx,             // the USB serial port
    output wire        tx,
    input  wire        typed,          // one-cycle strobe: the self test types this character
    input  wire [7:0]  typed_char,
    output wire        quiet,          // nothing left to do or to say

    output reg         sck,
    output reg         mosi,
    output reg         cs_n,
    input  wire        miso,
    output reg  [31:0] answer,         // the last four bytes from MISO

    output reg         chip_rst_n,
    output reg  [2:0]  port            // who has the chip's pins: 0 nobody, 1 N, 2 S, 3 I, 4 L. 5, after U: nobody, but the chip has rx and tx
);
  localparam integer W = 9;            // enough for SLOW

  // ------------------------------------------------- the characters that come in
  reg          fast_q;
  wire [W-1:0] bit_len = fast_q ? FAST[W-1:0] - 1'b1 : SLOW[W-1:0] - 1'b1;
  reg  [2:0]   rx_s;
  reg  [W-1:0] rx_wait_q;
  reg  [3:0]   rx_bit_q;               // 0: waits for a start bit
  reg  [7:0]   rx_byte_q;
  reg          rx_done_q;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      rx_s      <= 3'b111;
      rx_wait_q <= {W{1'b0}};
      rx_bit_q  <= 4'd0;
      rx_byte_q <= 8'd0;
      rx_done_q <= 1'b0;
    end else begin
      rx_s      <= {rx_s[1:0], rx};
      rx_done_q <= 1'b0;
      if (rx_bit_q == 4'd0) begin
        rx_wait_q <= {1'b0, bit_len[W-1:1]};                   // to the middle of the start bit
        if (rx_s[2] && !rx_s[1]) rx_bit_q <= 4'd1;
      end else if (rx_wait_q != {W{1'b0}}) begin
        rx_wait_q <= rx_wait_q - 1'b1;
      end else begin
        rx_wait_q <= bit_len;
        rx_bit_q  <= rx_bit_q + 1'b1;
        if (rx_bit_q == 4'd1) begin
          if (rx_s[1]) rx_bit_q <= 4'd0;                       // too short for a start bit
        end else if (rx_bit_q == 4'd10) begin
          rx_bit_q  <= 4'd0;
          rx_done_q <= rx_s[1];                                // only with a good stop bit
        end else begin
          rx_byte_q <= {rx_s[1], rx_byte_q[7:1]};
        end
      end
    end
  end
  wire       ch_valid = rx_done_q || typed;
  wire [7:0] ch       = typed ? typed_char : rx_byte_q;

  // ------------------------------------------------- what they mean
  wire       digit    = ch >= "0" && ch <= "9";
  wire       letter   = (ch | 8'h20) >= "a" && (ch | 8'h20) <= "f";
  wire [3:0] value    = digit ? ch[3:0] : ch[3:0] + 4'd9;
  wire       line_end = ch == 8'h0A || ch == 8'h0D;
  reg        comment_q, half_q, busy_q, end_q;
  reg  [3:0] high_q;
  reg  [7:0] out_q;
  reg  [5:0] step_q;                   // 8 for each bit
  reg  [4:0] pause_q;                  // CS_N to the first SCK, and between two frames
  reg  [5:0] chip_rst_q;
  reg        say_q, say_end_q;
  reg [31:0] lend_q;
  always @(posedge clk) chip_rst_n <= rst_n && chip_rst_q == 6'd0;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      {comment_q, half_q, busy_q, end_q, say_q, say_end_q, fast_q} <= 7'd0;
      port       <= 3'd0;
      high_q     <= 4'd0;
      out_q      <= 8'd0;
      step_q     <= 6'd0;
      pause_q    <= 5'd0;
      chip_rst_q <= 6'd63;
      lend_q     <= 32'd0;
      sck        <= 1'b0;
      mosi       <= 1'b0;
      cs_n       <= 1'b1;
      answer     <= 32'd0;
    end else begin
      say_q     <= 1'b0;
      say_end_q <= 1'b0;
      if (chip_rst_q != 6'd0) chip_rst_q <= chip_rst_q - 1'b1;
      if (pause_q != 5'd0) pause_q <= pause_q - 1'b1;
      if (LEND != 0 && port == 3'd5) begin
        lend_q <= lend_q - 1'b1;
        if (lend_q == 32'd1) port <= 3'd0;
      end
      // one byte on the wires
      if (busy_q && pause_q == 5'd0) begin
        step_q <= step_q + 1'b1;
        if (step_q[2:0] == 3'd0) mosi <= out_q[7];
        if (step_q[2:0] == 3'd3) sck <= 1'b1;
        if (step_q[2:0] == 3'd4) begin                         // the level at the pin when SCK went high
          answer <= {answer[30:0], miso};
          out_q  <= {out_q[6:0], 1'b0};
        end
        if (step_q[2:0] == 3'd7) sck <= 1'b0;
        if (step_q == 6'd63) begin
          busy_q  <= 1'b0;
          say_q   <= 1'b1;
          pause_q <= 5'd4;                                     // CS_N stays low for a while after the last SCK
        end
      end
      if (end_q && !busy_q && pause_q == 5'd0) begin
        cs_n    <= 1'b1;
        end_q   <= 1'b0;
        pause_q <= 5'd8;
      end
      if (ch_valid) begin
        if (line_end) begin
          comment_q <= 1'b0;
          half_q    <= 1'b0;
          if (!cs_n) begin
            end_q     <= 1'b1;
            say_end_q <= 1'b1;
          end
        end else if (!comment_q) begin
          if (digit || letter) begin
            half_q <= !half_q;
            high_q <= value;
            if (half_q) begin
              busy_q <= 1'b1;
              out_q  <= {high_q, value};
              if (cs_n) pause_q <= 5'd8;
              cs_n   <= 1'b0;
            end
          end
          if (ch == "#") comment_q <= 1'b1;
          if (ch == "R") chip_rst_q <= 6'd63;
          if (ch == "N") port <= 3'd1;
          if (ch == "S") port <= 3'd2;
          if (ch == "I") port <= 3'd3;
          if (ch == "L") port <= 3'd4;
          if (ch == "O") port <= 3'd0;
          if (ch == "X") fast_q <= 1'b1;
          if (ch == "U" && LEND != 0) begin
            port   <= 3'd5;
            lend_q <= LEND;
          end
        end
      end
    end
  end

  // ------------------------------------------------- the characters that go out
  function [7:0] hex(input [3:0] v);
    hex = v < 4'd10 ? {4'h3, v} : {4'h6, v - 4'd9};
  endfunction
  reg  [7:0]   fifo [0:2047];
  reg  [10:0]  in_q, next_q;
  reg  [7:0]   tx_char_q;
  reg          low_q;                  // the second digit of a byte comes one cycle after the first
  reg          loaded_q;
  reg  [9:0]   tx_q;
  reg  [3:0]   tx_bit_q;               // 0: nothing is being sent
  reg  [W-1:0] tx_wait_q;
  wire         push = say_q || low_q || say_end_q;
  always @(posedge clk) begin
    if (push) fifo[in_q] <= say_end_q ? 8'h0A : hex(low_q ? answer[3:0] : answer[7:4]);
    tx_char_q <= fifo[next_q];
  end
  assign tx    = tx_q[0];
  assign quiet = in_q == next_q && !push && tx_bit_q == 4'd0 && !loaded_q && !busy_q && !end_q && pause_q == 5'd0
                 && chip_rst_q == 6'd0 && chip_rst_n;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      in_q      <= 11'd0;
      next_q    <= 11'd0;
      low_q     <= 1'b0;
      loaded_q  <= 1'b0;
      tx_q      <= 10'h3FF;
      tx_bit_q  <= 4'd0;
      tx_wait_q <= {W{1'b0}};
    end else begin
      low_q <= say_q;
      if (push) in_q <= in_q + 1'b1;
      loaded_q <= 1'b0;
      if (tx_bit_q != 4'd0) begin
        if (tx_wait_q != {W{1'b0}}) begin
          tx_wait_q <= tx_wait_q - 1'b1;
        end else begin
          tx_wait_q <= bit_len;
          tx_q      <= {1'b1, tx_q[9:1]};
          tx_bit_q  <= tx_bit_q - 1'b1;
        end
      end else if (loaded_q) begin
        tx_q      <= {1'b1, tx_char_q, 1'b0};
        tx_bit_q  <= 4'd10;
        tx_wait_q <= bit_len;
        next_q    <= next_q + 1'b1;
      end else if (in_q != next_q) begin
        loaded_q <= 1'b1;                                      // the memory answers one cycle later
      end
    end
  end
endmodule
