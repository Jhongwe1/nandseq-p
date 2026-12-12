# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P whole-chip tests (ISA v1, one lane).

Every test talks to the chip only through its pins, the way the demo board's microcontroller will, so
the same tests run on the RTL and on the gate-level netlist (make GATES=yes). The protocol programs
are Raspberry Pi's own pico-examples PIO programs, unchanged (programs/).
"""
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw"))
from nandseq import asm, host, isa  # noqa: E402
from nandseq.iss import Core, uart_decode  # noqa: E402

CLK_NS = 16.666          # 60 MHz demo-board clock (cocotb needs an even period in ps)
SPI_HALF = 6             # clock cycles per SCK half period: reads need > 3 (MISO latency)
SCK, MOSI, CS_N = 0, 1, 2
UART_PIN = 8             # uo_out[0]
RX_PIN = 19              # ui_in[3]
SPI_SCK, SPI_MOSI, SPI_MISO = 9, 10, 20    # uo_out[1], uo_out[2], ui_in[4]


def program(file, name):
    return next(p for p in asm.assemble_file(ROOT / "programs" / file) if p.name == name)


UART_TX = program("uart_tx.pio", "uart_tx")
UART_RX = program("uart_rx.pio", "uart_rx")
SPI_CPHA0 = program("spi.pio", "spi_cpha0")
SPI_CPHA1 = program("spi.pio", "spi_cpha1")


class Host:
    """Bit-banged SPI controller on ui_in[2:0], like the demo board's microcontroller."""

    def __init__(self, dut):
        self.dut, self.ui = dut, 1 << CS_N

    def set_ui(self, bit, level):
        self.ui = (self.ui | (1 << bit)) if level else (self.ui & ~(1 << bit))
        self.dut.ui_in.value = self.ui

    async def xfer(self, data):
        """Send one frame; return the bytes read on MISO."""
        self.set_ui(CS_N, 0)
        await ClockCycles(self.dut.clk, 4)
        reply = bytearray()
        for byte in data:
            value = 0
            for k in range(7, -1, -1):
                self.set_ui(MOSI, (byte >> k) & 1)
                await ClockCycles(self.dut.clk, SPI_HALF)
                value = (value << 1) | ((int(self.dut.uo_out.value) >> 7) & 1)
                self.set_ui(SCK, 1)
                await ClockCycles(self.dut.clk, SPI_HALF)
                self.set_ui(SCK, 0)
            reply.append(value)
        await ClockCycles(self.dut.clk, SPI_HALF)
        self.set_ui(CS_N, 1)
        await ClockCycles(self.dut.clk, 4)
        return bytes(reply)

    async def read_reg(self, index, count=1):
        words = host.words_from_reply(await self.xfer(host.read_regs(index, count)), 2)
        return words if count > 1 else words[0]

    async def write_reg(self, index, *values):
        await self.xfer(host.write_regs(index, *values))

    async def status(self):
        return (await self.xfer(host.status()))[1]

    async def pop(self, count):
        return host.words_from_reply(await self.xfer(host.pop32(count)), 1)

    async def load(self, prog, **cfg):
        for frame in host.load_frames(prog, **cfg):
            await self.xfer(frame)

    async def start(self):
        await self.write_reg(isa.REG_CTRL, isa.CTRL_EN)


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


async def capture(dut, cycles, shift=0):
    """Sample uo_out once per cycle, between rising edges; returns pin `shift` of uo_out... as ints."""
    trace = []
    for _ in range(cycles):
        await FallingEdge(dut.clk)
        trace.append((int(dut.uo_out.value) >> shift) & 0x7F)
    return trace


def uart_tx_config(clkdiv):
    return dict(clkdiv=clkdiv, execctrl=0,
                shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                pinctrl=isa.pinctrl(set_count=1, out_count=1, sideset_base=UART_PIN, set_base=UART_PIN,
                                    out_base=UART_PIN))


async def run_uart_tx(dut, clkdiv, data):
    h = await start(dut)
    await h.load(UART_TX, **uart_tx_config(clkdiv))
    await h.xfer(host.push8(data))
    recorder = cocotb.start_soon(capture(dut, 800 + (len(data) + 2) * 10 * 8 * clkdiv))
    await h.start()
    return h, await recorder


