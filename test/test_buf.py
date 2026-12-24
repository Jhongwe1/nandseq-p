# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""BUF (v2 draft): the rules B1-B9 of docs/isa.md 14.1, through the pins of the whole chip, on the RTL
and on the gate-level netlist, on a chip with two lanes or more. The SRAM is IHP's behavioural model
(test/sram_model). A chip without BUF runs test_nobuf.py instead; test/port/ has the same rules under
thousands of random frames.
"""
import random

import cocotb
from cocotb.triggers import ClockCycles

import test as chip
from test import ABSENT, CS_N, MOSI, SCK, SPI_HALF, start
from build import BUF_WORDS as N
from nandseq import host, isa
from nandseq.buf import STATUS, UNKNOWN, Buf


async def shift(h, data, bits=None, half=SPI_HALF, tail=SPI_HALF, gap=4):
    """One frame that ends after `bits` SCK rising edges (all by default), `half` clock cycles to an SCK
    half period; CS_N rises `tail` cycles after the last edge and stays high for `gap`. Returns MISO
    where the host samples it, one string of 0, 1 or x for each byte that was started."""
    bits = 8 * len(data) if bits is None else bits
    levels = ""
    h.set_ui(CS_N, 0)
    h.set_ui(MOSI, data[0] >> 7)
    await ClockCycles(h.dut.clk, 4)
    for i in range(bits):
        levels += str(h.dut.uo_out.value)[0]
        h.set_ui(SCK, 1)
        if i == bits - 1:
            break
        await ClockCycles(h.dut.clk, half)
        h.set_ui(SCK, 0)
        h.set_ui(MOSI, (data[(i + 1) // 8] >> (7 - (i + 1) % 8)) & 1)
        await ClockCycles(h.dut.clk, half)
    await ClockCycles(h.dut.clk, tail)
    h.set_ui(CS_N, 1)
    h.set_ui(SCK, 0)
    await ClockCycles(h.dut.clk, gap)
    return [levels[i:i + 8] for i in range(0, len(levels), 8)]


async def write(h, addr, words, **kw):
    return await shift(h, host.buf_write(addr, words), **kw)


async def read(h, addr, count, **kw):
    data = [int(b, 2) for b in (await shift(h, host.buf_read(addr, count), **kw))[4:]]
    return host.words_from_reply(bytes(data), 0)


@cocotb.test()
async def test_buf_info(dut):
    """B1: DP_INFO gives the number of words the chip was built with, and cannot be written."""
    h = await start(dut)
    assert N in (512, 1024), "this build has no BUF: run COCOTB_TEST_MODULES=test,test_onfi,test_nobuf"
    assert await h.read_reg(isa.REG_DP_INFO) == N
    await h.write_reg(isa.REG_DP_INFO, 0xFFFFFFFF)
    assert await h.read_reg(isa.REG_DP_INFO) == N
    assert await h.read_reg(isa.REG_DP_INFO - 1, 3) == [0, N, 0], "its neighbours are free indexes"


@cocotb.test()
async def test_buf_write_then_read(dut):
    """B2: words at consecutive addresses, most significant byte first; after the last word comes word 0."""
    h = await start(dut)
    rng = random.Random(1)
    await write(h, 5, [0x11223344, 0x55667788])
    reply = await shift(h, host.buf_read(5, 2))
    assert [int(b, 2) for b in reply[4:]] == [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88]
    for addr, count in ((0, 8), (rng.randrange(N - 40), 33), (N - 3, 6)):     # the last one wraps
        words = [rng.getrandbits(32) for _ in range(count)]
        await write(h, addr, words)
        got = await read(h, addr, count)
        assert got == words, f"addr {addr}: wrote {[hex(w) for w in words]}, read {[hex(w) for w in got]}"
    assert await read(h, 0, 3) == words[3:], "the wrapped write put its last 3 words at 0..2"


@cocotb.test()
async def test_buf_ignores_the_address_bits_above_its_size(dut):
    """B2: an address counts modulo N, in both commands."""
    h = await start(dut)
    for k, bit in enumerate(b for b in range(16) if 1 << b >= N):
        word = 0xA5000000 + bit
        await write(h, (1 << bit) + 7 + k, [word])
        assert await read(h, 7 + k, 1) == [word], f"write with address bit {bit} set"
        assert await read(h, (0xFFFF & ~(N - 1)) + 7 + k, 1) == [word], "read with every high bit set"


@cocotb.test()
async def test_buf_many_frames_and_registers(dut):
    """B2, B5: single-word frames at random addresses, read back in another order, with register reads in
    between: each word lands at its own address, and a frame sees what the frames before it wrote."""
    h = await start(dut)
    rng = random.Random(2)
    ident = await h.read_reg(isa.REG_ID)
    mem = {}
    for _ in range(40):
        a, w = rng.randrange(N), rng.getrandbits(32)
        await write(h, a, [w])
        mem[a] = w
        if rng.random() < 0.2:
            assert await read(h, a, 1) == [w], "right after it was written"
    assert await h.read_reg(isa.REG_ID) == ident
    for a in rng.sample(sorted(mem), len(mem)):
        assert await read(h, a, 1) == [mem[a]], f"addr {a}"


@cocotb.test()
async def test_buf_writes_whole_words_only(dut):
    """B3: CS_N rises after each of the 32 bits of a word in turn; only the last frame writes it."""
    h = await start(dut)
    old, new = 0x0F0F1234, 0xF0F0EDCB                       # every bit differs
    await write(h, 9, [old, old])
    for bits in range(1, 32):
        await write(h, 9, [new], bits=24 + bits)
    assert await read(h, 9, 1) == [old], "a word that did not arrive whole was written"
    await write(h, 9, [new, ~new], bits=24 + 32 + 31)
    assert await read(h, 9, 2) == [new, old], "the words before the cut one are written, the cut one is not"


@cocotb.test()
async def test_buf_reading_changes_nothing(dut):
    """B4: read frames that end at any bit, some of them past the end of BUF, leave every word alone."""
    h = await start(dut)
    rng = random.Random(3)
    first = [rng.getrandbits(32) for _ in range(6)]
    await write(h, N - 3, first)
    for bits in [*range(1, 34, 4), 40, 47, 63, 64, 65, 95, 96, 100]:
        await shift(h, host.buf_read(N - 3, 6), bits=bits)
    assert await read(h, N - 3, 6) == first


@cocotb.test()
async def test_buf_status_on_miso(dut):
    """B6: every byte that returns no word of BUF carries the status byte."""
    h = await start(dut)
    await h.push32([1, 2, 3, 4], lane=1)                     # lane 1's TX FIFO is full
    status = f"{0b0010 | ABSENT:08b}"
    assert await write(h, 1, [0, 0]) == [status] * 11
    reply = await shift(h, host.buf_read(1, 2))
    assert reply == [status] * 4 + ["0" * 8] * 8


@cocotb.test()
async def test_buf_at_the_limits_of_spi(dut):
    """B7: SCK at clk/4 for writes and clk/8 for reads; CS_N low for 2 cycles after the last edge and
    high for 2 between frames. Bursts, so that a word that comes too late shows."""
    h = await start(dut)
    rng = random.Random(4)
    fast_write, fast_read = dict(half=2, tail=2, gap=2), dict(half=4, tail=2, gap=2)
    for addr in (0, N - 5):
        words = [rng.getrandbits(32) for _ in range(12)]
        await write(h, addr, words[:7], **fast_write)
        await write(h, addr + 7, words[7:], **fast_write)
        assert await read(h, addr, 12, **fast_read) == words
        assert await read(h, addr + 4, 1, **fast_read) == [words[4]]


@cocotb.test()
async def test_buf_after_a_reset(dut):
    """B8: nothing is promised about BUF's content after a reset, but the port and BUF work again, also
    when the reset cut a frame in the middle of a word."""
    h = await start(dut)
    await write(h, 3, [0x33333333])
    h.set_ui(CS_N, 0)
    frame = host.buf_write(3, [0x44444444, 0x55555555])
    for i in range(8 * 5 + 3):
        h.set_ui(MOSI, (frame[i // 8] >> (7 - i % 8)) & 1)
        await ClockCycles(dut.clk, SPI_HALF)
        h.set_ui(SCK, 1)
        await ClockCycles(dut.clk, SPI_HALF)
        h.set_ui(SCK, 0)
    dut.rst_n.value = 0
    h.set_ui(CS_N, 1)
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    assert await h.read_reg(isa.REG_DP_INFO) == N
    await write(h, 2, [1, 2, 3])
    assert await read(h, 2, 3) == [1, 2, 3]


@cocotb.test()
async def test_buf_leaves_the_lanes_alone(dut):
    """B9: a lane sends the same UART bytes, cycle for cycle, with and without BUF frames going on, and
    those frames change no register, FIFO or flag."""
    h = await start(dut)
    await h.load(chip.UART_TX, **chip.uart_tx_config(3))
    await h.push32([0x01020304, 0x05060708], lane=1)
    regs = [isa.REG_CTRL, isa.REG_FDEBUG, isa.REG_FLEVEL, isa.REG_IRQ, isa.REG_DBG_PADOUT, isa.REG_NSDEBUG]

    async def send(traffic):
        await h.xfer(host.push8(b"NAND"))
        recorder = cocotb.start_soon(chip.capture(dut, 1500 + 6 * 10 * 8 * 3))
        await h.start()
        if traffic:
            await write(h, 100, [0xFFFFFFFF, 0x00000000, 0x12345678])
            assert await read(h, 100, 3) == [0xFFFFFFFF, 0x00000000, 0x12345678]
        trace = await recorder
        state = [await h.read_reg(r) for r in regs]
        await h.stop()
        await h.write_reg(isa.REG_FDEBUG, 0xFFFFFFFF)
        first = next(i for i in range(1, len(trace)) if trace[i - 1] & 1 and not trace[i] & 1)      # start bit
        return trace[first - 12:first + 1500], state

    quiet, busy = await send(False), await send(True)
    assert chip.uart_decode([v & 1 for v in quiet[0]], 8 * 3)[0][:4] == b"NAND"
    assert busy == quiet
    assert await h.pop(1) == [0], "no RX FIFO filled up"


@cocotb.test()
async def test_buf_random_frames(dut):
    """All of B2-B6 at once: random frames, one in three cut short, against the model (nandseq/buf.py)."""
    h = await start(dut)
    rng = random.Random(5)
    model, status = Buf(N), f"{ABSENT:08b}"
    for n in range(60):
        addr = rng.choice([rng.randrange(8), N - 1 - rng.randrange(4), rng.randrange(N)]) + rng.choice([0, 0, 0xFC00])
        count = rng.randint(1, 4)
        data = host.buf_write(addr, [rng.getrandbits(32) for _ in range(count)]) if rng.random() < 0.5 else host.buf_read(addr, count)
        bits = rng.randint(1, 8 * len(data)) if rng.random() < 1 / 3 else 8 * len(data)
        seen = await shift(h, data, bits=bits)
        for i, (got, want) in enumerate(zip(seen, model.frame(data, bits))):
            if want is not UNKNOWN:
                want = status if want is STATUS else f"{want:08b}"
                assert got == want[:len(got)], f"frame {n} ({data.hex(' ')}, {bits} bits): MISO byte {i}"
