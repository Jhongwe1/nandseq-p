# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""avr_pdi: the chip is the programmer of an XMEGA microcontroller, and the bench plays the XMEGA.

A message is one PDI instruction with its operands and, if it loads something, the device's answer. The host
pushes the bytes of the instruction and pops the bytes of the answer; the chip does the rest. The numbers in
brackets are sections of Atmel's XMEGA A manual (8077I). Its figure 29-14 is the table of the instructions.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

PROGRAM = asm.assemble_file(Path(__file__).with_name("avr_pdi.pio"))[0]
DATA, CLK = 0, 1                        # uio[0] is PDI_DATA; uio[1] is PDI_CLK, the XMEGA's reset pin
CLK_HZ, CLKDIV = 40_000_000, 2          # 8 ticks a bit: PDI_CLK has 2.5 MHz

LDS, LD, STS, ST, LDCS, REPEAT, STCS, KEY = range(8)        # bits 7:5 of an instruction
STATUS, RESET, CTRL = range(3)                              # the registers that LDCS and STCS reach
NVM_KEY = 0x1289AB45CDD888FF                                # the one key that the manual gives (29.5.3)
GUARD = [128, 64, 32, 16, 8, 4, 2, 2]                       # idle bits before an answer, by CTRL (table 29-1)


def exists(op):
    """Is this byte an instruction? 67 are (figure 29-14); in the others a bit or a value is reserved."""
    return op & 31 < {LDS: 16, LD: 12, STS: 16, ST: 12, LDCS: 3, REPEAT: 4, STCS: 3, KEY: 1}[op >> 5]


