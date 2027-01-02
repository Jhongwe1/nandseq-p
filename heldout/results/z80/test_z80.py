# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip is a Z80 CPU on its bus. This file is the host that tells it what to do, and the memory and the
I/O ports that answer it.

A message is one instruction: the opcode fetch and the other machine cycles that the CPU makes for it, as
Zilog's manual UM0080 gives them. All that the manual leaves open comes from the payload, in the order of the
bus: which instruction, its operands, what memory and ports answer, what the registers hold once they
show on the bus, and whether a condition is met. Each instruction is right by itself; the registers are not
followed from one to the next, except PC.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, isa

PROGRAM = asm.assemble_file(Path(__file__).with_name("z80.pio"))[0]
WIRES = {**{f"d{i}": i for i in range(8)}, "a0": 8, "a1": 9, "m1": 10, "mreq": 11, "iorq": 12, "rd": 13, "wr": 14}
WAIT = 19                       # ui_in[3]
CYCLE_NS = 25

# ------------------------------------------------------------------ the instruction set
R8 = ["B", "C", "D", "E", "H", "L", "(HL)", "A"]
CONDITION = ["NZ", "Z", "NC", "C", "PO", "PE", "P", "M"]
ALU = ["ADD A,", "ADC A,", "SUB ", "SBC A,", "AND ", "XOR ", "OR ", "CP "]
SHIFT = ["RLC", "RRC", "RL", "RR", "SLA", "SRA", None, "SRL"]
ED_SINGLE = {0x44: "NEG", 0x45: "RETN", 0x46: "IM 0", 0x47: "LD I,A", 0x4D: "RETI", 0x4F: "LD R,A", 0x56: "IM 1",
             0x57: "LD A,I", 0x5E: "IM 2", 0x5F: "LD A,R", 0x67: "RRD", 0x6F: "RLD"}
BLOCK = [["LDI", "CPI", "INI", "OUTI"], ["LDD", "CPD", "IND", "OUTD"],
         ["LDIR", "CPIR", "INIR", "OTIR"], ["LDDR", "CPDR", "INDR", "OTDR"]]

# The opcodes that the manual defines. Not HALT: after it the CPU waits for an interrupt, and no instruction follows.
PLAIN = set(range(256)) - {0x76}
CB = set(range(256)) - set(range(0x30, 0x38))
ED = ({0x40 | r << 3 | z for r in range(8) for z in range(4) if r != 6 or z > 1} | set(ED_SINGLE)
      | {0xA0 | y << 3 | z for y in range(4) for z in range(4)})
INDEX = ({0x09, 0x19, 0x29, 0x39, 0x21, 0x22, 0x23, 0x2A, 0x2B, 0x34, 0x35, 0x36, 0xCB, 0xE1, 0xE3, 0xE5, 0xE9, 0xF9}
         | {0x46 | r << 3 for r in range(8) if r != 6} | {0x70 | r for r in range(8) if r != 6}
         | {0x86 | y << 3 for y in range(8)})
INDEX_CB = {op for op in CB if op & 7 == 6}


def number(value, digits):
    """Zilog's way to write a hexadecimal number: it starts with a digit and ends with an h."""
    text = f"{value:0{digits}X}h"
    return text if text[0].isdigit() else "0" + text


def signed(byte):
    return byte - 256 if byte > 127 else byte


def shifted(y, v, carry):
    """What RLC, RRC, RL, RR, SLA, SRA and SRL (y) make of a byte."""
    return [v << 1 | v >> 7, v >> 1 | v << 7, v << 1 | carry, v >> 1 | carry << 7, v << 1, v >> 1 | v & 0x80, 0, v >> 1][y] & 0xFF


