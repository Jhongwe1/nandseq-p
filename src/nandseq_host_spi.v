/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * NANDseq-P host port: an SPI target (mode 0, MSB first) for the demo
 * board's microcontroller. It turns SPI frames into one-cycle strobes: register
 * writes and RX pops on nandseq_core's bus (register indexes follow the RP2040
 * PIO map, docs/isa.md 10.1), and accesses to BUF. The chip loses all state when
 * it is deselected, so everything a lane needs must be loadable through here.
 *
 * SCK, MOSI and CS_N pass through 2-flop synchronizers, so SCK runs at clk / 4 at
 * most for writes and at clk / 8 at most for reads (docs/isa.md 14.1, B7).
 *
 * A frame starts when CS_N falls. Its first byte is a command:
 *   0x01 WRITE_IMEM   addr, then {hi, lo} pairs; the address auto-increments
 *   0x02 TXF_PUSH8    lane, then bytes: each is one TX entry, copied to all four byte lanes
 *                     (like an RP2040 narrow write, so 8-bit frames work for either shift direction)
 *   0x03 WRITE_REG    index, then 4 bytes per register (MSB first); the index auto-increments
 *   0x04 READ_STATUS  following bytes are ignored
 *   0x05 TXF_PUSH32   lane, then 4 bytes (MSB first) per TX entry
 *   0x06 RXF_POP32    lane; MISO returns RX words, 4 bytes each, MSB first; a word is popped
 *                     after its 4th byte, so a frame that stops early loses nothing
 *   0x07 READ_REG     index; MISO returns 4 bytes per register, the index auto-increments.
 *                     Reading RXFn pops it, as RXF_POP32 does
 *   0x08 FORCE        lane, hi, lo: run this instruction on the stopped lane (a write to SMn_INSTR)
 *   0x09 BUF_WRITE    address (2 bytes, MSB first), then 4 bytes (MSB first) per BUF word; the
 *                     address auto-increments and wraps at the end of BUF (v2, docs/isa.md 14.1)
 *   0x0A BUF_READ     address (2 bytes), one dummy byte, then 4 dummy bytes per word: MISO returns
 *                     the BUF words from the address on, MSB first. The dummy byte gives the first
 *                     read time; each later word is read while the one before it goes out
 *                     Without BUF (HAS_BUF = 0) both are unknown commands, as they are in v1.2
 * MISO sends the status byte during every byte that returns no data: RX not empty for lanes
 * 3..0, then TX full for lanes 3..0.
 *
 * The data plane's register writes and RX pops (dp_*, nandseq_dp.v) leave through the same flops, so
 * nandseq_core sees one bus, and no path in it gets longer. The host goes first, but while a script runs
 * (dp_lock) its writes and pops are dropped, all but STOP; and while DRAIN works, its pops from that lane.
 */

