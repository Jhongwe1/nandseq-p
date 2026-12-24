# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P whole-chip tests (ISA v1.1, four lanes; a v2 chip may have fewer, docs/isa.md 14.2).

Every test talks to the chip only through its pins, the way the demo board's microcontroller will, so
the same tests run on the RTL and on the gate-level netlist (make GATES=yes). The protocol programs
are Raspberry Pi's own pico-examples PIO programs, unchanged (programs/).
"""
import math
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw"))
from nandseq import asm, host, isa  # noqa: E402
from nandseq.iss import Core, uart_decode  # noqa: E402

from build import LANES  # noqa: E402

CLK_HZ = 40_000_000      # info.yaml clock_hz
CLK_NS = 25              # cocotb needs an even period in ps
SPI_HALF = 6             # clock cycles per SCK half period: reads need > 3 (MISO latency)
SCK, MOSI, CS_N = 0, 1, 2
UART_PIN = 8             # uo_out[0]
RX_PIN = 19              # ui_in[3]
SPI_SCK, SPI_MOSI, SPI_MISO = 9, 10, 20    # uo_out[1], uo_out[2], ui_in[4]
SDA, SCL = 2, 3          # uio[2], uio[3]: I2C needs bidirectional pins, and SCL = SDA + 1


ABSENT = 0b1111 & ~((1 << LANES) - 1)      # the lanes that this chip does not have, one bit each


def needs_lanes(count):
    """Skip a test on a chip with fewer lanes. cocotb does not print the reason, so this does."""
    def mark(test):
        why = f"needs {count} lanes, and this chip has {LANES}"
        if LANES < count:
            cocotb.log.warning("skipping %s: it %s", test.__name__, why)
        return cocotb.skipif(LANES < count, reason=why)(test)
    return mark


def program(file, name):
    return next(p for p in asm.assemble_file(ROOT / "programs" / file) if p.name == name)


UART_TX = program("uart_tx.pio", "uart_tx")
UART_RX = program("uart_rx.pio", "uart_rx")
SPI_CPHA0 = program("spi.pio", "spi_cpha0")
SPI_CPHA1 = program("spi.pio", "spi_cpha1")
I2C = program("i2c.pio", "i2c")
SET_SCL_SDA = program("i2c.pio", "set_scl_sda")


TOGGLE = asm.assemble_one(".program toggle\n.wrap_target\n    set pins, 1 [3]\n    set pins, 0 [3]\n.wrap\n")


class Host:
    """Bit-banged SPI controller on ui_in[2:0], like the demo board's microcontroller."""

    def __init__(self, dut):
        self.dut, self.ui = dut, 1 << CS_N
        self.en = 0                                    # lanes this host has started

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
        return host.status_bits((await self.xfer(host.status()))[1])

    async def pop(self, count, lane=0):
        return host.words_from_reply(await self.xfer(host.pop32(count, lane)), 2)

    async def push32(self, words, lane=0):
        await self.xfer(host.push32(words, lane))

    async def force(self, instr, lane=0):
        await self.xfer(host.force(instr, lane))

    async def load(self, prog, lane=0, **cfg):
        for frame in host.load_frames(prog, lane, **cfg):
            await self.xfer(frame)

    async def start(self, mask=1):
        """Enable lanes with one CTRL write, their dividers restarted together (pio_enable_sm_mask_in_sync)."""
        self.en |= mask
        await self.write_reg(isa.REG_CTRL, isa.ctrl(enable=self.en, clkdiv_restart=mask))

    async def stop(self, mask=1):
        self.en &= ~mask
        await self.write_reg(isa.REG_CTRL, isa.ctrl(enable=self.en))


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
    """Sample uo_out[6:0] once per cycle, between rising edges."""
    trace = []
    for _ in range(cycles):
        await FallingEdge(dut.clk)
        trace.append(int(dut.uo_out.value) & 0x7F)
    return trace


def uart_tx_config(clkdiv, pin=UART_PIN):
    return dict(clkdiv=clkdiv, execctrl=0,
                shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                pinctrl=isa.pinctrl(set_count=1, out_count=1, sideset_base=pin, set_base=pin, out_base=pin))


