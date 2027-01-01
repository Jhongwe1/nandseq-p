// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// What a Xilinx 7-series block RAM does, in the two modes that the Acorn uses (UG473, "Write Modes"): 2,048 words of eight bits and a ninth one, no output
// registers. The chip's memory: port A reads and writes, and its output stays as it is during a write (NO_CHANGE). The text port's: A writes and B
// reads, and a word that is being written is still the old one for B (READ_FIRST). Yosys has the ports and parameters of RAMB18E1 (xilinx/cells_sim.v) but no
// behaviour; acorn.mk puts this in there.
  reg [8:0] mem [0:2047];
  reg [8:0] qa, qb;
  assign {DOPADOP, DOADO} = {1'b0, qa[8], 8'd0, qa[7:0]};
  assign {DOPBDOP, DOBDO} = {1'b0, qb[8], 8'd0, qb[7:0]};
  always @(posedge CLKARDCLK)
    if (ENARDEN) begin
      if (WEA[0]) mem[ADDRARDADDR[13:3]] <= {DIPADIP[0], DIADI[7:0]};
      if (!WEA[0] || WRITE_MODE_A == "READ_FIRST") qa <= mem[ADDRARDADDR[13:3]];
    end
  always @(posedge CLKBWRCLK) if (ENBWREN) qb <= mem[ADDRBWRADDR[13:3]];
  initial
    if (WRITE_WIDTH_A != 9 || WRITE_WIDTH_B != 0 || (READ_WIDTH_A != 0 && READ_WIDTH_A != 9) || (READ_WIDTH_B != 0 && READ_WIDTH_B != 9)
        || (WRITE_MODE_A != "NO_CHANGE" && WRITE_MODE_A != "READ_FIRST") || DOA_REG != 0 || DOB_REG != 0
        || IS_CLKARDCLK_INVERTED || IS_CLKBWRCLK_INVERTED || IS_ENARDEN_INVERTED || IS_ENBWREN_INVERTED) begin
      $display("%m: fpga/test/ramb18e1_body.v has no model for this mode of the block RAM");
      $fatal;
    end
