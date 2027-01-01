// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// The two cells of boards/acorn.v that Yosys has no model of, for simulation. The clock that comes in has the 40 MHz already, and the PLL only looks whether its
// numbers would make them of the card's 200 MHz.
`default_nettype none

module IBUFDS (
    input wire I, IB, output wire O
);
  assign O = I;
endmodule

module PLLE2_ADV #(
    parameter CLKIN1_PERIOD = 0, parameter CLKOUT0_PHASE = 0, parameter CLKFBOUT_PHASE = 0,
    parameter integer DIVCLK_DIVIDE = 1, parameter integer CLKFBOUT_MULT = 1, parameter integer CLKOUT0_DIVIDE = 1
) (
    input wire CLKIN1, CLKIN2, CLKINSEL, CLKFBIN, PWRDWN, RST, DCLK, DEN, DWE, input wire [6:0] DADDR, input wire [15:0] DI,
    output wire CLKFBOUT, CLKOUT0, CLKOUT1, CLKOUT2, CLKOUT3, CLKOUT4, CLKOUT5, LOCKED, DRDY, output wire [15:0] DO
);
  reg [3:0] cycles = 4'd0;
  assign {CLKFBOUT, CLKOUT0, CLKOUT1, CLKOUT2, CLKOUT3, CLKOUT4, CLKOUT5, DRDY, DO} = {1'b0, CLKIN1, 22'd0};
  assign LOCKED = cycles[3];
  always @(posedge CLKIN1) if (!cycles[3]) cycles <= cycles + 1'b1;
  initial
    if (200 * CLKFBOUT_MULT != 40 * DIVCLK_DIVIDE * CLKOUT0_DIVIDE || 200 * CLKFBOUT_MULT < 800 * DIVCLK_DIVIDE
        || 200 * CLKFBOUT_MULT > 1600 * DIVCLK_DIVIDE) begin
      $display("%m: this PLL does not make 40 MHz of 200 MHz, or its VCO is out of range");
      $fatal;
    end
  wire _unused = &{CLKIN2, CLKINSEL, CLKFBIN, PWRDWN, RST, DCLK, DEN, DWE, DADDR, DI, 1'b0};
endmodule