async def run_uart_tx(dut, clkdiv, data):
    h = await start(dut)
    await h.load(UART_TX, **uart_tx_config(clkdiv))
    await h.xfer(host.push8(data))
    recorder = cocotb.start_soon(capture(dut, 800 + (len(data) + 2) * 10 * 8 * clkdiv))
    await h.start()
    return h, await recorder


@cocotb.test()
async def test_registers_after_reset(dut):
    """ID, configuration info and every lane's PIO reset values read back through the SPI port."""
    h = await start(dut)
    assert await h.read_reg(isa.REG_ID) == isa.ID_VALUE
    assert await h.read_reg(isa.REG_DBG_CFGINFO) == isa.cfginfo(LANES)
    for k in range(LANES):
        regs = await h.read_reg(isa.reg_sm(k, isa.SM_CLKDIV), 3)
        assert regs == [isa.RESET_CLKDIV, isa.RESET_EXECCTRL, isa.RESET_SHIFTCTRL], [hex(r) for r in regs]
        assert await h.read_reg(isa.reg_sm(k, isa.SM_PINCTRL)) == isa.RESET_PINCTRL
    last = LANES - 1
    await h.write_reg(isa.reg_sm(last, isa.SM_PINCTRL), 0x12345678)
    assert await h.read_reg(isa.reg_sm(last, isa.SM_PINCTRL)) == 0x12345678
    if last:
        assert await h.read_reg(isa.reg_sm(last - 1, isa.SM_PINCTRL)) == isa.RESET_PINCTRL


@cocotb.test()
async def test_lanes_that_are_there_and_not(dut):
    """L1, L2, L3, L4: DBG_CFGINFO alone says how many lanes there are. A lane that is not there reads as
    stopped, empty and with a full TX FIFO, and what is written to it does nothing, to no lane. One CTRL
    write with all four bits starts the lanes that are there, on one edge."""
    h = await start(dut)
    lanes = isa.lane_count(await h.read_reg(isa.REG_DBG_CFGINFO))
    assert lanes == LANES
    there, all_four = (1 << lanes) - 1, 0b1111
    empty = (all_four << 24) | (ABSENT << 16) | (all_four << 8)                   # TXEMPTY, TXFULL, RXEMPTY
    assert await h.read_reg(isa.REG_FSTAT) == empty
    assert await h.status() == {"rx_not_empty": 0, "tx_full": ABSENT}
    # everything a host can write to a lane, to each one that is not there
    for k in range(lanes, 4):
        await h.xfer(host.push32([1, 2, 3, 4, 5], lane=k))
        await h.xfer(host.push8(b"x", lane=k))
        await h.force(0xE03F, lane=k)                                             # set x, 31
        await h.write_reg(isa.reg_sm(k, isa.SM_CLKDIV), 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF)
        await h.write_reg(isa.reg_sm(k, isa.SM_PINCTRL), 0xFFFFFFFF)
        assert await h.pop(2, lane=k) == [0, 0]
        assert await h.read_reg(isa.reg_rxf(k)) == 0
        assert await h.read_reg(isa.reg_sm(k, isa.SM_CLKDIV), isa.SM_STRIDE) == [0] * isa.SM_STRIDE
        assert await h.read_reg(isa.reg_lane_dbg(k, 0), 7) == [0] * 7
    assert await h.read_reg(isa.REG_FSTAT) == empty
    assert await h.status() == {"rx_not_empty": 0, "tx_full": ABSENT}
    for reg in (isa.REG_CTRL, isa.REG_FDEBUG, isa.REG_NSDEBUG, isa.REG_FLEVEL, isa.REG_IRQ, isa.REG_DBG_PADOUT):
        assert await h.read_reg(reg) == 0, f"register {reg:#04x}: a lane that is not there left a trace"
    for k in range(lanes):                                                        # and the others are as after reset
        assert await h.read_reg(isa.reg_lane_dbg(k, 0), 7) == [0, 0, 0, 0, 32 << 8, 0, 0], f"lane {k}"
        assert await h.read_reg(isa.reg_sm(k, isa.SM_CLKDIV), 3) == [isa.RESET_CLKDIV, isa.RESET_EXECCTRL, isa.RESET_SHIFTCTRL]
        assert await h.read_reg(isa.reg_sm(k, isa.SM_PINCTRL)) == isa.RESET_PINCTRL
    # the units that name a lane keep the number, and nothing comes of it
    await h.write_reg(isa.REG_NSCTRL, all_four)
    await h.write_reg(isa.REG_CRC_CTRL, isa.crc_ctrl(lane=3))
    assert [await h.read_reg(r) for r in (isa.REG_NSCTRL, isa.REG_CRC_CTRL)] == [all_four, isa.crc_ctrl(lane=3)]
    for k in range(lanes):
        await h.load(TOGGLE, lane=k, clkdiv=3, pinctrl=isa.pinctrl(set_count=1, set_base=8 + k))
    recorder = cocotb.start_soon(capture(dut, 1500))
    await ClockCycles(dut.clk, 20)
    await h.start(all_four)
    trace = await recorder
    assert await h.read_reg(isa.REG_CTRL) == there
    moves = [[i for i in range(1, len(trace)) if (trace[i] ^ trace[i - 1]) >> k & 1] for k in range(4)]
    assert len(moves[0]) >= 4 and all(moves[k] == (moves[0] if k < lanes else []) for k in range(4)), moves