class Cpu:
    """Makes instructions out of the payload: the text of each, and its machine cycles (kind, address, byte)."""

    def __init__(self, data):
        self.data, self.cycles, self.random_bits = iter(data), [], 0
        self.pc = self.word()

    # from the payload
    def byte(self):
        return next(self.data)

    def word(self):
        return self.byte() << 8 | self.byte()

    def bit(self):
        return self.byte() & 1

    # machine cycles
    def cycle(self, kind, address, value):
        self.cycles.append((kind, address & 0xFFFF, value))
        return value

    def opcode(self, allowed, kind="fetch"):
        value = next(b for b in self.data if b in allowed)
        self.pc = self.pc + 1 & 0xFFFF
        return self.cycle(kind, self.pc - 1, value)

    def operand(self):
        self.pc = self.pc + 1 & 0xFFFF
        return self.cycle("memrd", self.pc - 1, self.byte())

    def operands(self):
        low = self.operand()
        return self.operand() << 8 | low

    def read(self, address, kind="memrd"):
        return self.cycle(kind, address, self.byte())

    def write(self, address, value=None, kind="memwr"):
        """Without a value: what a register holds, so it is open."""
        if value is None:
            value = self.byte()
            self.random_bits += 8
        return self.cycle(kind, address, value)

    def push(self, value=None):
        sp = self.word()
        self.write(sp - 1, None if value is None else value >> 8)
        self.write(sp - 2, None if value is None else value & 0xFF)

    def pop(self):
        sp = self.word()
        low = self.read(sp)
        return self.read(sp + 1) << 8 | low

    def place(self, hl):
        """The operand (HL), (IX+d) or (IY+d)."""
        return "(HL)" if hl == "HL" else f"({hl}{signed(self.operand()):+d})"

    # instructions
    def instruction(self):
        self.cycles = []
        op = self.opcode(PLAIN)
        if op == 0xCB:
            return self.shift_or_bit("HL")
        if op == 0xED:
            return self.extended()
        if op in (0xDD, 0xFD):
            hl = "IX" if op == 0xDD else "IY"
            op = self.opcode(INDEX)
            return self.shift_or_bit(hl) if op == 0xCB else self.plain(op, hl)
        return self.plain(op, "HL")

    def plain(self, op, hl):
        x, y, z, p, q = op >> 6, op >> 3 & 7, op & 7, op >> 4 & 3, op >> 3 & 1
        pair = ["BC", "DE", hl, "SP"][p]
        if x == 1:
            if z == 6:
                place = self.place(hl)
                self.read(self.word())
                return f"LD {R8[y]},{place}"
            if y == 6:
                place = self.place(hl)
                self.write(self.word())
                return f"LD {place},{R8[z]}"
            return f"LD {R8[y]},{R8[z]}"
        if x == 2 or (x, z) == (3, 6):
            if x == 3:
                return ALU[y] + number(self.operand(), 2)
            if z != 6:
                return ALU[y] + R8[z]
            place = self.place(hl)
            self.read(self.word())
            return ALU[y] + place
        return self.low(y, z, p, q, hl, pair) if x == 0 else self.high(y, z, p, q, hl)

    def low(self, y, z, p, q, hl, pair):
        """Opcodes 00h to 3Fh."""
        if z == 0 and y < 2:
            return ["NOP", "EX AF,AF'"][y]
        if z == 0:
            e = signed(self.operand())
            if y == 3 or self.bit():
                self.pc = self.pc + e & 0xFFFF
            return ["DJNZ ", "JR ", "JR NZ,", "JR Z,", "JR NC,", "JR C,"][y - 2] + f"${e + 2:+d}"
        if z == 1:
            return f"ADD {hl},{pair}" if q else f"LD {pair},{number(self.operands(), 4)}"
        if z == 2 and p < 2:
            (self.read if q else self.write)(self.word())
            return f"LD A,({pair})" if q else f"LD ({pair}),A"
        if z == 2:
            address, register = self.operands(), hl if p == 2 else "A"
            for k in range(2 if p == 2 else 1):
                (self.read if q else self.write)(address + k)
            return f"LD {register},({number(address, 4)})" if q else f"LD ({number(address, 4)}),{register}"
        if z == 3:
            return f"{'DEC' if q else 'INC'} {pair}"
        if z in (4, 5):
            name, change = ("INC", 1) if z == 4 else ("DEC", -1)
            if y != 6:
                return f"{name} {R8[y]}"
            place, address = self.place(hl), self.word()
            self.write(address, self.read(address) + change & 0xFF)
            return f"{name} {place}"
        if z == 6:
            place = self.place(hl) if y == 6 else R8[y]
            value = self.operand()
            if y == 6:
                self.write(self.word(), value)
            return f"LD {place},{number(value, 2)}"
        return ["RLCA", "RRCA", "RLA", "RRA", "DAA", "CPL", "SCF", "CCF"][y]

    def high(self, y, z, p, q, hl):
        """Opcodes C0h to FFh, without those that end with 6 or Eh."""
        stacked = ["BC", "DE", hl, "AF"][p]
        if z == 0:
            if self.bit():
                self.pc = self.pop()
            return f"RET {CONDITION[y]}"
        if z == 1 and not q:
            self.pop()
            return f"POP {stacked}"
        if z == 1:
            if p == 0:
                self.pc = self.pop()
            if p == 2:
                self.pc = self.word()
            return ["RET", "EXX", f"JP ({hl})", f"LD SP,{hl}"][p]
        if z == 2 or (y, z) == (0, 3):
            address = self.operands()
            if z == 3 or self.bit():
                self.pc = address
            return f"JP {CONDITION[y] + ',' if z == 2 else ''}{number(address, 4)}"
        if z == 4 or (y, z) == (1, 5):
            address = self.operands()
            if z == 5 or self.bit():
                self.push(self.pc)
                self.pc = address
            return f"CALL {CONDITION[y] + ',' if z == 4 else ''}{number(address, 4)}"
        if z == 5:
            self.push()
            return f"PUSH {stacked}"
        if z == 7:
            self.push(self.pc)
            self.pc = 8 * y
            return f"RST {number(8 * y, 2)}"
        if y == 2:
            port = self.operand()
            self.write(self.byte() << 8 | port, kind="iowr")
            return f"OUT ({number(port, 2)}),A"
        if y == 3:
            port = self.operand()
            self.read(self.byte() << 8 | port, kind="iord")
            return f"IN A,({number(port, 2)})"
        if y == 4:
            sp = self.word()
            self.read(sp)
            self.read(sp + 1)
            self.write(sp + 1)
            self.write(sp)
            return f"EX (SP),{hl}"
        return ["EX DE,HL", "DI", "EI"][y - 5]

    def shift_or_bit(self, hl):
        """After CB. With an index register the displacement comes first, and the CPU reads the opcode like an operand."""
        place = self.place(hl)
        op = self.opcode(CB) if hl == "HL" else self.opcode(INDEX_CB, kind="memrd")
        x, y, z = op >> 6, op >> 3 & 7, op & 7
        if z == 6:
            address = self.word()
            value = self.read(address)
            if x != 1:
                carry = self.bit() if x == 0 and y in (2, 3) else 0
                self.write(address, [shifted(y, value, carry), None, value & ~(1 << y), value | 1 << y][x])
        return (f"{SHIFT[y]} " if x == 0 else f"{['BIT', 'RES', 'SET'][x - 1]} {y},") + (place if z == 6 else R8[z])

    def extended(self):
        """After ED."""
        op = self.opcode(ED)
        y, z, pair = op >> 3 & 7, op & 7, ["BC", "DE", "HL", "SP"][op >> 4 & 3]
        if op >= 0xA0:                                          # the repeating ones end here: their counter reaches 0
            if z == 1:
                self.read(self.word())
            else:
                value = self.read(self.word(), kind="iord" if z == 2 else "memrd")
                self.write(self.word(), value, kind="iowr" if z == 3 else "memwr")
            return BLOCK[y - 4][z]
        if op in ED_SINGLE:
            if op in (0x45, 0x4D):
                self.pc = self.pop()
            if op in (0x67, 0x6F):
                address = self.word()
                value = self.read(address)
                a = self.byte() & 15
                self.write(address, a << 4 | value >> 4 if op == 0x67 else value << 4 & 0xF0 | a)
            return ED_SINGLE[op]
        if z == 0:
            self.read(self.word(), kind="iord")
            return f"IN {R8[y]},(C)"
        if z == 1:
            self.write(self.word(), kind="iowr")
            return f"OUT (C),{R8[y]}"
        if z == 2:
            return f"{'ADC' if y & 1 else 'SBC'} HL,{pair}"
        address = self.operands()
        for k in range(2):
            (self.read if y & 1 else self.write)(address + k)
        return f"LD {pair},({number(address, 4)})" if y & 1 else f"LD ({number(address, 4)}),{pair}"


