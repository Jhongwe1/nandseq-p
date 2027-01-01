/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The chip on an FPGA board: src/project.v as it is, and around it what the board has to add.
 *
 *   host     text_host.v: the board's USB serial port takes the place of the demo board's microcontroller
 *   a test   self_test.v runs once after a reset. It needs nothing connected, and lights an LED when the chip works
 *   sockets  one for a raw NAND, one with eight pins for an SPI flash or an I2C EEPROM. Each has a power switch of its own. The
 *            host says which one the chip has; the other one is off, and no pin of it is high: a flash gets
 *            current through any pin that is higher than its supply
 *   another controller: a computer can reach the same SPI flash through a buffer (74LVC245) that has its supply from the
 *            flash's. The letter L turns the buffer on, and then the chip has inputs only: it listens, and has the
 *            power switch. The buffer goes off on the same clock edge as the power, so the computer cannot feed the flash
 *
 * Between the chip and the pins there is logic but no flip-flop, so that a clock cycle here is one of the chip's.
 *
 * A board without room for sockets has SOCKETS = 0: the chip's pins stay inside, and N, S, I and L do nothing. If a computer with a real
 * serial port is at the other end of the host's two wires, the chip can have these wires for a while (LEND, the letter U):
 * it sends on uo_out[0] and hears on ui_in[3]. Then the computer's serial port is the device of an experiment.
 * Such a board can also have a NAND inside the FPGA (NAND_INSIDE, nand/nand.v). Then N gives it to the chip, with its supply. With any other letter it is gone,
 * and with the next N there is a new one, all of it erased. ui_in[5] says that it was asked for something it cannot do.
 *
 *   the chip's pin     N: NAND                      S: SPI flash, L: listens  I: I2C EEPROM           O: nobody
 *   uio[7:0]           DQ7-DQ0                      3 CLK, 2 DO, 1 DI, 0 CS#  3 SCL, 2 SDA            comes back
 *                                                   4 CS# as well: programs/nor.pio has it on 0, Raspberry Pi's spi_cpha0_cs next to CLK
 *   uo_out[5:0]        WP# CE# RE# WE# ALE CLE
 *   uo_out[6]          low: nand_on                 low: eight_on             low: eight_on           both are off
 *   ui_in[3]           R/B#                         0                         0                       0
 *   ui_in[4]           nand_vcc                     eight_vcc                 eight_vcc               0
 *
 *   U: nobody has uio, as with O. uo_out[0] goes to usb_tx, and ui_in[3] is usb_rx
 */