@cocotb.test()
async def test_uart_tx_fast(dut):
    """pico-examples uart_tx, unchanged: three bytes at 8 clock cycles per bit."""
    h, trace = await run_uart_tx(dut, 1, b"NSQ")
    data, errors = uart_decode(trace, 8)
    assert data == b"NSQ" and errors == 0, f"decoded {data!r}, {errors} framing errors"
    assert await h.read_reg(isa.REG_CTRL) == 1
    assert await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31, "lane 0 should wait on an empty FIFO"
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << 24, "TXSTALL only"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0


@cocotb.test()
async def test_uart_tx_115200(dut):
    """The nearest integer divider: at 40 MHz clkdiv 43, 116279 baud (+0.94 %), 344 cycles per bit."""
    clkdiv = round(CLK_HZ / (8 * 115200))
    _, trace = await run_uart_tx(dut, clkdiv, b"OK!")
    data, errors = uart_decode(trace, 8 * clkdiv)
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
    assert not (await h.status())["rx_not_empty"], "a bad frame must not be pushed"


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


SPI_SHIFT = isa.shiftctrl(out_shiftdir=0, in_shiftdir=0, autopull=1, autopush=1, pull_thresh=8, push_thresh=8)
SPI_PINS = isa.pinctrl(set_count=0, out_count=1, out_base=SPI_MOSI, sideset_base=SPI_SCK, in_base=SPI_MISO)


async def run_spi(dut, prog, cpha):
    h = await start(dut)
    await h.load(prog, clkdiv=4, shiftctrl=SPI_SHIFT, pinctrl=SPI_PINS)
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
    """Five pushes into lane 1's 4-entry FIFO: level 4 and TXOVER; RESTART of lane 1 clears both."""
    h = await start(dut)
    await h.xfer(host.push8(b"12345", lane=1))
    assert (await h.status())["tx_full"] == 0b0010 | ABSENT
    assert await h.read_reg(isa.REG_FLEVEL) == 4 << 8
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << (16 + 1)          # TXOVER, lane 1
    await h.write_reg(isa.REG_CTRL, isa.ctrl(restart=0b0010))
    assert await h.read_reg(isa.REG_FLEVEL) == 0
    assert await h.read_reg(isa.REG_FDEBUG) == 0


@cocotb.test()
@needs_lanes(3)
async def test_rx_register_reads_pop(dut):
    """Reading RXFn through READ_REG pops it, as on PIO; an empty read returns 0 and sets RXUNDER."""
    h = await start(dut)
    await h.write_reg(isa.reg_sm(2, isa.SM_SHIFTCTRL), isa.shiftctrl())
    for v in (0x11, 0x22):
        await h.write_reg(isa.reg_lane_dbg(2, isa.DBG_X), 0)       # read-only: ignored
        await h.force(0xE020 | v & 31, lane=2)                     # set x, v
        await h.force(0x4020, lane=2)                              # in x, 32
        await h.force(0x8000, lane=2)                              # push noblock
    assert await h.read_reg(isa.reg_rxf(2)) == 0x11
    assert await h.read_reg(isa.reg_rxf(2)) == 0x02                # 0x22 & 31
    assert await h.read_reg(isa.reg_rxf(2)) == 0
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << (8 + 2)        # RXUNDER, lane 2