# ------------------------------------------------------------------ the host
def words(cycles):
    """The FIFO words for these machine cycles, and how many cycles each word holds (see z80.pio)."""
    out, rest = [], PROGRAM.symbol("rest") << 3
    for kind, address, value in cycles:
        command = bytes([address & 3 | PROGRAM.symbol(kind) << 3] + [value] * (kind in ("memwr", "iowr")))
        if not out or len(out[-1][0]) + len(command) > 4:
            out.append([bytearray(), 0])
        out[-1][0].extend(command)
        out[-1][1] += 1
    return [(int.from_bytes(bytes(word).ljust(4, bytes([rest])), "little"), count) for word, count in out]


# ------------------------------------------------------------------ the memory and the ports
KINDS = {(0, 0, 1, 0, 1): "fetch", (1, 0, 1, 0, 1): "memrd", (1, 0, 1, 1, 0): "memwr",
         (1, 1, 0, 0, 1): "iord", (1, 1, 0, 1, 0): "iowr"}      # /M1 /MREQ /IORQ /RD /WR
# A.C. characteristics of the Z80A-CPU at 4 MHz (Zilog's product specification of March 1978, page 9), in ns:
# when the first signal goes to this level (None: changes), the second has not changed for so long
LIMITS = [("mreq", 0, "address", 60), ("iorq", 0, "address", 180), ("address", None, "rd", 75), ("address", None, "wr", 75),
          ("address", None, "mreq", 75), ("address", None, "iorq", 75), ("wr", 0, "data", 80), ("data", None, "wr", 55),
          ("mreq", 1, "mreq", 220), ("mreq", 0, "mreq", 105), ("wr", 1, "wr", 220)]
