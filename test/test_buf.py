# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""BUF (v2 draft): the host writes and reads the SRAM through the SPI port, commands 0x09 BUF_WRITE
and 0x0A BUF_READ (src/nandseq_host_spi.v, src/nandseq_dp.v). Whole-chip tests through the pins, on
IHP's behavioural model of the macro (test/sram_model)."""
import random

import cocotb

from test import Host, start  # noqa: F401  (Host: the SPI controller the other tests use)

BUF_WRITE, BUF_READ = 0x09, 0x0A


def buf_words(dut):
    try:
        return 1 << int(dut.user_project.BUF_AW.value)
    except AttributeError:
        return 1024


def write_frame(addr, words):
    frame = bytearray([BUF_WRITE, (addr >> 8) & 0xFF, addr & 0xFF])
    for w in words:
        frame += w.to_bytes(4, "big")
    return bytes(frame)


def read_frame(addr, count):
    return bytes([BUF_READ, (addr >> 8) & 0xFF, addr & 0xFF, 0]) + bytes(4 * count)


async def buf_write(h, addr, words):
    await h.xfer(write_frame(addr, words))


async def buf_read(h, addr, count):
    reply = await h.xfer(read_frame(addr, count))
    data = reply[4:]                                   # command, address, dummy: status bytes
    return [int.from_bytes(data[4 * i:4 * i + 4], "big") for i in range(count)]


@cocotb.test()
async def test_buf_write_then_read(dut):
    h = await start(dut)
    rng = random.Random(1)
    n = buf_words(dut)
    for addr, count in ((0, 8), (rng.randrange(n - 40), 33), (n - 3, 6)):   # the last one wraps
        words = [rng.getrandbits(32) for _ in range(count)]
        await buf_write(h, addr, words)
        got = await buf_read(h, addr, count)
        assert got == words, f"addr {addr}: wrote {[hex(w) for w in words]}, read {[hex(w) for w in got]}"
    # the wrapped write put its last 3 words at 0..2
    got = await buf_read(h, 0, 3)
    assert got == words[3:], (got, words[3:])


@cocotb.test()
async def test_buf_many_frames_and_registers(dut):
    """Single-word frames at random addresses, read back in another order, with register reads in
    between: the BUF commands leave the v1.2 registers alone, and each word lands at its own address."""
    h = await start(dut)
    rng = random.Random(2)
    n = buf_words(dut)
    ident = await h.read_reg(0x80)
    mem = {}
    for _ in range(40):
        a, w = rng.randrange(n), rng.getrandbits(32)
        await buf_write(h, a, [w])
        mem[a] = w
    assert await h.read_reg(0x80) == ident
    for a in rng.sample(sorted(mem), len(mem)):
        assert (await buf_read(h, a, 1)) == [mem[a]], f"addr {a}"
