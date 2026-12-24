# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The controls: three protocols this chip already speaks, run through its pins and recorded.

Raspberry Pi's own uart_tx, spi_cpha0 and i2c programs, unchanged, send data derived from the test-vector
round. Each test writes samples.bin, plan.json and expected.txt, as a held-out test does.
"""
import json
import os
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
import test as chip  # noqa: E402  test/test.py: the programs, their settings, the I2C driver and target
from nandseq import host, isa  # noqa: E402

def write(decoder, wires, options, expected, clock_hz=chip.CLK_HZ):
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": decoder, "wires": wires, "options": options, "clock_hz": clock_hz}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in expected))


async def feed(h, data, lane=0):
    """Push bytes as the FIFO takes them."""
    for i in range(0, len(data), 4):
        while await h.read_reg(3) >> (8 * lane) & 15:           # FLEVEL: wait for an empty TX FIFO
            pass
        await h.xfer(host.push8(data[i:i + 4], lane))


@cocotb.test(skip=os.environ["CONTROL"] != "uart")
async def uart(dut):
    data = payload(RANDOMNESS, "uart", 64)
    h = await start(dut)
    await h.load(chip.UART_TX, **chip.uart_tx_config(1))
    await h.start()
    await ClockCycles(dut.clk, 100)
    await h.record()
    await feed(h, data)
    await h.stop_recording(5 * 80)
    write("uart", {"rx": chip.UART_PIN}, {"baudrate": chip.CLK_HZ // 8},
          [said for b in data for said in (("rx-start", "Start bit"), ("rx-data", f"{b:02X}"), ("rx-parity-ok", "Stop bit"))])


@cocotb.test(skip=os.environ["CONTROL"] != "spi")
async def spi(dut):
    data = payload(RANDOMNESS, "spi", 64)
    out, back = data[:32], data[32:]
    h = await start(dut)
    await h.load(chip.SPI_CPHA0, clkdiv=4, shiftctrl=chip.SPI_SHIFT, pinctrl=chip.SPI_PINS)
    target = chip.SpiTarget(dut, h, back, cpha=0)
    task = cocotb.start_soon(target.run(len(out)))
    await h.start()
    await ClockCycles(dut.clk, 100)
    await h.record()
    got = []
    for i in range(0, len(out), 4):
        await h.xfer(host.push8(out[i:i + 4]))
        got += [w & 0xFF for w in await h.pop(4)]              # by now the four answers are in
    await task
    await h.stop_recording()
    assert bytes(got) == back, "the chip's own view of MISO"
    write("spi", {"clk": chip.SPI_SCK, "mosi": chip.SPI_MOSI, "miso": chip.SPI_MISO}, {},
          [said for o, b in zip(out, back) for said in (("miso-data", f"{b:02X}"), ("mosi-data", f"{o:02X}"))])


class Target(chip.I2cTarget):
    """The I2C target of test/test.py on this bench: it only ever pulls a line low."""

    async def run(self):
        prev_scl, prev_sda = 1, 1
        self.dut.dev_out.value = 0
        while True:
            await FallingEdge(self.dut.clk)
            scl, sda = self.lines()
            if scl and prev_scl and prev_sda and not sda:
                self.state, self.bits, self.shift, self.sda_low = "addr", 0, 0, False
            elif scl and prev_scl and not prev_sda and sda:
                self.state, self.sda_low = "idle", False
            elif scl and not prev_scl:
                self.on_rise(sda)
            elif prev_scl and not scl:
                self.on_fall()
            self.dut.dev_oe.value = (self.sda_low << chip.SDA) | (self.scl_low << chip.SCL)
            prev_scl, prev_sda = self.lines()


@cocotb.test(skip=os.environ["CONTROL"] != "i2c")
async def i2c(dut):
    data = payload(RANDOMNESS, "i2c", 64)
    address = 0x08 + data[0] % 0x70                             # 0x08-0x77: the addresses the bus lets devices use
    h = await start(dut)
    target = Target(dut, addr=address)
    cocotb.start_soon(target.run())
    bus = chip.PioI2c(h, lane=2, freq=400_000)
    await bus.init()
    await h.record()
    said = []
    for i in range(3):
        pointer, body = data[1 + i] & 0xF8, data[8 + 8 * i:16 + 8 * i]
        assert await bus.write(address, [pointer, *body]) == 0
        assert await bus.write(address, [pointer]) == 0
        assert await bus.read(address, 8) == (0, body)
        for sent in ([pointer, *body], [pointer]):
            said += [("start", "Start"), ("address-write", f"Address write: {address:02X}"),
                     ("address-write", "Write"), ("ack", "ACK")]
            for b in sent:
                said += [("data-write", f"Data write: {b:02X}"), ("ack", "ACK")]
            said.append(("stop", "Stop"))
        said += [("start", "Start"), ("address-read", f"Address read: {address:02X}"),
                 ("address-read", "Read"), ("ack", "ACK")]
        for k, b in enumerate(body):
            said += [("data-read", f"Data read: {b:02X}"), ("nack", "NACK") if k == 7 else ("ack", "ACK")]
        said.append(("stop", "Stop"))
    await h.stop_recording()
    write("i2c", {"scl": chip.SCL, "sda": chip.SDA}, {}, said)


@cocotb.test(skip=os.environ["CONTROL"] != "listen")
async def listen(dut):
    """The other direction: Raspberry Pi's uart_rx hears the recorded UART wire, at a quarter of the speed
    because the host reads slowly. It must hear the same bytes, and not from a copy with one bit inverted."""
    data = payload(RANDOMNESS, "uart", 64)
    samples = read_samples(OUT.parent / "uart" / "samples.bin")
    bad = samples[:]
    start_bit = next(i for i in range(len(bad)) if not bad[i] >> chip.UART_PIN & 1)
    for i in range(start_bit + 8, start_bit + 16):              # bit 0 of the first byte
        bad[i] ^= 1 << chip.UART_PIN
    h = await start(dut)
    h.set_ui(chip.RX_PIN - 16, 1)
    await h.load(chip.UART_RX, clkdiv=4, execctrl=isa.execctrl(jmp_pin=chip.RX_PIN),
                 shiftctrl=isa.shiftctrl(out_shiftdir=1, in_shiftdir=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=chip.RX_PIN))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {chip.UART_PIN: chip.RX_PIN}, hold=4))
        heard = bytearray()
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0] >> 24)
        return bytes(heard)

    assert await hear(samples) == data
    assert await hear(bad) == bytes([data[0] ^ 1]) + data[1:]