ACCESS = 10                     # clock cycles from /RD to the data: 250 ns, about what a Z80A allows in a fetch
SLOW = 50                       # the same for the slow device that every seventh cycle meets: it asks for wait states


class Devices:
    """Everything else on the bus. Gives each read the next byte of `answers`, and notes what the CPU does."""

    def __init__(self, dut, h, answers):
        self.dut, self.h, self.answers = dut, h, iter(answers)
        self.seen, self.refreshed = [], []

    async def run(self):
        last, changed, now, active, slow, answer, fetched = {}, {}, 0, 0, False, 0, False
        while True:
            await FallingEdge(self.dut.clk)
            now += CYCLE_NS
            uo, oe, wires = (int(s.value) for s in (self.dut.uo_out, self.dut.uio_oe, self.dut.uio))
            pins = {**{name: uo >> WIRES[name] - 8 & 1 for name in ("m1", "mreq", "iorq", "rd", "wr")},
                    "address": uo & 3, "data": wires if oe else None}
            for name, level, other, least in LIMITS:
                if last and pins[name] != last[name] and level in (None, pins[name]):
                    assert now - changed.get(other, -1000) >= least, f"{name} {now - changed[other]} ns after {other}, not {least}"
            changed.update({name: now for name in pins if last and pins[name] != last[name]})
            strobes = tuple(pins[name] for name in ("m1", "mreq", "iorq", "rd", "wr"))
            if strobes[3] and strobes[4]:                       # no transfer
                if active:
                    self.seen.append(transfer)
                    self.dut.dev_oe.value = 0
                    fetched = transfer[0] == "fetch"
                elif fetched and not pins["mreq"]:              # the first /MREQ after a fetch is the refresh
                    self.refreshed.append(pins["address"])
                    fetched = False
                active = 0
            else:
                active += 1
                transfer = (KINDS[strobes], pins["address"], wires)
                if active == 1:
                    slow = len(self.seen) % 7 == 6
                    answer = None if strobes[3] else next(self.answers)
                if answer is not None and active == (SLOW if slow else ACCESS):
                    self.dut.dev_out.value, self.dut.dev_oe.value = answer, 0xFF
            self.h.set_ui(WAIT - 16, not (slow and 0 < active < SLOW))
            last = pins