@cocotb.test()
async def test_registers_after_reset(dut):
    """ID and PIO reset values read back through the SPI port."""
    h = await start(dut)
    assert await h.read_reg(isa.REG_ID) == isa.ID_VALUE
    regs = await h.read_reg(isa.REG_CLKDIV, 4)
    assert regs == [isa.RESET_CLKDIV, isa.RESET_EXECCTRL, isa.RESET_SHIFTCTRL, isa.RESET_PINCTRL], [hex(r) for r in regs]
    await h.write_reg(isa.REG_PINCTRL, 0x12345678)
    assert await h.read_reg(isa.REG_PINCTRL) == 0x12345678


@cocotb.test()
async def test_uart_tx_fast(dut):
    """pico-examples uart_tx, unchanged: three bytes at 8 clock cycles per bit."""
    h, trace = await run_uart_tx(dut, 1, b"NSQ")
    data, errors = uart_decode(trace, 8)
    assert data == b"NSQ" and errors == 0, f"decoded {data!r}, {errors} framing errors"
    st = host.status_bits(await h.status())
    assert st["en"] and st["stalled"] and not st["txover"] and not st["illegal"], st


@cocotb.test()
async def test_uart_tx_115200(dut):
    """clkdiv 65 at 60 MHz: 115385 baud (+0.16 %), 520 clock cycles per bit."""
    _, trace = await run_uart_tx(dut, 65, b"OK!")
    data, errors = uart_decode(trace, 8 * 65)
    assert data == b"OK!" and errors == 0, f"decoded {data!r}, {errors} framing errors"


@cocotb.test()
async def test_uart_rx(dut):
    """pico-examples uart_rx, unchanged: receive three bytes, then flag a framing error on IRQ 4."""
    h = await start(dut)
    clkdiv = 2
    bit = 8 * clkdiv
    await h.load(UART_RX, clkdiv=clkdiv, execctrl=isa.execctrl(jmp_pin=RX_PIN),
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=RX_PIN))
    h.set_ui(RX_PIN - 16, 1)                                   # idle high
    await ClockCycles(dut.clk, 20)
    await h.start()

    async def send(byte, stop=1):
        for level in [0] + [(byte >> k) & 1 for k in range(8)] + [stop]:
            h.set_ui(RX_PIN - 16, level)
            await ClockCycles(dut.clk, bit)
        h.set_ui(RX_PIN - 16, 1)
        await ClockCycles(dut.clk, 2 * bit)

    for b in b"Hi!":
        await send(b)
    words = await h.pop(3)
    assert bytes(w >> 24 for w in words) == b"Hi!", [hex(w) for w in words]
    await send(0x55, stop=0)                                   # break the stop bit
    assert await h.read_reg(isa.REG_IRQ) & (1 << 4), "framing error should set IRQ flag 4"
    assert not host.status_bits(await h.status())["rx_not_empty"], "a bad frame must not be pushed"


class SpiTarget:
    """SPI mode 0/1 target on the pins: records MOSI, answers with a fixed byte sequence."""

    def __init__(self, dut, h, answers, cpha):
        self.dut, self.h, self.answers, self.cpha = dut, h, list(answers), cpha
        self.received = []

    async def run(self, nbytes):
        shift_out = self.answers.pop(0)
        bit, rx, last_sck = 0, 0, 0
        if self.cpha == 0:
            self.h.set_ui(SPI_MISO - 16, (shift_out >> 7) & 1)  # first bit valid before the first edge
        while len(self.received) < nbytes:
            await FallingEdge(self.dut.clk)
            uo = int(self.dut.uo_out.value)
            sck, mosi = (uo >> (SPI_SCK - 8)) & 1, (uo >> (SPI_MOSI - 8)) & 1
            sample = (sck and not last_sck) if self.cpha == 0 else (last_sck and not sck)
            launch = (last_sck and not sck) if self.cpha == 0 else (sck and not last_sck)
            if launch:
                self.h.set_ui(SPI_MISO - 16, (shift_out >> (7 - bit)) & 1)
            if sample:
                rx = (rx << 1) | mosi
                bit += 1
                if bit == 8:
                    self.received.append(rx)
                    bit, rx = 0, 0
                    shift_out = self.answers.pop(0) if self.answers else 0
            last_sck = sck


async def run_spi(dut, prog, cpha):
    h = await start(dut)
    await h.load(prog, clkdiv=4, shiftctrl=isa.shiftctrl(out_shiftdir=0, in_shiftdir=0, autopull=1, autopush=1,
                                                          pull_thresh=8, push_thresh=8),
                 pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=SPI_MOSI, sideset_base=SPI_SCK,
                                     in_base=SPI_MISO))
    tx, answers = b"\xA5\x3C\x0F", [0x5A, 0xC3, 0xF0]
    target = SpiTarget(dut, h, answers, cpha)
    task = cocotb.start_soon(target.run(len(tx)))
    await h.xfer(host.push8(tx))
    await h.start()
    await task
    await ClockCycles(dut.clk, 200)
    words = await h.pop(3)
    assert bytes(target.received) == tx, f"target saw {bytes(target.received).hex()}"
    assert [w & 0xFF for w in words] == [0x5A, 0xC3, 0xF0], [hex(w) for w in words]