@cocotb.test()
async def test_force_and_irq(dut):
    """A forced instruction drives a pin on a stopped lane; the host sets and clears IRQ flags."""
    h = await start(dut)
    await h.write_reg(isa.reg_sm(0, isa.SM_PINCTRL), isa.pinctrl(set_count=2, set_base=8))
    await h.force(0xE003)                                      # set pins, 3
    await ClockCycles(dut.clk, 4)
    assert int(dut.uo_out.value) & 0x03 == 0x03
    await h.force(0xE081)                                      # set pindirs, 1 on pins 8-9: no effect, not a uio pin
    assert int(dut.uio_oe.value) == 0
    await h.write_reg(isa.reg_sm(0, isa.SM_PINCTRL), isa.pinctrl(set_count=3, set_base=0))
    await h.force(0xE087)                                      # set pindirs, 7 on uio[2:0]
    await ClockCycles(dut.clk, 4)
    assert int(dut.uio_oe.value) == 0x07
    await h.write_reg(isa.REG_PAD_OEINV, 0x05)                 # invert the output enables of uio[0] and uio[2]
    assert int(dut.uio_oe.value) == 0x02
    assert await h.read_reg(isa.REG_DBG_PADOE) == 0x7F07       # the lanes' own directions
    await h.write_reg(isa.REG_IRQ_FORCE, 0x81)
    assert await h.read_reg(isa.REG_IRQ) == 0x81
    await h.write_reg(isa.REG_IRQ, 0x01)
    assert await h.read_reg(isa.REG_IRQ) == 0x80
    await h.start()
    await h.force(0xE000)                                      # refused while running
    assert await h.read_reg(isa.REG_NSDEBUG) == 1 << 8         # FORCE_ERR, lane 0


# ------------------------------------------------------------------ several lanes at once
@cocotb.test()
async def test_two_lanes_uart_and_spi_at_once(dut):
    """Lane 0 runs uart_tx while lane 1 runs spi_cpha0, both from one memory, started by one write."""
    h = await start(dut)
    clkdiv = 2
    await h.load(UART_TX, lane=0, offset=0, **uart_tx_config(clkdiv))
    await h.load(SPI_CPHA0, lane=1, offset=len(UART_TX.words), clkdiv=4, shiftctrl=SPI_SHIFT, pinctrl=SPI_PINS)
    msg, tx, answers = b"UART+SPI", b"\x81\x42\x24", [0x18, 0xE7, 0x5A]
    await h.xfer(host.push8(msg[:4], lane=0))
    await h.xfer(host.push8(tx, lane=1))
    target = SpiTarget(dut, h, answers, cpha=0)
    spi = cocotb.start_soon(target.run(len(tx)))
    recorder = cocotb.start_soon(capture(dut, 600 + (len(msg) + 2) * 10 * 8 * clkdiv))
    await h.start(0b11)
    await ClockCycles(dut.clk, 4 * 10 * 8 * clkdiv)
    await h.xfer(host.push8(msg[4:], lane=0))                  # top up lane 0 while both run
    await spi
    trace = await recorder
    data, errors = uart_decode(trace, 8 * clkdiv)
    assert data == msg and errors == 0, f"UART decoded {data!r}, {errors} framing errors"
    assert bytes(target.received) == tx, f"SPI target saw {bytes(target.received).hex()}"
    words = await h.pop(3, lane=1)
    assert [w & 0xFF for w in words] == answers, [hex(w) for w in words]
    assert await h.read_reg(isa.REG_NSDEBUG) == 0


@cocotb.test()
@needs_lanes(4)
async def test_four_lanes_start_together(dut):
    """One CTRL write starts four lanes with their dividers restarted: their pins move on the same edge."""
    h = await start(dut)
    for k in range(4):
        await h.load(TOGGLE, lane=k, clkdiv=3, pinctrl=isa.pinctrl(set_count=1, set_base=8 + k))
    recorder = cocotb.start_soon(capture(dut, 1500))         # the CTRL frame itself takes ~700 cycles
    await ClockCycles(dut.clk, 20)
    await h.start(0b1111)
    trace = await recorder
    changes = [[i for i in range(1, len(trace)) if (trace[i] ^ trace[i - 1]) >> k & 1] for k in range(4)]
    assert len(changes[0]) >= 4 and all(c == changes[0] for c in changes), changes
    assert all(b - a == 4 * 3 for a, b in zip(changes[0], changes[0][1:])), changes[0]