def messages(data):
    """[(the instruction in words, what the programmer sends, what the device answers)], all from the payload:
    until each of the eight instructions has been there, and at least 32. What they send is a list of numbers,
    each as its bytes on the wire: the instruction itself, an address, a count, a key, or a piece of data."""
    rest = iter(data)

    def field(bits, allowed=lambda value: True):
        """The next field of the payload, as prompt.md says: big-endian, the lowest bits, skip what is not allowed."""
        while True:
            value = int.from_bytes([next(rest) for _ in range((bits + 7) // 8)], "big") & (1 << bits) - 1
            if allowed(value):
                return value

    def numbers(size, times=1):
        """Numbers of `size` bytes, as they go on the wire: the lowest byte first (29.6.2)."""
        return [field(8 * size).to_bytes(size, "little") for _ in range(times)]

    out, seen = [], set()
    ctrl, count = 0, None                                   # what CTRL holds; the count, right after a REPEAT
    while len(seen) < 8 or len(out) < 32 or count is not None:
        # REPEAT is for LD and ST: the manual does not say if a repeated LDS or STS gets its address again
        op = field(8, lambda v: exists(v) and (count is None or v >> 5 in (LD, ST)))
        cmd, a, b = op >> 5, (op >> 2 & 3) + 1, (op & 3) + 1            # a, b: the sizes, in bytes
        runs, count = (count or 0) + 1, None
        pointer = ["*(ptr)", "*(ptr++)", "ptr", None][a - 1]
        operands, answer = [], []
        if cmd == LDS:
            text, operands, answer = f"LDS a{a}, m{b}", numbers(a), numbers(b)
        elif cmd == STS:
            text, operands = f"STS a{a}, i{b}", numbers(a) + numbers(b)
        elif cmd == LD:
            text, answer = f"LD {pointer} m{b}", numbers(b, runs)
        elif cmd == ST:
            text, operands = f"ST {pointer} i{b}", numbers(b, runs)
        elif cmd == REPEAT:
            # The count is the length of what follows: up to 2^32 times 4 bytes. Its lowest 4 bits keep that short.
            count = field(8 * b) & 15
            text, operands = f"REPEAT i{b}", [count.to_bytes(b, "little")]
        elif cmd == KEY:
            text, operands = "KEY i8", [NVM_KEY.to_bytes(8, "little")]
        else:                                               # the bits that are not reserved (29.7)
            reg = op & 15
            if reg == STATUS:
                value = field(1) << 1                       # NVMEN
            elif reg == RESET:
                value = field(8 if cmd == STCS else 1)      # it reads as one bit: is the device in reset?
            elif cmd == STCS:
                value = ctrl = field(3)                     # the guard time...
            else:
                value = ctrl                                # ...reads as it was written
            name = ["status", "reset", "ctrl"][reg]
            if cmd == STCS:
                text, operands = f"STCS {name}, i1", [bytes([value])]
            else:
                text, answer = f"LDCS {name}, m1", [bytes([value])]
        out.append((text, [bytes([op]), *operands], answer))
        seen.add(cmd)
    return out


class Xmega:
    """The PDI of an XMEGA. It knows nothing but the two wires and the data that it shall answer: it finds the
    instructions by itself, and checks what the manual asks of a programmer."""

    def __init__(self, dut, answers):
        self.dut, self.answers = dut, iter(answers)
        self.heard = bytearray()
        self.level = 0                                      # of PDI_DATA; a weak pull-down holds it at first

    async def clk(self, level):
        """Wait until PDI_CLK has this level; return how many cycles of the chip's clock that took. Meanwhile
        the bus keeper holds PDI_DATA at its last level whenever nobody drives it (29.3.8)."""
        for cycles in range(1, CLK_HZ // 10_000):
            await FallingEdge(self.dut.clk)
            wires = int(self.dut.uio.value)
            if self.level != wires >> DATA & 1:
                self.level ^= 1
                self.dut.pull.value = 0xFF ^ (self.level ^ 1) << DATA
            if wires >> CLK & 1 == level:
                return cycles
        raise AssertionError("PDI_CLK is slower than 10 kHz: that switches the PDI off (29.3.2)")

    async def bit(self, out=None):
        """One cycle of PDI_CLK: after it falls, the device may send a bit; when it rises, both sides read the
        wire. The device drives only a bit that differs from the last one, and leaves the others to the keeper."""
        await self.clk(0)
        self.dut.dev_oe.value = (out is not None and out != self.level) << DATA
        self.dut.dev_out.value = (out or 0) << DATA
        await self.clk(1)
        return self.level

    async def enable(self):
        """Longer than a reset pulse, up to 1 us, PDI_DATA is high and PDI_CLK still; then, within 100 us, come
        16 cycles of PDI_CLK with PDI_DATA high (29.3.1)."""
        while not self.level:
            await FallingEdge(self.dut.clk)
            self.level = int(self.dut.uio.value) >> DATA & 1
        self.dut.pull.value = 0xFF
        steady = await self.clk(0)
        assert 1e-6 < steady / CLK_HZ < 100e-6, f"PDI_DATA was high for {steady} cycles before the first clock"
        await self.clk(1)
        for _ in range(15):
            await self.bit()
            assert self.level, "PDI_DATA must stay high for 16 clock cycles"

    async def take(self, count):
        """Frames from the programmer: a start bit, 8 data bits, even parity, two stop bits (29.3.3)."""
        for _ in range(count):
            while await self.bit():
                pass                                        # idle
            bits = [await self.bit() for _ in range(11)]
            assert sum(bits[:9]) % 2 == 0 and bits[9:] == [1, 1], f"parity or stop bits are wrong: {bits}"
            self.heard.append(sum(bit << i for i, bit in enumerate(bits[:8])))
        return self.heard[len(self.heard) - count:]

    async def answer(self, count, guard):
        """The guard time, the frames, and then the one idle bit that the programmer owes (29.3.7)."""
        for _ in range(guard):
            assert await self.bit(), "the programmer sends in the guard time"
        for i in range(count):
            byte = next(self.answers)
            bits = [byte >> k & 1 for k in range(8)]
            pause = [1] * (byte % 4 if i else 0)            # a device may leave idle bits between its bytes (29.3.5)
            for level in (*pause, 0, *bits, sum(bits) % 2, 1, 1):
                assert await self.bit(level) == level, "somebody else drives PDI_DATA"
        assert await self.bit(), "no idle bit after the answer"

    async def run(self):
        await self.enable()
        guard, runs = GUARD[0], 1
        while True:
            [op] = await self.take(1)
            assert exists(op), f"{op:#04x} is not an instruction"
            cmd, a, b = op >> 5, (op >> 2 & 3) + 1, (op & 3) + 1
            operands = await self.take({LDS: a, STS: a + b, ST: runs * b, REPEAT: b, STCS: 1, KEY: 8}.get(cmd, 0))
            if cmd in (LDS, LD, LDCS):
                await self.answer({LDS: b, LD: runs * b, LDCS: 1}[cmd], guard)
            if cmd == STCS and op & 15 == CTRL:
                guard = GUARD[operands[0] & 7]
            runs = int.from_bytes(operands, "little") + 1 if cmd == REPEAT else 1


async def push(h, data):
    """The host: bytes into the TX FIFO, as it has room for them."""
    while data:
        room = 4 - (await h.read_reg(isa.REG_FLEVEL) & 15)
        if room:
            await h.xfer(host.push8(data[:room]))
            data = data[room:]


async def pop(h, count):
    """The host: the device's bytes from the RX FIFO. Each comes with its parity and stop bits, as on the wire."""
    frames = []
    while len(frames) < count:
        frames += [w >> 21 for w in await h.pop(await h.read_reg(isa.REG_FLEVEL) >> 4 & 15)]
    assert all(f >> 9 == 3 and (f & 0x1FF).bit_count() % 2 == 0 for f in frames)
    return bytes(f & 0xFF for f in frames)


@cocotb.test(timeout_time=200, timeout_unit="ms")
async def avr_pdi(dut):
    said = messages(payload(RANDOMNESS, "avr_pdi", 1 << 16))
    sent, answers = (b"".join(number for m in said for number in m[i]) for i in (1, 2))
    h = await start(dut, pull=0xFF ^ 1 << DATA)
    device = Xmega(dut, answers)
    cocotb.start_soon(device.run())
    # wrap_top=0, because load() ORs this into the program's own .wrap
    await h.load(PROGRAM, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=DATA, wrap_top=0),
                 pinctrl=isa.pinctrl(sideset_base=CLK, set_count=2, set_base=DATA, out_count=1, out_base=DATA, in_base=DATA))
    await h.start()                                         # the lane drives nothing until the first byte comes
    await h.record()
    for _, instruction, answer in said:
        await push(h, b"".join(instruction))
        answer = b"".join(answer)
        assert await pop(h, len(answer)) == answer, "what the host got is not what the device sent"
    while await h.read_reg(isa.REG_FLEVEL) & 15:
        pass
    await h.stop_recording(30 * 8 * CLKDIV)                 # the last frame, and some idle bits
    assert device.heard == sent and not list(device.answers)
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    dut._log.info(f"{len(said)} messages, {len(sent)} bytes sent, {len(answers)} answered")

    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "avr_pdi", "wires": {"reset": CLK, "data": DATA}, "options": {}, "clock_hz": CLK_HZ}) + "\n")
    lines = []                                              # one for each number, with 2 hex digits for each byte
    for text, (_, *operands), answer in said:
        lines.append(f"opcode\tInsn: {text}")
        lines += [f"data-prog\tData: 0x{number[::-1].hex()}" for number in operands]
        lines += [f"data-dev\tData: 0x{number[::-1].hex()}" for number in answer]
    (OUT / "expected.txt").write_text("".join(f"{line}\n" for line in lines))
