# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Host side of the SPI port (docs/info.md): frame builders and reply parsers.

The demo board's microcontroller, the cocotb tests and any other host build the same byte frames from
these functions. Each function returns the bytes of one frame (CS_N low for the whole frame).
"""
from . import isa

CMD_WRITE_IMEM, CMD_TXF_PUSH8, CMD_WRITE_REG, CMD_READ_STATUS = 0x01, 0x02, 0x03, 0x04
CMD_TXF_PUSH32, CMD_RXF_POP32, CMD_READ_REG, CMD_FORCE = 0x05, 0x06, 0x07, 0x08
CMD_BUF_WRITE, CMD_BUF_READ = 0x09, 0x0A         # v2 draft, docs/isa.md 14.1


def write_imem(words, addr=0):
    out = bytearray([CMD_WRITE_IMEM, addr & 31])
    for w in words:
        out += bytes([(w >> 8) & 0xFF, w & 0xFF])
    return bytes(out)


def push8(data, lane=0):
    """Each byte becomes one TX entry of `lane`, copied to all four byte lanes."""
    return bytes([CMD_TXF_PUSH8, lane, *data])


def push32(words, lane=0):
    out = bytearray([CMD_TXF_PUSH32, lane])
    for w in words:
        out += (w & 0xFFFFFFFF).to_bytes(4, "big")
    return bytes(out)


def write_regs(index, *values):
    out = bytearray([CMD_WRITE_REG, index])
    for v in values:
        out += (v & 0xFFFFFFFF).to_bytes(4, "big")
    return bytes(out)


def read_regs(index, count=1):
    return bytes([CMD_READ_REG, index]) + bytes(4 * count)


def pop32(count=1, lane=0):
    return bytes([CMD_RXF_POP32, lane]) + bytes(4 * count)


def force(instr, lane=0):
    return bytes([CMD_FORCE, lane, (instr >> 8) & 0xFF, instr & 0xFF])


def status():
    return bytes([CMD_READ_STATUS, 0x00])


def buf_write(addr, words):
    """Write `words` to BUF from word address `addr` on (docs/isa.md 14.1)."""
    out = bytearray([CMD_BUF_WRITE, (addr >> 8) & 0xFF, addr & 0xFF])
    for w in words:
        out += (w & 0xFFFFFFFF).to_bytes(4, "big")
    return bytes(out)


def buf_read(addr, count=1):
    """Read `count` words of BUF; the reply is words_from_reply(reply, 4)."""
    return bytes([CMD_BUF_READ, (addr >> 8) & 0xFF, addr & 0xFF, 0]) + bytes(4 * count)


def words_from_reply(reply, skip):
    """32-bit words from MISO bytes, after `skip` header bytes."""
    body = reply[skip:]
    return [int.from_bytes(body[i:i + 4], "big") for i in range(0, len(body) - 3, 4)]


def load_frames(program, lane=0, clkdiv=1, execctrl=0, shiftctrl=None, pinctrl=0, offset=0, entry=None):
    """Frames that load an assembled program into a stopped lane and configure it, PIO style: the
    program's default registers (wrap, side-set) merged with the caller's pin and shift settings, then
    a forced JMP to the entry point (the program's start, or the label `entry`). Does not start it."""
    from .asm import relocate
    regs = program.default_registers(offset)
    exe = regs["execctrl"] | execctrl
    pin = (regs["pinctrl"] & (7 << 29)) | (pinctrl & ~(7 << 29)) if pinctrl else regs["pinctrl"]
    sh = regs["shiftctrl"] if shiftctrl is None else shiftctrl
    start = offset + (program.symbol(entry) if entry is not None else 0)
    return [
        write_imem(relocate(program.words, offset), offset),
        # CLKDIV, EXECCTRL, SHIFTCTRL in one burst; PINCTRL alone (the burst must not reach SMn_INSTR)
        write_regs(isa.reg_sm(lane, isa.SM_CLKDIV), isa.clkdiv(clkdiv), exe, sh),
        write_regs(isa.reg_sm(lane, isa.SM_PINCTRL), pin),
        force(start & 31, lane),                         # JMP start: encoding 000 00000 000 aaaaa
    ]


def status_bits(byte):
    """MISO status byte: RX not empty and TX full, one bit per lane."""
    return {"rx_not_empty": (byte >> 4) & 15, "tx_full": byte & 15}
