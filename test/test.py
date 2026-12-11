# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P spike tests.

Every test talks to the chip only through its pins, the way the demo-board
microcontroller will, so the same tests run on the RTL and on the gate-level
netlist (make GATES=yes).
"""
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from nandseq.isa import UART_TX, assemble  # noqa: E402
from nandseq.iss import Lane, uart_decode  # noqa: E402

CLK_NS = 16.666          # 60 MHz demo-board clock (cocotb needs an even period in ps)
SPI_HALF = 6             # clock cycles per SCK half period: reads need > 3 (MISO latency)
SCK, MOSI, CS_N = 0, 1, 2
CMD_WRITE_IMEM, CMD_TXF_PUSH, CMD_WRITE_CFG, CMD_READ_STATUS = 0x01, 0x02, 0x03, 0x04
PIN_MASK = 0x7F          # uo_out[6:0] are lane pins; uo_out[7] is MISO

PROGRAM = assemble(UART_TX)


class Host:
    """Bit-banged SPI master on ui_in, like the demo board's microcontroller."""

    def __init__(self, dut):
        self.dut, self.ui = dut, 1 << CS_N

    def _drive(self):
        self.dut.ui_in.value = self.ui

    def _set(self, bit, level):
        self.ui = (self.ui | (1 << bit)) if level else (self.ui & ~(1 << bit))
        self._drive()

    async def xfer(self, data):
        """Send one frame; return the bytes read on MISO."""
        self._set(CS_N, 0)
        await ClockCycles(self.dut.clk, 4)
        reply = bytearray()
        for byte in data:
            value = 0
            for k in range(7, -1, -1):
                self._set(MOSI, (byte >> k) & 1)
                await ClockCycles(self.dut.clk, SPI_HALF)
                value = (value << 1) | ((int(self.dut.uo_out.value) >> 7) & 1)
                self._set(SCK, 1)
                await ClockCycles(self.dut.clk, SPI_HALF)
                self._set(SCK, 0)
            reply.append(value)
        await ClockCycles(self.dut.clk, SPI_HALF)
        self._set(CS_N, 1)
        await ClockCycles(self.dut.clk, 4)
        return bytes(reply)

    async def load_program(self, words, addr=0):
        payload = bytearray([CMD_WRITE_IMEM, addr])
        for w in words:
            payload += bytes([w >> 8, w & 0xFF])
        await self.xfer(payload)

    async def write_cfg(self, index, *values):
        await self.xfer(bytes([CMD_WRITE_CFG, index, *values]))

    async def push(self, data):
        await self.xfer(bytes([CMD_TXF_PUSH, *data]))

    async def status(self):
        return (await self.xfer(bytes([CMD_READ_STATUS, 0x00])))[1]

    async def setup_uart(self, clkdiv, pin=0):
        await self.load_program(PROGRAM)
        await self.write_cfg(1, clkdiv >> 8, clkdiv & 0xFF,      # CLKDIV
                             (1 << 4) | pin,                     # OUTCFG: 1 pin at `pin`
                             (1 << 4) | pin)                     # SETCFG: 1 pin at `pin`


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 1 << CS_N
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return Host(dut)


async def capture(dut, cycles):
    """Sample the lane pins once per cycle, between rising edges."""
    trace = []
    for _ in range(cycles):
        await FallingEdge(dut.clk)
        trace.append(int(dut.uo_out.value) & PIN_MASK)
    return trace


async def run_uart(dut, clkdiv, data):
    host = await start(dut)
    await host.setup_uart(clkdiv)
    await host.push(data)
    # Record from before the lane starts: at clkdiv 1 the first byte is already
    # on the wire while the EN frame is still finishing.
    recorder = cocotb.start_soon(capture(dut, 600 + (len(data) + 2) * 11 * 8 * clkdiv))
    await host.write_cfg(0, 0x01)                                 # CTRL.EN = 1
    trace = await recorder
    return host, trace


@cocotb.test()
async def test_uart_tx_fast(dut):
    """The UART program sends three bytes at 8 clock cycles per bit."""
    host, trace = await run_uart(dut, 1, b"NSQ")
    data, errors = uart_decode(trace, 8)
    assert data == b"NSQ" and errors == 0, f"decoded {data!r}, {errors} framing errors"
    st = await host.status()
    assert st & 0x20, f"lane should still be enabled, status {st:#04x}"
    assert st & 0x40, f"lane should be stalled on PULL with an empty FIFO, status {st:#04x}"
    assert not st & 0x90, f"no overflow and no illegal instruction expected, status {st:#04x}"


@cocotb.test()
async def test_uart_tx_115200(dut):
    """clkdiv 65 at 60 MHz: 115385 baud, 520 cycles per bit."""
    _, trace = await run_uart(dut, 65, b"OK!")
    data, errors = uart_decode(trace, 8 * 65)
    assert data == b"OK!" and errors == 0, f"decoded {data!r}, {errors} framing errors"


@cocotb.test()
async def test_iss_lockstep(dut):
    """RTL and ISS agree on every lane pin, every cycle, from the first pin change on."""
    clkdiv, data = 3, b"\x00\xff\xa5"
    _, rtl = await run_uart(dut, clkdiv, data)
    lane = Lane(PROGRAM, clkdiv=clkdiv, out_base=0, out_count=1, set_base=0, set_count=1)
    for b in data:
        lane.push(b)
    iss = []
    for _ in range(len(rtl)):
        lane.clock()
        iss.append(lane.pins & PIN_MASK)
    first = lambda t: next(i for i, v in enumerate(t) if v != t[0])   # first pin change
    r0, i0 = first(rtl), first(iss)
    n = min(len(rtl) - r0, len(iss) - i0)
    assert n > len(data) * 10 * 8 * clkdiv, "trace too short to cover the bytes"
    for k in range(n):
        assert rtl[r0 + k] == iss[i0 + k], (
            f"cycle {k} after the first pin change: RTL pins {rtl[r0 + k]:#04x}, ISS {iss[i0 + k]:#04x}")
    assert uart_decode(rtl, 8 * clkdiv)[0] == data
    dut._log.info(f"RTL and ISS agree on {n} consecutive cycles")


@cocotb.test()
async def test_fifo_overflow_and_restart(dut):
    """Five pushes into the 4-entry FIFO: level 4, sticky overflow; RESTART clears both."""
    host = await start(dut)
    await host.push(b"12345")
    st = await host.status()
    assert st & 0x07 == 4 and st & 0x80, f"expected level 4 and overflow, status {st:#04x}"
    await host.write_cfg(0, 0x02)                                 # CTRL.RESTART
    st = await host.status()
    assert st == 0x00, f"expected a clean status after RESTART, got {st:#04x}"
