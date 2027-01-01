/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * SQRL Acorn CLE-215+, a card with a Xilinx XC7A200T-3FBG484E. fpgas.online lends such cards to everybody, each in a Raspberry Pi 5.
 * The pins are in acorn.xdc.
 *
 * Only two wires of the card go to a serial port, so there is no socket for a flash, and the chip's pins stay inside. But the other end of these
 * two wires is a real UART, the one in the Raspberry Pi. After the letter U the chip has the wires for four seconds.
 */

`default_nettype none

module board #(
    parameter integer NAND_INSIDE = 0      // 1: with fpga/nand/
) (
    input  wire       clk200_p, clk200_n,
    input  wire       serial_rx,
    output wire       serial_tx,
    output wire [3:0] led
);
  // 200 MHz * 8 / 40 = 40 MHz. With 8 the VCO is at 1,600 MHz, and the values for the PLL's loop filter and its lock detector, which nextpnr-xilinx
  // writes whatever the multiplier is, are the ones that Xilinx gives for 8 (XAPP888)
  wire clk200, feedback, pll_clk, clk, locked;
  IBUFDS clk_in (.I(clk200_p), .IB(clk200_n), .O(clk200));
  PLLE2_ADV #(
      .CLKIN1_PERIOD(5.0), .DIVCLK_DIVIDE(1), .CLKFBOUT_MULT(8), .CLKOUT0_DIVIDE(40), .CLKOUT0_PHASE(0.0), .CLKFBOUT_PHASE(0.0)
  ) pll (
      .CLKIN1(clk200), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(feedback), .CLKFBOUT(feedback), .CLKOUT0(pll_clk),
      .CLKOUT1(), .CLKOUT2(), .CLKOUT3(), .CLKOUT4(), .CLKOUT5(), .LOCKED(locked), .PWRDWN(1'b0), .RST(1'b0),
      .DADDR(7'd0), .DCLK(1'b0), .DEN(1'b0), .DI(16'd0), .DWE(1'b0), .DO(), .DRDY()
  );
  BUFG clk_out (.I(pll_clk), .O(clk));

  nandseq_fpga #(.SOCKETS(0), .NAND_INSIDE(NAND_INSIDE), .LEND(160_000_000)) top (
      .clk(clk), .rst_n(locked), .usb_rx(serial_rx), .usb_tx(serial_tx),
      .nand_dq(), .nand_cle(), .nand_ale(), .nand_we_n(), .nand_re_n(), .nand_ce_n(), .nand_wp_n(), .nand_rb_n(1'b0), .nand_on(),
      .nand_vcc(1'b0), .eight_1(), .eight_2(), .eight_5(), .eight_6(), .eight_on(), .eight_vcc(1'b0), .other_oe_n(), .led(led)
  );
endmodule