@cocotb.test()
async def test_spi_mode0(dut):
    """pico-examples spi_cpha0, unchanged: full-duplex SPI controller, three bytes each way."""
    await run_spi(dut, SPI_CPHA0, cpha=0)


@cocotb.test()
async def test_spi_mode1(dut):
    """Same chip, another program (spi_cpha1): SPI mode 1 needs no new hardware."""
    await run_spi(dut, SPI_CPHA1, cpha=1)


@cocotb.test()
async def test_iss_lockstep(dut):
    """RTL (or gates) and the model agree on every lane output pin, every cycle, from the first change."""
    clkdiv, data = 3, b"\x00\xff\xa5"
    _, rtl = await run_uart_tx(dut, clkdiv, data)
    core = Core(UART_TX.words)
    cfg = uart_tx_config(clkdiv)
    regs = UART_TX.default_registers()
    core.clkdiv = isa.clkdiv(clkdiv)
    core.execctrl = regs["execctrl"]
    core.shiftctrl = cfg["shiftctrl"]
    core.pinctrl = (regs["pinctrl"] & (7 << 29)) | (cfg["pinctrl"] & ~(7 << 29))
    core.txf.extend(b * 0x01010101 for b in data)
    core.en = 1
    iss = []
    for _ in range(len(rtl)):
        core.step()
        iss.append(core.uo_lane)
    first = lambda t: next(i for i, v in enumerate(t) if v != t[0])   # noqa: E731
    r0, i0 = first(rtl), first(iss)
    n = min(len(rtl) - r0, len(iss) - i0)
    assert n > len(data) * 10 * 8 * clkdiv, "trace too short to cover the bytes"
    for k in range(n):
        assert rtl[r0 + k] == iss[i0 + k], f"cycle {k} after the first change: RTL {rtl[r0 + k]:#04x}, model {iss[i0 + k]:#04x}"
    assert uart_decode(rtl, 8 * clkdiv)[0] == data
    dut._log.info(f"RTL and model agree on {n} consecutive cycles")


@cocotb.test()
async def test_fifo_overflow_and_restart(dut):
    """Five pushes into the 4-entry FIFO: level 4 and TXOVER; RESTART clears both."""
    h = await start(dut)
    await h.xfer(host.push8(b"12345"))
    st = host.status_bits(await h.status())
    assert st["tx_level"] == 4 and st["txover"], st
    assert await h.read_reg(isa.REG_FDEBUG) & isa.FDEBUG_TXOVER
    await h.write_reg(isa.REG_CTRL, isa.CTRL_RESTART)
    assert await h.status() == 0x00


@cocotb.test()
async def test_force_and_irq(dut):
    """A forced instruction drives a pin on the stopped lane; the host sets and clears IRQ flags."""
    h = await start(dut)
    await h.write_reg(isa.REG_PINCTRL, isa.pinctrl(set_count=2, set_base=8))
    await h.xfer(host.force(0xE003))                           # set pins, 3
    await ClockCycles(dut.clk, 4)
    assert int(dut.uo_out.value) & 0x03 == 0x03
    await h.xfer(host.force(0xE081))                           # set pindirs, 1 on pins 8-9: no effect, not a uio pin
    assert int(dut.uio_oe.value) == 0
    await h.write_reg(isa.REG_PINCTRL, isa.pinctrl(set_count=3, set_base=0))
    await h.xfer(host.force(0xE087))                           # set pindirs, 7 on uio[2:0]
    await ClockCycles(dut.clk, 4)
    assert int(dut.uio_oe.value) == 0x07
    await h.write_reg(isa.REG_IRQ_FORCE, 0x81)
    assert await h.read_reg(isa.REG_IRQ) == 0x81
    await h.write_reg(isa.REG_IRQ, 0x01)
    assert await h.read_reg(isa.REG_IRQ) == 0x80
    await h.start()
    await h.xfer(host.force(0xE000))                           # refused while running
    assert await h.read_reg(isa.REG_FDEBUG) & isa.FDEBUG_FORCE_ERR
