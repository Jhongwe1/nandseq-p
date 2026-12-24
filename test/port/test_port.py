# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Random SPI frames into the host port and the data plane, against the model of BUF (sw/nandseq/buf.py,
the rules of docs/isa.md 14.1).

Every seed mixes BUF frames (any 16-bit address, 0 to 6 words) with register reads and unknown
commands. SCK is not in step with clk: its rate is random up to the limits of B7, and so is its phase.
CS_N comes as late and leaves as early as B7 allows, and in one frame of three it rises at a random
bit. MISO is sampled twice for each bit: 3 clock cycles after the edge that changes it, when B7 says
that it is there, and at SCK's rising edge. After each frame the words around the ones it wrote are
compared with the model, and all of BUF at the end of each seed, not only what a frame reads back.
"""
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw"))
from nandseq import host, isa  # noqa: E402
from nandseq.buf import STATUS, UNKNOWN, Buf  # noqa: E402

CLK_NS = 25
BUF_AW = int(os.environ["BUF_AW"])
WORDS = 1 << BUF_AW if BUF_AW else 0
SEEDS, SEED0, FRAMES = (int(os.environ[k]) for k in ("SEEDS", "SEED0", "FRAMES"))
WRITE_MIN, READ_MIN = 4, 8                       # B7: clock cycles in one SCK period, at the least
MISO_NS = 3 * CLK_NS + 0.5                       # B7: MISO is there 3 clock cycles after SCK or CS_N fell


def core_reg(index):
    """What port_tb.v answers for a register of nandseq_core."""
    return (0xC5 << 24) | (index << 16) | ((~index & 0xFF) << 8) | 0x3A if index < 0xB0 else 0


async def ns(t):
    await Timer(round(t * 1000), unit="ps")


async def frame(dut, data, bits, period, rng):
    """Shift out `bits` bits of `data`; return MISO as B7 promises it and as the host samples it."""
    half, promised, seen = period * CLK_NS / 2, [], []

    async def low(t):                                     # SCK is low for t ns, then it rises
        early = min(MISO_NS, t)
        await ns(early)
        promised.append(dut.miso.value)
        if t > early:
            await ns(t - early)
        seen.append(dut.miso.value)

    dut.cs_n.value = 0
    dut.mosi.value = data[0] >> 7
    await low(4 * CLK_NS)                                 # B7: CS_N falls 4 cycles before SCK rises
    for i in range(bits):
        dut.sck.value = 1
        await ns(half)
        if i < bits - 1:
            dut.sck.value = 0
            dut.mosi.value = (data[(i + 1) // 8] >> (7 - (i + 1) % 8)) & 1
            await low(half)
    rest = 2 * CLK_NS - half                              # B7: CS_N stays low 2 cycles after SCK rose
    if rest > 0:
        await ns(rest)
    dut.cs_n.value = 1
    dut.sck.value = 0
    await ns(2 * CLK_NS)                                  # B7: and high for 2 cycles
    if rng.random() < 0.5:
        await ns(rng.uniform(0, 6 * CLK_NS))              # the phase of the next frame
    return promised, seen


def compare(seen, want, status, what):
    """MISO against the model, bit by bit; bytes that carry an unknown word say nothing."""
    for i, level in enumerate(seen):
        byte = want[i // 8]
        if byte is UNKNOWN:
            continue
        byte = status if byte is STATUS else byte
        assert str(level) == str((byte >> (7 - i % 8)) & 1), \
            f"{what}: MISO bit {i} (byte {i // 8}) is {level}, the model says {byte:#04x} for that byte"


def random_frame(rng, written):
    """(bytes, True if the host reads MISO). `written`: addresses that frames before this one wrote."""
    kind = rng.choices(["write", "read", "info", "reg", "other"], [8, 8, 1, 2, 1])[0]
    top = rng.choice([0, 0, rng.getrandbits(16) & ~(max(WORDS, 1) - 1)])          # B2: ignored bits
    near_end = rng.random() < 0.4 and WORDS
    addr = (top | (rng.randrange(WORDS - 4, WORDS) if near_end else rng.randrange(max(WORDS, 1)))) & 0xFFFF
    if rng.random() < 0.5:
        addr = (addr & ~(max(WORDS, 1) - 1) & 0xFFFF) | (addr & 7)                # often the same few words
    count = rng.randint(0, 6)
    if kind == "read" and written and rng.random() < 0.8:                         # where there is something to read
        addr = (rng.choice(written) - rng.randint(0, 2)) % WORDS | (top & ~(WORDS - 1) & 0xFFFF)
    if kind == "write":
        return host.buf_write(addr, [rng.getrandbits(32) for _ in range(count)]), rng.random() < 0.3
    if kind == "read":
        data = bytearray(host.buf_read(addr, count))
        data[3:] = rng.randbytes(len(data) - 3)                                   # the host may send anything here
        return bytes(data), True
    if kind == "info":
        return host.read_regs(isa.REG_DP_INFO, 1), True
    if kind == "reg":
        return host.read_regs(rng.choice([isa.REG_CTRL, isa.REG_ID, 0xAF, 0xB1, 0xFF]), rng.randint(1, 2)), True
    return bytes([rng.choice([0x00, 0x0B, 0x0C, 0x49, 0x8A, 0xFF])]) + rng.randbytes(rng.randint(3, 12)), True


def expected(model, data, bits):
    if data[0] in (host.CMD_BUF_WRITE, host.CMD_BUF_READ):
        return model.frame(data, bits)
    want = [STATUS] * ((bits + 7) // 8)
    if data[0] == host.CMD_READ_REG:
        for i in range(2, len(want)):
            index = data[1] + (i - 2) // 4
            value = WORDS if index == isa.REG_DP_INFO else core_reg(index & 0xFF)
            want[i] = (value >> (24 - 8 * ((i - 2) % 4))) & 0xFF
    return want


@cocotb.test()
async def port_against_model(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    stats = {"frames": 0, "cut": 0, "words written": 0, "words read": 0}
    memory = dut.dp.g_buf.g_mem.sram.i_SRAM_1P_behavioral_bm_bist.memory if WORDS else None
    model = Buf(WORDS)
    for seed in range(SEED0, SEED0 + SEEDS):
        rng = random.Random(seed)
        dut.cs_n.value, dut.sck.value, dut.mosi.value, dut.rst_n.value = 1, 0, 0, 0
        dut.status.value = status = rng.getrandbits(8)
        await ClockCycles(dut.clk, 3)
        dut.rst_n.value = 1
        await ClockCycles(dut.clk, 2)
        await ns(rng.uniform(1, CLK_NS - 1))
        model.reset()                                     # B8: nothing is known about BUF any more
        written = []
        for n in range(FRAMES):
            data, reads = random_frame(rng, written[-40:])
            bits = rng.randint(1, 8 * len(data)) if rng.random() < 1 / 3 else 8 * len(data)
            low = READ_MIN if reads else WRITE_MIN
            period = rng.choice([low, low, rng.uniform(low, 3 * low)])
            what = f"seed {seed} frame {n}: {data.hex(' ')} cut after {bits} bits, SCK period {period:.2f} clk"
            promised, seen = await frame(dut, data, bits, period, rng)
            before = list(model.mem)
            want = expected(model, data, bits)
            if reads:
                compare(promised, want, status, what + ", 3 cycles after the edge")
                compare(seen, want, status, what)
            if WORDS:
                await ClockCycles(dut.clk, 6)             # past the last access
                changed = [a for a in range(WORDS) if model.mem[a] != before[a]]
                written += changed
                near = {(a + d) % WORDS for a in changed or [int.from_bytes(data[1:3], "big")] for d in range(-8, 9)}
                for a in sorted(near):
                    if model.mem[a] is not UNKNOWN:
                        assert str(memory[a].value) == f"{model.mem[a]:032b}", \
                            f"{what}: BUF[{a}] is {memory[a].value}, the model says {model.mem[a]:#010x}"
                stats["words written"] += len(changed)
            await ns(rng.uniform(0, CLK_NS))
            stats["frames"] += 1
            stats["cut"] += bits < 8 * len(data)
            stats["words read"] += sum(isinstance(b, int) for b in want) // 4 if data[0] == host.CMD_BUF_READ else 0
        for a in range(WORDS):                            # and once per seed, all of it
            if model.mem[a] is not UNKNOWN:
                assert int(memory[a].value) == model.mem[a], f"seed {seed}: BUF[{a}] at the end"
    cocotb.log.info("%d words of BUF, seeds %d-%d: %s", WORDS, SEED0, SEED0 + SEEDS - 1, stats)
