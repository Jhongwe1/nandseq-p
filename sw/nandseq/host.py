# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Host side of the SPI port (docs/info.md): frame builders and reply parsers.

The demo board's microcontroller, the cocotb tests and any other host build the same byte frames from
these functions. Each function returns the bytes of one frame (CS_N low for the whole frame).
"""
from . import isa

CMD_WRITE_IMEM, CMD_TXF_PUSH8, CMD_WRITE_REG, CMD_READ_STATUS = 0x01, 0x02, 0x03, 0x04
CMD_TXF_PUSH32, CMD_RXF_POP32, CMD_READ_REG, CMD_FORCE = 0x05, 0x06, 0x07, 0x08


def write_imem(words, addr=0):
    out = bytearray([CMD_WRITE_IMEM, addr & 31])
    for w in words:
        out += bytes([(w >> 8) & 0xFF, w & 0xFF])
    return bytes(out)


def push8(data):
    """Each byte becomes one TX entry, copied to all four byte lanes."""
    return bytes([CMD_TXF_PUSH8, *data])


def push32(words):
    out = bytearray([CMD_TXF_PUSH32])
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


def pop32(count=1):
    return bytes([CMD_RXF_POP32]) + bytes(4 * count)


def force(instr):
    return bytes([CMD_FORCE, (instr >> 8) & 0xFF, instr & 0xFF])


def status():
    return bytes([CMD_READ_STATUS, 0x00])


def words_from_reply(reply, skip):
    """32-bit words from MISO bytes, after `skip` header bytes."""
    body = reply[skip:]
    return [int.from_bytes(body[i:i + 4], "big") for i in range(0, len(body) - 3, 4)]


def load_frames(program, clkdiv=1, execctrl=0, shiftctrl=None, pinctrl=0, offset=0):
    """Frames that load an assembled program and configure the lane, PIO style: the program's default
    registers (wrap, side-set) merged with the caller's pin and shift settings. Does not start the lane."""
    from .asm import relocate
    regs = program.default_registers(offset)
    exe = regs["execctrl"] | execctrl
    pin = (regs["pinctrl"] & (7 << 29)) | (pinctrl & ~(7 << 29)) if pinctrl else regs["pinctrl"]
    sh = regs["shiftctrl"] if shiftctrl is None else shiftctrl
    return [
        write_imem(relocate(program.words, offset), offset),
        write_regs(isa.REG_CLKDIV, isa.clkdiv(clkdiv), exe, sh, pin),
    ]


def status_bits(byte):
    return {"txover": byte >> 7 & 1, "stalled": byte >> 6 & 1, "en": byte >> 5 & 1, "illegal": byte >> 4 & 1,
            "rx_not_empty": byte >> 3 & 1, "tx_level": byte & 7}