`default_nettype none

module nandseq_fpga #(
    parameter integer LANES      = 4,
    parameter integer BUF_AW     = 10,
    parameter integer CLOCK_HZ   = 40_000_000,
    parameter integer BAUD_START = 115_200,
    parameter integer BAUD_FAST  = 1_000_000,
    parameter integer SOCKETS    = 1,
    parameter integer NAND_INSIDE = 0,
    parameter integer LEND       = 0            // clock cycles for which U gives the wires of the serial port to the chip. 0: there is no U
) (
    input  wire       clk,
    input  wire       rst_n,           // asynchronous
    input  wire       usb_rx,
    output wire       usb_tx,

    inout  wire [7:0] nand_dq,
    output wire       nand_cle,
    output wire       nand_ale,
    output wire       nand_we_n,
    output wire       nand_re_n,
    output wire       nand_ce_n,
    output wire       nand_wp_n,
    input  wire       nand_rb_n,
    output wire       nand_on,         // its power switch: 1 on, 0 off and pulled down
    input  wire       nand_vcc,        // the supply behind the switch, as a logic level

    inout  wire       eight_1,         // pin 1: CS# of an SPI flash. An EEPROM's A0 to A2 go to ground
    inout  wire       eight_2,         // pin 2: DO
    inout  wire       eight_5,         // pin 5: DI, SDA
    inout  wire       eight_6,         // pin 6: CLK, SCL
    output wire       eight_on,
    input  wire       eight_vcc,
    output wire       other_oe_n,      // 0: another controller has the bus. The buffer's OE#

    output wire [3:0] led              // 1: on
);

  // Released on a clock edge, as on the chip (src/project.v)
  reg [1:0] rst_q;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) rst_q <= 2'b00;
    else        rst_q <= {rst_q[0], 1'b1};
  wire board_rst_n = rst_q[1];

  // ------------------------------------------------- the host
  wire        sck, mosi, cs_n, miso, chip_rst_n, quiet, typed, test_done, test_good;
  wire [7:0]  typed_char;
  wire [31:0] answer;
  wire [2:0]  port;
  wire        says, lent = port == 3'd5;
  text_host #(
      .SLOW((CLOCK_HZ + BAUD_START / 2) / BAUD_START), .FAST((CLOCK_HZ + BAUD_FAST / 2) / BAUD_FAST), .LEND(LEND)
  ) host (
      .clk(clk), .rst_n(board_rst_n), .rx(usb_rx || lent), .tx(says), .typed(typed), .typed_char(typed_char), .quiet(quiet),
      .sck(sck), .mosi(mosi), .cs_n(cs_n), .miso(miso), .answer(answer), .chip_rst_n(chip_rst_n), .port(port)
  );
  self_test #(.BUF_WORDS(1 << BUF_AW)) test (
      .clk(clk), .rst_n(board_rst_n), .quiet(quiet), .answer(answer), .typed(typed), .typed_char(typed_char),
      .done(test_done), .good(test_good)
  );

  // ------------------------------------------------- the chip
  wire       sockets = SOCKETS != 0;
  wire       n = sockets && port == 3'd1, s = sockets && port == 3'd2, i2c = sockets && port == 3'd3, l = sockets && port == 3'd4;
  wire       eight = s || i2c || l, built_in = NAND_INSIDE != 0 && !sockets && port == 3'd1;
  wire [7:0] uo, out, oe, in, inside_dq;
  wire       inside_drives, inside_rb_n, inside_wrong;
  wire [7:0] ui = {2'b00, built_in && inside_wrong, n ? nand_vcc : built_in ? !uo[6] : eight && eight_vcc, n ? nand_rb_n : built_in ? inside_rb_n : lent && usb_rx, cs_n, mosi, sck};
  tt_um_jhongwe1_nandseq #(.LANES(LANES), .BUF_AW(BUF_AW)) chip (
      .ui_in(ui), .uo_out(uo), .uio_in(in), .uio_out(out), .uio_oe(oe), .ena(1'b1), .clk(clk), .rst_n(chip_rst_n)
  );
  assign miso = uo[7];
  assign usb_tx = lent ? uo[0] : says;

  // ------------------------------------------------- the pins
  wire [7:0] own = out & oe;           // what comes back where nobody else is
  assign in = n ? nand_dq
            : built_in && inside_drives ? inside_dq
            : s || l ? {own[7:5], eight_1, eight_6, eight_2, eight_5, eight_1}
            : i2c ? {own[7:4], eight_6, eight_5, own[1:0]} : own;

  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : dq
      assign nand_dq[i] = n && oe[i] ? out[i] : 1'bz;
    end
    if (NAND_INSIDE != 0) begin : g_nand
      fpga_nand flash (
          .clk(clk), .fresh(!built_in), .power(built_in && !uo[6]), .cle(uo[0]), .ale(uo[1]), .we_n(uo[2]), .re_n(uo[3]), .ce_n(uo[4]), .wp_n(uo[5]),
          .dq(out), .dq_en(oe), .q(inside_dq), .q_en(inside_drives), .rb_n(inside_rb_n), .wrong(inside_wrong)
      );
    end else begin : g_no_nand
      assign {inside_dq, inside_drives, inside_rb_n, inside_wrong} = 11'd0;
    end
  endgenerate
  assign {nand_wp_n, nand_ce_n, nand_re_n, nand_we_n, nand_ale, nand_cle} = n ? uo[5:0] : 6'd0;
  assign nand_on = n && !uo[6];

  // Every pin of a socket that is off is low. Who listens drives nothing, whatever the program says. And with an EEPROM the two
  // other pins are let go: the pull-up of CS# keeps an SPI flash on the same wires out of it
  assign eight_1    = !eight ? 1'b0 : s && (oe[0] || oe[4]) ? (out[0] || !oe[0]) && (out[4] || !oe[4]) : 1'bz;
  assign eight_2    = !eight ? 1'b0 : s && oe[2] ? out[2] : 1'bz;
  assign eight_5    = !eight ? 1'b0 : s && oe[1] ? out[1] : i2c && oe[2] ? out[2] : 1'bz;
  assign eight_6    = !eight ? 1'b0 : (s || i2c) && oe[3] ? out[3] : 1'bz;
  assign eight_on   = eight && !uo[6];
  assign other_oe_n = !(l && !uo[6]);

  // ------------------------------------------------- the LEDs: the chip works, the clock runs, NAND, eight pins. Without sockets: the chip works, the
  // clock runs, it has the NAND inside, and the last one changes each 1,024 times that the chip has turned the power off
  reg [24:0] beat_q;
  reg [10:0] cuts_q;
  reg        off_q;
  always @(posedge clk or negedge board_rst_n)
    if (!board_rst_n) begin
      beat_q <= 25'd0;
      cuts_q <= 11'd0;
      off_q  <= 1'b0;
    end else begin
      beat_q <= beat_q + 1'b1;
      off_q  <= uo[6];
      if (uo[6] && !off_q) cuts_q <= cuts_q + 1'b1;
    end
  assign led = {sockets ? eight : cuts_q[10], sockets ? n : built_in, beat_q[24], test_done && test_good};
endmodule