HANDSHAKE = asm.assemble_one("""
.program handshake
; lane 0 starts at 0, lane 1 at `other`. Each raises its pin when it may go on.
    irq set 0            ; lane 0: tell lane 1
    wait 1 irq 1         ; ...and wait for its answer
    set pins, 1
    jmp end
public other:
    wait 1 irq 0         ; lane 1: wait for lane 0
    set pins, 1 [7]
    irq set 1            ; answer 8 ticks later
public end:
    jmp end
""")


@cocotb.test()
async def test_two_lanes_wait_for_each_other(dut):
    """IRQ flags synchronize lanes with exact, documented latencies, seen on the pins."""
    h = await start(dut)
    other, end = HANDSHAKE.symbol("other"), HANDSHAKE.symbol("end")
    wraps = isa.execctrl(wrap_top=end, wrap_bottom=end)
    await h.load(HANDSHAKE, lane=0, execctrl=wraps, pinctrl=isa.pinctrl(set_count=1, set_base=8))
    await h.load(HANDSHAKE, lane=1, execctrl=wraps, pinctrl=isa.pinctrl(set_count=1, set_base=9), entry="other")
    recorder = cocotb.start_soon(capture(dut, 1200))
    await ClockCycles(dut.clk, 10)
    await h.start(0b11)
    trace = await recorder
    rise = [next(i for i, v in enumerate(trace) if v >> k & 1) for k in range(2)]
    # Edge 1: lane 0 sets flag 0. Edge 2: lane 1's wait sees it and ends. Edge 3: lane 1's pin rises;
    # that SET takes 1 + 7 ticks. Edge 11: lane 1 sets flag 1. Edge 12: lane 0's wait ends. Edge 13: its pin.
    assert rise[0] - rise[1] == (1 + 7) + 1 + 1, rise
    assert await h.read_reg(isa.REG_IRQ) == 0, "both waits clear the flag they waited for"


# ------------------------------------------------------------------ I2C: pico-examples i2c.pio, unchanged
class I2cTarget:
    """An EEPROM-like I2C target on the pull-up bus: 7-bit address, register pointer, auto-increment.
    It drives uio_in with the wired-AND of everyone's pull-downs, so the chip reads the real bus."""

    def __init__(self, dut, addr, stretch=0):
        self.dut, self.addr, self.stretch = dut, addr, stretch
        self.mem = bytearray(256)
        self.ptr = 0
        self.state, self.bits, self.shift = "idle", 0, 0
        self.sda_low = self.scl_low = False
        self.match = self.first = False
        self.tx = 0
        self.hold = 0
        self.starts = 0

    def lines(self):
        oe, out = int(self.dut.uio_oe.value), int(self.dut.uio_out.value)
        chip_low = lambda p: (oe >> p) & 1 and not (out >> p) & 1   # noqa: E731
        return int(not (chip_low(SCL) or self.scl_low)), int(not (chip_low(SDA) or self.sda_low))

    def on_rise(self, sda):
        if self.state in ("idle", "nak"):
            return
        self.bits += 1
        if self.state in ("addr", "write"):
            if self.bits <= 8:
                self.shift = ((self.shift << 1) | sda) & 0xFF
            if self.bits == 8:
                if self.state == "addr":
                    self.match = (self.shift >> 1) == self.addr
                elif self.first:
                    self.ptr, self.first = self.shift, False
                else:
                    self.mem[self.ptr] = self.shift
                    self.ptr = (self.ptr + 1) & 0xFF
            elif self.bits == 9:
                self.bits = self.shift_bits = 0
                if self.state == "addr":
                    if not self.match:
                        self.state = "nak"
                    elif self.shift & 1:
                        self.state, self.tx = "read", self.mem[self.ptr]
                    else:
                        self.state, self.first = "write", True
                self.shift = 0
        elif self.state == "read" and self.bits == 9:
            self.bits = 0
            self.ptr = (self.ptr + 1) & 0xFF
            if sda == 0:                                         # the controller acknowledged: next byte
                self.tx = self.mem[self.ptr]
            else:
                self.state = "nak"

    def on_fall(self):
        if self.state in ("addr", "write"):
            self.sda_low = self.bits == 8 and (self.state == "write" or self.match)
            if self.bits == 8 and self.state == "write" and self.stretch:
                self.scl_low, self.hold = True, self.stretch        # stretch the clock over the ACK
        elif self.state == "read":
            self.sda_low = self.bits < 8 and not (self.tx >> (7 - self.bits)) & 1
        else:
            self.sda_low = False

    async def run(self):
        prev_scl, prev_sda = 1, 1
        while True:
            await FallingEdge(self.dut.clk)
            if self.hold:
                self.hold -= 1
                self.scl_low = self.hold > 0
            scl, sda = self.lines()
            if scl and prev_scl and prev_sda and not sda:        # START or repeated START
                self.state, self.bits, self.shift, self.sda_low = "addr", 0, 0, False
                self.starts += 1
            elif scl and prev_scl and not prev_sda and sda:      # STOP
                self.state, self.sda_low = "idle", False
            elif scl and not prev_scl:
                self.on_rise(sda)
            elif prev_scl and not scl:
                self.on_fall()
            scl, sda = self.lines()
            self.dut.uio_in.value = (sda << SDA) | (scl << SCL)
            prev_scl, prev_sda = scl, sda