# ------------------------------------------------------------------ what the decoder should say
def said(text, cycles):
    """The lines for one instruction, in the order of the judge: its first byte, its text, its other bytes. The decoder
    calls a fetch a memory read, and gives no addresses, because it does not get all 16 address lines.

    Attempt 1 sent every instruction once. The decoder has other texts than the manual for three of them: none for
    CALL PO,nn, and PUSH HL for PUSH IX and for PUSH IY. Here stands what was sent, so a draw with one of them fails."""
    lines = [("memrd" if kind == "fetch" else kind, f"{value:02X}") for kind, _, value in cycles]
    return [lines[0], ("instr", text), *lines[1:]]


@cocotb.test()
async def z80(dut):
    cpu, messages = Cpu(payload(RANDOMNESS, "z80", 1 << 16)), []
    while (len(messages) < 64 or cpu.random_bits < 64
           or {kind for _, cycles in messages for kind, _, _ in cycles} != set(KINDS.values())):
        messages.append((cpu.instruction(), cpu.cycles))
    cycles = [c for _, cs in messages for c in cs]
    dut._log.info(f"{len(messages)} instructions, {len(cycles)} machine cycles, {cpu.random_bits} random bits in what the chip writes")
    # The CPU goes on: one more fetch. The decoder gives a byte only when the next one ends, so it gives all but this.
    cpu.instruction()
    cycles.append(cpu.cycles[0])

    h = await start(dut)
    h.set_ui(WAIT - 16, 1)
    await h.load(PROGRAM, pinctrl=isa.pinctrl(out_base=27, out_count=15, set_base=10, set_count=5, in_base=0))
    await h.force(asm.assemble_one(".program r\nmov y, ~null").words[0])
    await h.start()
    await ClockCycles(dut.clk, 100)
    devices = Devices(dut, h, [v for kind, _, v in cycles if kind in ("fetch", "memrd", "iord")])
    running = cocotb.start_soon(devices.run())
    await h.record()
    heard = []
    for word, count in words(cycles):
        await h.push32([word])
        heard += [w & 0xFF for w in await h.pop(count)]
    await h.stop_recording()

    assert not running.done() or running.result()
    assert devices.seen == [(kind, address & 3, value) for kind, address, value in cycles], "the cycles on the bus"
    assert heard == [value for _, _, value in cycles], "the chip's own view of the data bus"
    assert devices.refreshed == [i & 3 for i in range(sum(kind == "fetch" for kind, _, _ in cycles))], "the refresh addresses"
    assert await h.read_reg(isa.REG_FDEBUG) & 0x000F0F0F == 0 and await h.read_reg(isa.REG_NSDEBUG) == 0

    (OUT / "plan.json").write_text(json.dumps({"decoder": "z80", "wires": WIRES, "options": {}, "clock_hz": 40_000_000}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for text, cs in messages for c, t in said(text, cs)))
