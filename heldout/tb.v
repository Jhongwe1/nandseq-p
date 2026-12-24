`default_nettype none
`timescale 1ns / 1ps

/* The chip with its pins as wires, and a logic analyzer on them.

   While `rec` is 1, every falling edge of clk writes one 32-bit little-endian sample to the file
   named by the plusarg +samples=<file>. Bit n of a sample is lane pin n (docs/isa.md section 4):
     0-7    uio wires: what the chip drives, else what the other device drives, else the pull-up
     8-14   uo_out[6:0]
     15     0
     16-23  ui_in[7:0]
     24-31  uio_oe[7:0]: which of wires 0-7 the chip drives
   All outputs change on rising edges only, so one sample per cycle loses nothing.
*/
module tb ();
  reg clk, rst_n, ena;
  reg [7:0] ui_in;                 // 0-2 host SPI, 3-7 driven by the test
  reg [7:0] dev_oe, dev_out;       // the other device on the uio wires
  reg [7:0] pull;                  // level of a uio wire that nobody drives
  reg rec;
  wire [7:0] uo_out, uio_out, uio_oe;

  wire [7:0] uio = (uio_oe & uio_out) | (~uio_oe & dev_oe & dev_out) | (~uio_oe & ~dev_oe & pull);
  wire [7:0] fight = uio_oe & dev_oe & (uio_out ^ dev_out);   // both drive, at different levels

  tt_um_jhongwe1_nandseq user_project (
      .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(ena), .clk(clk), .rst_n(rst_n)
  );

  wire [31:0] sample = {uio_oe, ui_in, 1'b0, uo_out[6:0], uio};
  reg [8*256-1:0] name;
  integer file;
  reg fought;
  initial begin
    rec = 0; fought = 0; file = 0;
    if ($value$plusargs("samples=%s", name)) file = $fopen(name, "wb");
  end
  always @(negedge clk) if (rec && file != 0) begin
    if (^sample === 1'bx) begin
      $display("ERROR: a pin is X while recording");
      $finish;
    end
    if (fight != 0) fought = 1;    // the test must check that this stays 0
    $fwrite(file, "%u", sample);
  end
endmodule
