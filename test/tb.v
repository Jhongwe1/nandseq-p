`default_nettype none
`timescale 1ns / 1ps

/* This testbench just instantiates the module and makes some convenient wires
   that can be driven / tested by the cocotb test.py.
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  // With the plusarg +dump_top only the chip's pins (this module's signals): flow/figures.py uses
  // that, as a whole-design dump of a long test converts to a VCD of about 1 GB. make FST=-none writes no file.
  initial begin
    $dumpfile("tb.fst");
    if ($test$plusargs("dump_top")) $dumpvars(1, tb);
    else $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  // Replace tt_um_example with your module name:
  tt_um_jhongwe1_nandseq user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

  // make LANES=... BUF_AW=...: another shape than project.v's defaults (RTL only)
`ifdef TB_LANES
  defparam user_project.LANES = `TB_LANES;
`endif
`ifdef TB_BUF_AW
  defparam user_project.BUF_AW = `TB_BUF_AW;
`endif

endmodule