`default_nettype none

module nandseq_host_spi #(
    parameter integer HAS_BUF = 1     // 0: this chip has no BUF (project.v), and this port is v1.2's:
                                      // the S_BUF_ states then have no logic (formal/v12.sh)
) (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        sck_in,
    input  wire        mosi_in,
    input  wire        cs_n_in,
    output wire        miso,

    output reg         bus_we,
    output reg  [7:0]  bus_addr,
    output reg  [31:0] bus_wdata,
    output wire [7:0]  bus_raddr,
    input  wire [31:0] bus_rdata,
    output reg         rx_pop,
    output reg         rx_under,
    output reg  [1:0]  rx_lane,       // valid with rx_pop and rx_under
    input  wire [3:0]  rx_nonempty,
    input  wire [7:0]  status,

    output reg         hb_req,        // BUF access strobe (nandseq_dp.v)
    output reg         hb_we,
    output reg  [9:0]  hb_addr,
    output reg  [31:0] hb_wdata,
    input  wire [31:0] hb_rdata,      // the word of the last BUF read

    input  wire        dp_we,         // the data plane writes a register
    input  wire [7:0]  dp_addr,
    input  wire [31:0] dp_wdata,
    output wire        dp_we_ok,      // 0: not on this edge
    input  wire        dp_pop,        // the data plane pops an RX word
    input  wire [1:0]  dp_lane,
    output wire        dp_pop_ok,
    input  wire        dp_lock,       // a script runs
    input  wire        dp_drain,      // DRAIN works, on dp_lane
    output wire        dp_lost,       // a write or a pop of the host is dropped on this edge
    output reg         dp_stop        // one-cycle strobe: the host wrote STOP to SCRIPT_CTRL
);

  localparam [7:0] CMD_WRITE_IMEM = 8'h01, CMD_TXF_PUSH8 = 8'h02, CMD_WRITE_REG = 8'h03,
                   CMD_READ_STATUS = 8'h04, CMD_TXF_PUSH32 = 8'h05, CMD_RXF_POP32 = 8'h06,
                   CMD_READ_REG = 8'h07, CMD_FORCE = 8'h08, CMD_BUF_WRITE = 8'h09,
                   CMD_BUF_READ = 8'h0A;
  localparam [7:0] REG_TXF0 = 8'd4, REG_RXF0 = 8'd8, REG_INSTR_MEM0 = 8'd18, REG_SM0_INSTR = 8'd54,
                   REG_SCRIPT_CTRL = 8'hB1;

  localparam [4:0] S_CMD = 5'd0, S_IMEM_ADDR = 5'd1, S_IMEM_HI = 5'd2, S_IMEM_LO = 5'd3,
                   S_LANE = 5'd4, S_PUSH8 = 5'd5, S_PUSH32 = 5'd6, S_REG_IDX = 5'd7,
                   S_REG_VAL = 5'd8, S_IGNORE = 5'd9, S_RREG_IDX = 5'd10, S_RREG = 5'd11,
                   S_FORCE_HI = 5'd12, S_FORCE_LO = 5'd13, S_BUF_ADDR = 5'd14,
                   S_BUF_DUMMY = 5'd15, S_BUF_WR = 5'd16, S_BUF_RD = 5'd17;

  // ------------------------------------------------------ synchronizers
  reg [2:0] sck_s, cs_s;
  reg [1:0] mosi_s;
  always @(posedge clk or negedge rst_n) begin      // rst_n is asynchronous (project.v)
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
  reg [4:0]  state_q;
  reg [7:0]  cmd_q;       // the frame's command, for the state after its lane byte or BUF address
  reg [7:0]  hi_q;
  reg [23:0] acc_q;       // first three bytes of a 32-bit value
  reg [1:0]  nbyte_q;     // byte index within a 32-bit value
  reg [7:0]  idx_q;       // register index for WRITE_REG, READ_REG and RXF_POP32
  reg        inc_q;       // READ_REG: the index moves on after each register
  reg [1:0]  lane_q;
  reg [4:0]  iaddr_q;     // WRITE_IMEM address
  reg [23:0] rd_q;        // low three bytes of the word being returned on MISO
  reg        rd_valid_q;  // the RX word being returned was really in the FIFO
  reg [9:0]  baddr_q;     // BUF_WRITE, BUF_READ: the address of the next word

  wire       idx_is_rxf = idx_q[7:2] == REG_RXF0[7:2];     // RXF0..RXF3
  assign bus_raddr = idx_q;

  // what the host does on this edge, for the data plane (each is an assignment to bus_we or rx_pop below)
  wire       last_byte = byte_done && nbyte_q == 2'd3;
  wire       host_we   = (byte_done && (state_q == S_IMEM_LO || state_q == S_PUSH8 || state_q == S_FORCE_LO))
                      || (last_byte && (state_q == S_PUSH32 || state_q == S_REG_VAL));
  wire       host_pop  = last_byte && state_q == S_RREG && idx_is_rxf;
  wire       host_stop = last_byte && state_q == S_REG_VAL && idx_q == REG_SCRIPT_CTRL && acc_q[9];
  wire       pop_lock  = dp_lock || (dp_drain && idx_q[1:0] == dp_lane);
  assign dp_we_ok  = HAS_BUF != 0 && (dp_lock || !host_we);
  assign dp_pop_ok = HAS_BUF != 0 && (pop_lock || !host_pop);
  assign dp_lost   = HAS_BUF != 0 && ((dp_lock && host_we && !host_stop) || (pop_lock && host_pop));

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      bit_q      <= 3'd0;
      rx_q       <= 7'd0;
      tx_q       <= 8'd0;
      state_q    <= S_CMD;
      cmd_q      <= 8'd0;
      hi_q       <= 8'd0;
      acc_q      <= 24'd0;
      nbyte_q    <= 2'd0;
      idx_q      <= 8'd0;
      inc_q      <= 1'b0;
      lane_q     <= 2'd0;
      iaddr_q    <= 5'd0;
      rd_q       <= 24'd0;
      rd_valid_q <= 1'b0;
      baddr_q    <= 10'd0;
      hb_req     <= 1'b0;
      hb_we      <= 1'b0;
      hb_addr    <= 10'd0;
      hb_wdata   <= 32'd0;
      bus_we     <= 1'b0;
      bus_addr   <= 8'd0;
      bus_wdata  <= 32'd0;
      rx_pop     <= 1'b0;
      rx_under   <= 1'b0;
      rx_lane    <= 2'd0;
      dp_stop    <= 1'b0;
    end else begin
      // one-cycle strobes
      bus_we   <= 1'b0;
      rx_pop   <= 1'b0;
      rx_under <= 1'b0;
      hb_req   <= 1'b0;

      if (!cs_active) begin
        bit_q   <= 3'd0;
        state_q <= S_CMD;
        nbyte_q <= 2'd0;
      end

      // MISO: load a byte when a byte starts, shift on falling SCK
      if (frame_start) begin
        tx_q <= status;
      end else if (cs_active && sck_fall && bit_q == 3'd0) begin
        if (state_q == S_RREG) begin
          if (nbyte_q == 2'd0) begin
            tx_q       <= bus_rdata[31:24];
            rd_q       <= bus_rdata[23:0];
            rd_valid_q <= !idx_is_rxf || rx_nonempty[idx_q[1:0]];
          end else begin
            tx_q <= (nbyte_q == 2'd1) ? rd_q[23:16] : (nbyte_q == 2'd2) ? rd_q[15:8] : rd_q[7:0];
          end
        end else if (HAS_BUF != 0 && state_q == S_BUF_RD) begin
          if (nbyte_q == 2'd0) begin
            // this word was read while the one before went out; read the next one now
            tx_q     <= hb_rdata[31:24];
            rd_q     <= hb_rdata[23:0];
            hb_req   <= 1'b1;
            hb_we    <= 1'b0;
            hb_addr  <= baddr_q + 10'd1;
            baddr_q  <= baddr_q + 10'd1;
          end else begin
            tx_q <= (nbyte_q == 2'd1) ? rd_q[23:16] : (nbyte_q == 2'd2) ? rd_q[15:8] : rd_q[7:0];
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
            cmd_q   <= rx_byte;
            case (rx_byte)
              CMD_WRITE_IMEM:  state_q <= S_IMEM_ADDR;
              CMD_TXF_PUSH8,
              CMD_TXF_PUSH32,
              CMD_RXF_POP32,
              CMD_FORCE:       state_q <= S_LANE;
              CMD_WRITE_REG:   state_q <= S_REG_IDX;
              CMD_READ_REG:    state_q <= S_RREG_IDX;
              CMD_BUF_WRITE,
              CMD_BUF_READ:    state_q <= (HAS_BUF != 0) ? S_BUF_ADDR : S_IGNORE;
              CMD_READ_STATUS: state_q <= S_IGNORE;     // status goes out on MISO anyway
              default:         state_q <= S_IGNORE;     // unknown command: ignore the frame
            endcase
          end
          S_IMEM_ADDR: begin
            iaddr_q <= rx_byte[4:0];
            state_q <= S_IMEM_HI;
          end
          S_IMEM_HI: begin
            hi_q    <= rx_byte;
            state_q <= S_IMEM_LO;
          end
          S_IMEM_LO: begin
            bus_addr  <= REG_INSTR_MEM0 + {3'd0, iaddr_q};
            bus_wdata <= {16'd0, hi_q, rx_byte};
            bus_we    <= 1'b1;
            iaddr_q   <= iaddr_q + 5'd1;
            state_q   <= S_IMEM_HI;
          end
          S_LANE: begin
            lane_q <= rx_byte[1:0];
            idx_q  <= REG_RXF0 + {6'd0, rx_byte[1:0]};   // used by RXF_POP32
            inc_q  <= 1'b0;
            case (cmd_q)
              CMD_TXF_PUSH8:  state_q <= S_PUSH8;
              CMD_TXF_PUSH32: state_q <= S_PUSH32;
              CMD_RXF_POP32:  state_q <= S_RREG;
              default:        state_q <= S_FORCE_HI;
            endcase
          end
          S_PUSH8: begin
            bus_addr  <= REG_TXF0 + {6'd0, lane_q};
            bus_wdata <= {4{rx_byte}};
            bus_we    <= 1'b1;
          end
          S_PUSH32: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              bus_addr  <= REG_TXF0 + {6'd0, lane_q};
              bus_wdata <= {acc_q, rx_byte};
              bus_we    <= 1'b1;
            end else begin
              acc_q <= {acc_q[15:0], rx_byte};
            end
          end
          S_REG_IDX: begin
            idx_q   <= rx_byte;
            state_q <= S_REG_VAL;
          end
          S_REG_VAL: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              bus_addr  <= idx_q;
              bus_wdata <= {acc_q, rx_byte};
              bus_we    <= 1'b1;
              idx_q     <= idx_q + 8'd1;
            end else begin
              acc_q <= {acc_q[15:0], rx_byte};
            end
          end
          S_RREG_IDX: begin
            idx_q   <= rx_byte;
            inc_q   <= 1'b1;
            state_q <= S_RREG;
          end
          S_RREG: begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              if (idx_is_rxf) begin                     // commit after the whole word went out
                rx_pop   <= rd_valid_q;
                rx_under <= !rd_valid_q;
                rx_lane  <= idx_q[1:0];                 // before the index moves on
              end
              if (inc_q) idx_q <= idx_q + 8'd1;
            end
          end
          S_FORCE_HI: begin
            hi_q    <= rx_byte;
            state_q <= S_FORCE_LO;
          end
          S_FORCE_LO: begin
            bus_addr  <= REG_SM0_INSTR + {5'd0, lane_q, 1'b0} + {4'd0, lane_q, 2'd0};   // 54 + 6 * lane
            bus_wdata <= {16'd0, hi_q, rx_byte};
            bus_we    <= 1'b1;
            state_q   <= S_IGNORE;
          end
          S_BUF_ADDR: if (HAS_BUF != 0) begin
            if (nbyte_q == 2'd0) begin
              hi_q    <= rx_byte;
              nbyte_q <= 2'd1;
            end else begin
              baddr_q <= {hi_q[1:0], rx_byte};
              nbyte_q <= 2'd0;
              if (cmd_q == CMD_BUF_READ) begin          // the first word: read during the dummy byte
                hb_req  <= 1'b1;
                hb_we   <= 1'b0;
                hb_addr <= {hi_q[1:0], rx_byte};
                state_q <= S_BUF_DUMMY;
              end else begin
                state_q <= S_BUF_WR;
              end
            end
          end
          S_BUF_DUMMY: if (HAS_BUF != 0) state_q <= S_BUF_RD;
          S_BUF_WR: if (HAS_BUF != 0) begin
            nbyte_q <= nbyte_q + 2'd1;
            if (nbyte_q == 2'd3) begin
              hb_req   <= 1'b1;
              hb_we    <= 1'b1;
              hb_addr  <= baddr_q;
              hb_wdata <= {acc_q, rx_byte};
              baddr_q  <= baddr_q + 10'd1;
            end else begin
              acc_q <= {acc_q[15:0], rx_byte};
            end
          end
          S_BUF_RD: if (HAS_BUF != 0) nbyte_q <= nbyte_q + 2'd1;
          default: ;
        endcase
      end

      // the data plane, when the host leaves the bus free or is locked out
      dp_stop <= HAS_BUF != 0 && host_stop;
      if (dp_we_ok) begin
        bus_we <= dp_we;
        if (dp_we) begin
          bus_addr  <= dp_addr;
          bus_wdata <= dp_wdata;
        end
      end
      if (dp_pop_ok) begin
        rx_pop   <= dp_pop;
        rx_under <= 1'b0;
        if (dp_pop) rx_lane <= dp_lane;
      end
    end
  end

`ifdef FORMAL
  // formal/host_spi.sby proves this for every input sequence (k-induction); formal/README.md says why.
  reg f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @(*) if (!f_past_valid) assume(!rst_n);

  // P5: no register write and no RX pop unless the host selected the chip on the cycle before or the data
  // plane asked for it, and without the host no access of this port to BUF
  always @(posedge clk) begin
    if (f_past_valid && $past(rst_n) && $past(cs_s[1])) begin
      assert(!rx_under && !hb_req && !dp_stop);
      assert(!bus_we || $past(dp_we));
      assert(!rx_pop || $past(dp_pop));
    end
  end

  // the proof is not vacuous: a frame does write
  always @(*) if (f_past_valid && rst_n) cover(bus_we);
`endif

endmodule