ICOUNT_LSB, FINAL_LSB, DATA_LSB, NAK_LSB = 10, 9, 1, 0      # pio_i2c.c's TX word layout
SC0_SD0, SC0_SD1, SC1_SD0, SC1_SD1 = SET_SCL_SDA.words      # the instruction table, in its order


MOV_ISR_NULL = 0xA0C3                                       # pio_encode_mov(pio_isr, pio_null)


class PioI2c:
    """pico-examples pio_i2c.c (commit 0d62f75), ported line by line to the SPI host. The differences:
    a 16-bit FIFO write is a 32-bit push of the halfword twice (what an RP2040 halfword write puts on
    the bus), and error recovery restarts the stopped lane instead of forcing instructions into a
    running one (D5)."""

    def __init__(self, h, lane, freq):
        self.h, self.lane, self.freq = h, lane, freq

    async def init(self):                                     # i2c_program_init()
        h, k = self.h, self.lane
        clkdiv = math.ceil(CLK_HZ / (32 * self.freq))          # integer divider: round down the frequency
        pins = isa.pinctrl(out_count=1, out_base=SDA, set_count=1, set_base=SDA, in_base=SDA, sideset_base=SCL)
        await h.load(I2C, lane=k, clkdiv=clkdiv, execctrl=isa.execctrl(jmp_pin=SDA, wrap_top=0, wrap_bottom=0),
                     shiftctrl=isa.shiftctrl(out_shiftdir=0, autopull=1, pull_thresh=16,
                                             in_shiftdir=0, autopush=1, push_thresh=8),
                     pinctrl=pins, entry="entry_point")
        both = (1 << SDA) | (1 << SCL)
        await h.write_reg(isa.REG_PAD_OEINV, both)             # gpio_set_oeover(..., GPIO_OVERRIDE_INVERT)
        # pio_sm_set_pins_with_mask / set_pindirs_with_mask: SET instructions with a temporary PINCTRL
        await h.write_reg(isa.reg_sm(k, isa.SM_PINCTRL), isa.pinctrl(set_count=2, set_base=SDA))
        await h.force(0xE003, k)                               # set pins, 3
        await h.force(0xE083, k)                               # set pindirs, 3
        await h.force(0xE000, k)                               # set pins, 0
        regs = I2C.default_registers()
        await h.write_reg(isa.reg_sm(k, isa.SM_PINCTRL), (regs["pinctrl"] & (7 << 29)) | pins)
        await h.write_reg(isa.REG_IRQ, 1 << k)                 # pio_interrupt_clear(pio, sm)
        await h.force(I2C.symbol("entry_point"), k)            # jmp entry_point
        await h.start(1 << k)

    async def check_error(self):
        return (await self.h.read_reg(isa.REG_IRQ)) >> self.lane & 1

    async def put16(self, data):
        while (await self.h.status())["tx_full"] >> self.lane & 1:
            pass
        await self.h.push32([(data << 16) | data], self.lane)

    async def put_or_err(self, data):
        while (await self.h.status())["tx_full"] >> self.lane & 1:
            if await self.check_error():
                return
        if not await self.check_error():
            await self.h.push32([(data << 16) | data], self.lane)

    async def start_cond(self):
        # the third instruction clears the ISR shift count, which saturated during the last write
        for w in (2 << ICOUNT_LSB, SC1_SD0, SC0_SD0, MOV_ISR_NULL):
            await self.put_or_err(w)

    async def stop_cond(self):
        for w in (2 << ICOUNT_LSB, SC0_SD0, SC1_SD0, SC1_SD1):
            await self.put_or_err(w)

    async def rx_enable(self, en):
        reg = isa.reg_sm(self.lane, isa.SM_SHIFTCTRL)
        v = await self.h.read_reg(reg)
        await self.h.write_reg(reg, (v | (1 << 16)) if en else (v & ~(1 << 16)))

    async def wait_idle(self):
        bit = 1 << (24 + self.lane)                            # FDEBUG TXSTALL for this lane
        await self.h.write_reg(isa.REG_FDEBUG, bit)
        while not (await self.h.read_reg(isa.REG_FDEBUG) & bit or await self.check_error()):
            pass

    async def resume_after_error(self):
        h, k = self.h, self.lane
        await h.stop(1 << k)
        await h.write_reg(isa.REG_CTRL, isa.ctrl(enable=h.en, restart=1 << k))   # drains the FIFOs too
        await h.force(I2C.symbol("entry_point"), k)            # jmp wrap_bottom
        await h.write_reg(isa.REG_IRQ, 1 << k)
        await h.start(1 << k)

    async def finish(self):
        await self.stop_cond()
        await self.wait_idle()
        if await self.check_error():
            await self.resume_after_error()
            await self.stop_cond()
            return -1
        return 0

    async def write(self, addr, data):
        await self.start_cond()
        await self.rx_enable(False)
        await self.put16((addr << 2) | 1)
        for i, byte in enumerate(data):
            if await self.check_error():
                break
            await self.put_or_err((byte << DATA_LSB) | ((i == len(data) - 1) << FINAL_LSB) | 1)
        return await self.finish()

    async def read(self, addr, n):
        await self.start_cond()
        await self.rx_enable(True)
        while (await self.h.status())["rx_not_empty"] >> self.lane & 1:
            await self.h.pop(1, self.lane)
        await self.put16((addr << 2) | 3)
        out, tx_remain, first = [], n, True
        while (tx_remain or len(out) < n) and not await self.check_error():
            st = await self.h.status()
            if tx_remain and not st["tx_full"] >> self.lane & 1:
                tx_remain -= 1
                await self.put16((0xFF << 1) | (0 if tx_remain else (1 << FINAL_LSB) | (1 << NAK_LSB)))
            if st["rx_not_empty"] >> self.lane & 1:
                w = (await self.h.pop(1, self.lane))[0]
                if first:
                    first = False                              # the address byte comes back first
                else:
                    out.append(w & 0xFF)
        return await self.finish(), bytes(out)


