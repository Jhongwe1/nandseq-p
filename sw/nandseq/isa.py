# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P ISA v1.2: field encodings, register layout, and a disassembler.

The instruction set is the RP2040 PIO instruction set plus three RP2350 additions and NANDseq-P's
storage extensions (docs/isa.md section 9). Everything that knows a bit position imports it from here.
"""

# ---------------------------------------------------------------- opcodes
OP_JMP, OP_WAIT, OP_IN, OP_OUT, OP_PUSHPULL, OP_MOV, OP_IRQ, OP_SET = range(8)

JMP_CONDS = ["", "!x", "x--", "!y", "y--", "x!=y", "pin", "!osre"]
WAIT_SRCS = ["gpio", "pin", "irq", "jmppin"]
IN_SRCS = ["pins", "x", "y", "null", "ts", "status", "isr", "osr"]    # 100 is TS (9.1); pioasm encodes `in status` as 101
OUT_DSTS = ["pins", "x", "y", "null", "pindirs", "pc", "isr", "exec"]
MOV_DSTS = ["pins", "x", "y", "pindirs", "exec", "pc", "isr", "osr"]
MOV_OPS = ["", "!", "::", None]                                          # 11 reserved
MOV_SRCS = ["pins", "x", "y", "null", "ts", "status", "isr", "osr"]    # 100 is TS (9.1)
SET_DSTS = ["pins", "x", "y", None, "pindirs", None, None, None]        # 011, 101-111 reserved
IRQ_MODES = ["", "prev", "rel", "next"]

# ------------------------------------------------------------- registers
# Register indexes are RP2040 PIO register offsets divided by 4 (RP2040 datasheet 3.7), so a value
# the Pico SDK computes for a PIO register is written here unchanged, at PIO's own index.
LANES = 4                        # state machines ("lanes") in v1.2, and the most the register map has room for;
                                 # a v2 chip may have fewer: see lane_count (v2, 14.2)
REG_CTRL, REG_FSTAT, REG_FDEBUG, REG_FLEVEL = 0, 1, 2, 3
REG_TXF0 = 4                     # TXF0..TXF3: a write pushes into that lane's TX FIFO
REG_RXF0 = 8                     # RXF0..RXF3: the head of that lane's RX FIFO (the SPI port pops it)
REG_IRQ, REG_IRQ_FORCE, REG_INPUT_SYNC_BYPASS = 12, 13, 14
REG_DBG_PADOUT, REG_DBG_PADOE, REG_DBG_CFGINFO = 15, 16, 17
REG_INSTR_MEM0 = 18              # INSTR_MEM0..31: write-only instruction memory
REG_SM0 = 50                     # SM0_CLKDIV; each lane has 6 registers
SM_STRIDE = 6
SM_CLKDIV, SM_EXECCTRL, SM_SHIFTCTRL, SM_ADDR, SM_INSTR, SM_PINCTRL = range(6)
# NANDseq-P registers, outside PIO's map
REG_ID = 0x80
REG_NSDEBUG = 0x81               # sticky, write 1 to clear: ILLEGAL[3:0], FORCE_ERR[11:8]
REG_PAD_OEINV = 0x82             # bit i inverts the output enable of uio[i] (like RP2040's GPIO OEOVER)
REG_TS = 0x83                    # read only: clock edges since reset (9.1)
REG_NSCTRL = 0x84                # 3:0 WAIT_TIMEOUT, one bit per lane (9.2)
REG_TRIG_CTRL = 0x85             # 0 ARM, 6:4 FLAG, 10:8 PIN, 11 INVERT; 18:16 STATE read only (9.3)
REG_TRIG_DELAY = 0x86            # 23:0, clock cycles
REG_TRIG_WIDTH = 0x87            # 23:0, clock cycles; 0 holds the pulse
REG_MATCH_CTRL = 0x88            # 0 EN, 3:1 FLAG, 8:4 STROBE, 9 FALL, 14:10 QUAL, 15 QUAL_LEVEL,
                                 # 23:16 PATTERN, 31:24 MASK (9.4)
REG_CRC_CTRL = 0x89              # 0 EN, 2:1 LANE, 3 OUT (9.5)
REG_CRC = 0x8A                   # the CRC-32C of the bytes since the last write; a write sets it
REG_LANE_DBG0 = 0x90             # per lane, 8 apart: X, Y, ISR, OSR, SHIFTCNT, STATE, DIV
LANE_DBG_STRIDE = 8
# The data plane (v2, 14); a chip without BUF has none of these
REG_DP_INFO = 0xB0               # read only: 15:0 the words BUF has, 0 = no BUF (14.1)
REG_SCRIPT_CTRL = 0xB1           # write: 9:0 ADDR, 16 GO, 17 STOP; read: 9:0 PC, 16 RUN
REG_SCRIPT_RP = 0xB2             # 9:0, where the next STORE goes
REG_FEED_DATA, REG_FEED_AREA, REG_FEED_CTRL = 0xB3, 0xB4, 0xB5          # the seed; PTR and COUNT; start
REG_DRAIN_DATA, REG_DRAIN_AREA, REG_DRAIN_CTRL = 0xB6, 0xB7, 0xB8
REG_SNIFF_CTRL, REG_SNIFF_POLY, REG_SNIFF_DATA = 0xB9, 0xBA, 0xBB
REG_CHECK_COUNT = 0xBC           # read: 15:0 bits that read 1 for a 0, 31:16 bits that read 0 for a 1; a write clears
REG_CHECK_FIRST = 0xBD           # 7:0 DQ lines ever wrong; the first wrong byte: 9:8 in its word, 31:16 COUNT then
REG_TRACE = 0xBE                 # the signature of the output pins; a write starts it again
REG_DP_STATUS = 0xBF             # 0 SCRIPT, 1 FEED, 2 DRAIN at work, 3 CHECK has seen an error; write 1 to clear:
                                 # 8 TIMEOUT, 9 BAD, 10 LOST
SCRIPT_GO, SCRIPT_STOP, SCRIPT_RUN = 1 << 16, 1 << 17, 1 << 16
DP_SCRIPT, DP_FEED, DP_DRAIN, DP_ERRORS = 1 << 0, 1 << 1, 1 << 2, 1 << 3
DP_TIMEOUT, DP_BAD, DP_LOST = 1 << 8, 1 << 9, 1 << 10
DBG_X, DBG_Y, DBG_ISR, DBG_OSR, DBG_SHIFTCNT, DBG_STATE, DBG_DIV = range(7)


def reg_txf(lane):
    return REG_TXF0 + lane


def reg_rxf(lane):
    return REG_RXF0 + lane


def reg_sm(lane, r):
    return REG_SM0 + SM_STRIDE * lane + r


def reg_lane_dbg(lane, r):
    return REG_LANE_DBG0 + LANE_DBG_STRIDE * lane + r


def ctrl(enable=0, restart=0, clkdiv_restart=0):
    """CTRL value from lane masks (bit k = lane k), PIO layout."""
    return (enable & 15) | ((restart & 15) << 4) | ((clkdiv_restart & 15) << 8)


RESET_CLKDIV = 0x00010000
RESET_EXECCTRL = 0x0001F000
RESET_SHIFTCTRL = 0x000C0000
RESET_PINCTRL = 0x14000000
ID_VALUE = 0x4E530200            # "NS", ISA 2.0; v1.2 reads 0x4E530102


def cfginfo(lanes=LANES):
    """What DBG_CFGINFO reads on a chip with that many lanes: IMEM_SIZE, SM_COUNT, FIFO_DEPTH; VERSION 0."""
    return (32 << 16) | (lanes << 8) | 4


def lane_count(cfginfo_value):
    """How many lanes a chip has, from its DBG_CFGINFO."""
    return (cfginfo_value >> 8) & 15


CFGINFO_VALUE = cfginfo()        # v1.2

# Writable bits of each configuration register (the rest read 0)
MASK_CLKDIV = 0xFFFF0000
MASK_EXECCTRL = 0x7F01FFFF       # SIDE_EN, SIDE_PINDIR, JMP_PIN, WRAP_TOP, WRAP_BOTTOM, STATUS_SEL, STATUS_N
MASK_SHIFTCTRL = 0x3FFF001F      # thresholds, shift dirs, autopull, autopush, IN_COUNT
MASK_PINCTRL = 0xFFFFFFFF
MASK_NSCTRL = 0xF
MASK_TRIG_CTRL = 0x00000F71      # ARM, FLAG, PIN, INVERT
MASK_COUNT24 = 0x00FFFFFF        # TRIG_DELAY, TRIG_WIDTH and the trigger's counter
MASK_CRC_CTRL = 0xF
RESET_TRIG_CTRL = 0x00000700     # off, PIN = 7: drives no pin
# Trigger states, as TRIG_CTRL bits 18:16 read them (9.3)
TRIG_OFF, TRIG_ARMED, TRIG_DELAY, TRIG_PULSE, TRIG_DONE = range(5)
CRC32C_POLY_REFLECTED = 0x82F63B78

# Sticky per-lane flags, as the model keeps them (bit positions in a lane's 6-bit fdebug)
FDEBUG_TXSTALL, FDEBUG_TXOVER, FDEBUG_RXUNDER = 1 << 0, 1 << 1, 1 << 2
FDEBUG_RXSTALL, FDEBUG_ILLEGAL, FDEBUG_FORCE_ERR = 1 << 3, 1 << 4, 1 << 5
# ...and where they appear in the FDEBUG (PIO layout) and NSDEBUG registers, for lane k: bit + k
FDEBUG_REG_BIT = {FDEBUG_RXSTALL: 0, FDEBUG_RXUNDER: 8, FDEBUG_TXOVER: 16, FDEBUG_TXSTALL: 24}
NSDEBUG_REG_BIT = {FDEBUG_ILLEGAL: 0, FDEBUG_FORCE_ERR: 8}

FIFO_DEPTH = 4
IMEM_WORDS = 32
PINS_MASK = 0x7FFF               # pin levels 0-14 exist
DIRS_MASK = 0x00FF               # pin directions 0-7 exist
PADOE_FIXED = 0x7F00             # pins 8-14 are always outputs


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


def trig_ctrl(arm=1, flag=0, pin=7, invert=0):
    """TRIG_CTRL value (9.3). pin 0-6 drives pin 8 + pin (uo_out[pin]); 7 drives no pin."""
    return (arm & 1) | ((flag & 7) << 4) | ((pin & 7) << 8) | ((invert & 1) << 11)


def match_ctrl(en=1, flag=0, strobe=0, fall=0, qual=31, qual_level=0, pattern=0, mask=0xFF):
    """MATCH_CTRL value (9.4). The defaults compare all 8 bits and need no qualifier (pin 31 reads 0)."""
    return ((en & 1) | ((flag & 7) << 1) | ((strobe & 31) << 4) | ((fall & 1) << 9) | ((qual & 31) << 10)
            | ((qual_level & 1) << 15) | ((pattern & 0xFF) << 16) | ((mask & 0xFF) << 24))


def crc_ctrl(en=1, lane=0, out=0):
    """CRC_CTRL value (9.5): out=0 takes the bytes the lane reads with IN PINS, out=1 those it writes."""
    return (en & 1) | ((lane & 3) << 1) | ((out & 1) << 3)


def area(ptr, count):
    """FEED_AREA and DRAIN_AREA value (v2, 14)."""
    return (ptr & 0x3FF) | ((count & 0xFFFF) << 16)


def _flag(flag):
    return 0 if flag is None else ((flag & 7) << 8) | (1 << 11)


def feed_ctrl(lane=0, gen=0, sniff=0, flag=None):
    """FEED_CTRL value: words for `lane` from BUF, or from the generator; then IRQ flag `flag`, if any."""
    return (lane & 3) | ((gen & 1) << 4) | ((sniff & 1) << 5) | _flag(flag)


def drain_ctrl(lane=0, store=0, check=0, gen=0, inv=0, clear=0, sniff=0, flag=None):
    """DRAIN_CTRL value: words from `lane` into BUF (store), compared with BUF or the generator (check)."""
    return ((lane & 3) | ((gen & 1) << 4) | ((sniff & 1) << 5) | ((store & 1) << 6) | ((check & 1) << 7)
            | _flag(flag) | ((inv & 1) << 12) | ((clear & 1) << 13))


def sniff_ctrl(lsb_first=0, high_first=0):
    return (lsb_first & 1) | ((high_first & 1) << 1)


def xorshift32(x):
    """One step of the data plane's generator, and of TRACE."""
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    return x ^ ((x << 5) & 0xFFFFFFFF)


def crc32c_byte(state, byte):
    """One byte into the CRC-32C register (reflected, least significant bit first)."""
    state ^= byte & 0xFF
    for _ in range(8):
        state = (state >> 1) ^ (CRC32C_POLY_REFLECTED if state & 1 else 0)
    return state


def crc32c(data, crc=0):
    """CRC-32C of `data`, continuing from a previous CRC value (0 starts a new one)."""
    state = ~crc & 0xFFFFFFFF
    for b in data:
        state = crc32c_byte(state, b)
    return ~state & 0xFFFFFFFF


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
