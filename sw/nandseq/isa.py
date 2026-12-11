# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P ISA v0, spike subset: encoder and a small two-pass assembler.

Encoding (16 bits): [15:13] opcode, [12:8] delay, [7:0] operands.
    JMP  000 ddddd ccc aaaaa     OUT  011 ddddd sss nnnnn
    PULL 100 ddddd 1fb 00000     SET  111 ddddd sss vvvvv

Syntax, one instruction per line, ';' starts a comment, 'name:' is a label:
    jmp [cond,] label        cond: !x  x--  !y  y--  x!=y  pin  !osre
    out dest, n              dest: pins x y null; n = 1..16
    pull [ifempty] [block|noblock]
    set dest, value          dest: pins x y; value = 0..31
  Any instruction may end with [delay], delay = 0..31.
"""
import re

OP_JMP, OP_OUT, OP_PULL, OP_SET = 0b000, 0b011, 0b100, 0b111
JMP_COND = {"": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!osre": 7}
OUT_DEST = {"pins": 0, "x": 1, "y": 2, "null": 3}
SET_DEST = {"pins": 0, "x": 1, "y": 2}
WINDOW = 32


def _word(op, delay, operands):
    if not 0 <= delay <= 31:
        raise ValueError(f"delay {delay} is outside 0..31")
    return (op << 13) | (delay << 8) | (operands & 0xFF)


def jmp(addr, cond="", delay=0):
    if not 0 <= addr < WINDOW:
        raise ValueError(f"jump target {addr} is outside the 32-word window")
    return _word(OP_JMP, delay, (JMP_COND[cond] << 5) | addr)


def out(dest, n, delay=0):
    if not 1 <= n <= 16:
        raise ValueError(f"OUT bit count {n} is outside 1..16")
    return _word(OP_OUT, delay, (OUT_DEST[dest] << 5) | (n & 0x1F))   # 16 encodes as 0


def pull(block=True, ifempty=False, delay=0):
    return _word(OP_PULL, delay, 0x80 | (int(ifempty) << 6) | (int(block) << 5))


def set_(dest, value, delay=0):
    if not 0 <= value <= 31:
        raise ValueError(f"SET value {value} is outside 0..31")
    return _word(OP_SET, delay, (SET_DEST[dest] << 5) | value)


_LINE = re.compile(r"^(?:(?P<label>[A-Za-z_]\w*):)?\s*(?P<body>[^\[]*?)\s*(?:\[(?P<delay>\d+)\])?\s*$")


def assemble(source):
    """Two passes: collect labels, then encode. Returns a list of 16-bit words."""
    lines = []
    for lineno, raw in enumerate(source.splitlines(), 1):
        text = raw.split(";", 1)[0].strip()
        if not text:
            continue
        m = _LINE.match(text)
        if not m:
            raise SyntaxError(f"line {lineno}: cannot parse {raw!r}")
        lines.append((lineno, m.group("label"), m.group("body").strip(), int(m.group("delay") or 0)))
    labels, addr = {}, 0
    for lineno, label, body, _ in lines:
        if label:
            if label in labels:
                raise SyntaxError(f"line {lineno}: label {label!r} defined twice")
            labels[label] = addr
        if body:
            addr += 1
    if addr > WINDOW:
        raise ValueError(f"program has {addr} instructions; the window holds {WINDOW}")
    words = []
    for lineno, _, body, delay in lines:
        if not body:
            continue
        mnemonic, _, rest = body.partition(" ")
        args = [a.strip().lower() for a in rest.split(",")] if rest.strip() else []
        try:
            if mnemonic == "jmp":
                cond, target = (args[0], args[1]) if len(args) == 2 else ("", args[0])
                words.append(jmp(labels[target] if target in labels else int(target, 0), cond, delay))
            elif mnemonic == "out":
                words.append(out(args[0], int(args[1], 0), delay))
            elif mnemonic == "pull":
                flags = rest.lower().split()
                words.append(pull(block="noblock" not in flags, ifempty="ifempty" in flags, delay=delay))
            elif mnemonic == "set":
                words.append(set_(args[0], int(args[1], 0), delay))
            else:
                raise SyntaxError(f"unknown mnemonic {mnemonic!r}")
        except (KeyError, IndexError, ValueError, SyntaxError) as e:
            raise SyntaxError(f"line {lineno}: {body!r}: {e}") from None
    return words


UART_TX = """
; UART TX, 8N1, LSB first. One bit lasts 8 lane ticks, so the bit period is
; 8 * clkdiv clock cycles (clkdiv 65 at 60 MHz gives 115385 baud, +0.16 %).
; Needs SET and OUT pin base = the TX pin, SET and OUT pin count = 1.
        set pins, 1           ; line idles high
start:  pull block            ; wait for the next byte
        set x, 7              ; eight data bits
        set pins, 0 [7]       ; start bit: 8 ticks
bit:    out pins, 1 [6]       ; one data bit: 7 ticks here ...
        jmp x--, bit          ; ... and 1 tick here
        set pins, 1 [7]       ; stop bit: 8 ticks (the loop back adds 3 more)
        jmp start
"""