async def run_i2c(dut, freq, stretch=0):
    h = await start(dut)
    target = I2cTarget(dut, addr=0x50, stretch=stretch)
    cocotb.start_soon(target.run())
    bus = PioI2c(h, lane=2, freq=freq)
    await bus.init()
    assert await bus.write(0x50, [0x10, 0xDE, 0xAD, 0xBE, 0xEF]) == 0
    assert target.mem[0x10:0x14] == b"\xDE\xAD\xBE\xEF"
    assert await bus.write(0x50, [0x11]) == 0                  # set the pointer, then read 3 bytes
    assert await bus.read(0x50, 3) == (0, b"\xAD\xBE\xEF")
    assert await bus.write(0x2A, [0x00]) == -1                 # nobody answers: NAK, then recovery
    assert await bus.write(0x50, [0x20, 0x5A]) == 0
    assert target.mem[0x20] == 0x5A
    return target


@cocotb.test()
@needs_lanes(3)
async def test_i2c_100k(dut):
    """pico-examples i2c.pio, unchanged, at 96.2 kHz (clkdiv 13): write, read back, NAK and recover."""
    await run_i2c(dut, 100_000)


@cocotb.test()
@needs_lanes(3)
async def test_i2c_400k_with_clock_stretching(dut):
    """The same program at 312.5 kHz (clkdiv 4), with a target that stretches SCL over every write ACK."""
    target = await run_i2c(dut, 400_000, stretch=300)
    assert target.starts >= 5
