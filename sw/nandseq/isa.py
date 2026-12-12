# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P ISA v1: field encodings, register layout, and a disassembler.

The instruction set is the RP2040 PIO instruction set plus three RP2350 additions (docs/isa.md).
Everything that knows a bit position imports it from here.
"""

# ---------------------------------------------------------------- opcodes
OP_JMP, OP_WAIT, OP_IN, OP_OUT, OP_PUSHPULL, OP_MOV, OP_IRQ, OP_SET = range(8)

JMP_CONDS = ["", "!x", "x--", "!y", "y--", "x!=y", "pin", "!osre"]
WAIT_SRCS = ["gpio", "pin", "irq", "jmppin"]
IN_SRCS = ["pins", "x", "y", "null", None, "status", "isr", "osr"]     # 100 reserved; pioasm encodes `in status` as 101
OUT_DSTS = ["pins", "x", "y", "null", "pindirs", "pc", "isr", "exec"]
MOV_DSTS = ["pins", "x", "y", "pindirs", "exec", "pc", "isr", "osr"]
MOV_OPS = ["", "!", "::", None]                                          # 11 reserved
MOV_SRCS = ["pins", "x", "y", "null", None, "status", "isr", "osr"]     # 100 reserved
SET_DSTS = ["pins", "x", "y", None, "pindirs", None, None, None]        # 011, 101-111 reserved
IRQ_MODES = ["", "prev", "rel", "next"]

# ------------------------------------------------------------- registers
REG_CTRL, REG_CLKDIV, REG_EXECCTRL, REG_SHIFTCTRL, REG_PINCTRL = 0, 1, 2, 3, 4
REG_IRQ, REG_IRQ_FORCE, REG_FSTAT, REG_FDEBUG, REG_ID = 5, 6, 7, 8, 9
REG_X, REG_Y, REG_ISR, REG_OSR, REG_SHIFTCNT = 10, 11, 12, 13, 14
NUM_REGS = 15

CTRL_EN, CTRL_RESTART, CTRL_CLKDIV_RESTART = 1 << 0, 1 << 1, 1 << 2

RESET_CLKDIV = 0x00010000
RESET_EXECCTRL = 0x0001F000
RESET_SHIFTCTRL = 0x000C0000
RESET_PINCTRL = 0x14000000
ID_VALUE = 0x4E530100            # "NS", ISA 1.0

# Writable bits of each configuration register (the rest read 0)
MASK_CLKDIV = 0xFFFF0000
MASK_EXECCTRL = 0x7F01FFFF       # SIDE_EN, SIDE_PINDIR, JMP_PIN, WRAP_TOP, WRAP_BOTTOM, STATUS_SEL, STATUS_N
MASK_SHIFTCTRL = 0x3FFF001F      # thresholds, shift dirs, autopull, autopush, IN_COUNT
MASK_PINCTRL = 0xFFFFFFFF

FDEBUG_TXSTALL, FDEBUG_TXOVER, FDEBUG_RXUNDER = 1 << 0, 1 << 1, 1 << 2
FDEBUG_RXSTALL, FDEBUG_ILLEGAL, FDEBUG_FORCE_ERR = 1 << 3, 1 << 4, 1 << 5

FIFO_DEPTH = 4
IMEM_WORDS = 32
PINS_MASK = 0x7FFF               # pin levels 0-14 exist
DIRS_MASK = 0x00FF               # pin directions 0-7 exist


def field(value, msb, lsb):
    return (value >> lsb) & ((1 << (msb - lsb + 1)) - 1)


def execctrl(side_en=0, side_pindir=0, jmp_pin=0, wrap_top=31, wrap_bottom=0, status_sel=0, status_n=0):
    return ((side_en << 30) | (side_pindir << 29) | ((jmp_pin & 31) << 24) | ((wrap_top & 31) << 12)
            | ((wrap_bottom & 31) << 7) | ((status_sel & 3) << 5) | (status_n & 31))


def shiftctrl(pull_thresh=0, push_thresh=0, out_shiftdir=1, in_shiftdir=1, autopull=0, autopush=0,
              in_count=0):
    return (((pull_thresh & 31) << 25) | ((push_thresh & 31) << 20) | (out_shiftdir << 19)
            | (in_shiftdir << 18) | (autopull << 17) | (autopush << 16) | (in_count & 31))


def pinctrl(sideset_count=0, set_count=5, out_count=0, in_base=0, sideset_base=0, set_base=0, out_base=0):
    return (((sideset_count & 7) << 29) | ((set_count & 7) << 26) | ((out_count & 63) << 20)
            | ((in_base & 31) << 15) | ((sideset_base & 31) << 10) | ((set_base & 31) << 5)
            | (out_base & 31))


def clkdiv(integer):
    return (integer & 0xFFFF) << 16


# --------------------------------------------------------- disassembler
def split_delay_sideset(word, sideset_count=0, side_en=False):
    """Return (sideset_value or None, delay) for an instruction under a side-set setting."""
    dss = (word >> 8) & 31
    count = min(sideset_count, 5)
    delay = dss & ((1 << (5 - count)) - 1)
    if count == 0:
        return None, delay
    ss = dss >> (5 - count)
    if side_en:
        if not (ss >> (count - 1)) & 1:
            return None, delay
        return ss & ((1 << (count - 1)) - 1), delay
    return ss, delay


def disasm(word, sideset_count=0, side_en=False):
    """Text for one instruction, in pioasm syntax ('.word 0x....' for reserved encodings)."""
    op, a, b = word >> 13, (word >> 5) & 7, word & 31
    body = None
    if op == OP_JMP:
        cond = JMP_CONDS[a]
        body = f"jmp {cond + ', ' if cond else ''}{b}"
    elif op == OP_WAIT:
        pol, src = (word >> 7) & 1, (word >> 5) & 3
        if src == 2:
            mode, idx = IRQ_MODES[(b >> 3) & 3], b & 7
            pre = (mode + " ") if mode in ("prev", "next") else ""
            body = f"wait {pol} irq {pre}{idx}{' rel' if mode == 'rel' else ''}"
        elif src == 3:
            body = f"wait {pol} jmppin + {b}" if b < 4 else None
        else:
            body = f"wait {pol} {WAIT_SRCS[src]} {b}"
    elif op == OP_IN:
        src = IN_SRCS[a]
        body = f"in {src}, {b or 32}" if src else None
    elif op == OP_OUT:
        body = f"out {OUT_DSTS[a]}, {b or 32}"
    elif op == OP_PUSHPULL:
        if b == 0:
            pull, flag, blk = (word >> 7) & 1, (word >> 6) & 1, (word >> 5) & 1
            name = "pull" if pull else "push"
            cond = (" ifempty" if pull else " iffull") if flag else ""
            body = f"{name}{cond} {'block' if blk else 'noblock'}"
    elif op == OP_MOV:
        dst, mop, src = MOV_DSTS[a], MOV_OPS[(word >> 3) & 3], MOV_SRCS[word & 7]
        if mop is not None and src is not None:
            body = "nop" if word & 0xFF == 0x42 else f"mov {dst}, {mop}{src}"
    elif op == OP_IRQ:
        if not (word >> 7) & 1:
            clr, wait = (word >> 6) & 1, (word >> 5) & 1
            mode, idx = IRQ_MODES[(b >> 3) & 3], b & 7
            verb = "clear" if clr else ("wait" if wait else "set")
            pre = (mode + " ") if mode in ("prev", "next") else ""
            body = f"irq {pre}{verb} {idx}{' rel' if mode == 'rel' else ''}"
    elif op == OP_SET:
        dst = SET_DSTS[a]
        body = f"set {dst}, {b}" if dst else None
    if body is None:
        return f".word {word:#06x}"
    ss, delay = split_delay_sideset(word, sideset_count, side_en)
    if ss is not None:
        body += f" side {ss}"
    if delay:
        body += f" [{delay}]"
    return body
