# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P assembler: pioasm-compatible.

It accepts the syntax of Raspberry Pi's pioasm (grammar in pico-sdk tools/pioasm/parser.yy), so PIO
programs written for RP2040 and RP2350 assemble unchanged, and produces the same instruction words.
Two passes: the first collects programs, symbols and instructions; the second resolves expressions
and encodes. Errors carry the file name and line number.

    python -m nandseq.asm prog.pio                     # disassembly listing
    python -m nandseq.asm prog.pio -f hex -o prog.hex  # $readmemh, one word per line
    python -m nandseq.asm prog.pio -f spi              # host SPI load frame (WRITE_IMEM), hex bytes
    python -m nandseq.asm prog.pio -f json             # words, wrap, side-set, default registers
"""
import argparse
import json
import re
import sys
from dataclasses import dataclass, field

from . import isa


class AsmError(Exception):
    pass


# ----------------------------------------------------------- tokenizer
_TOKEN = re.compile(r"""
    (?P<ws>[ \t\r]+)
  | (?P<float>\d*\.\d+)
  | (?P<num>0[xX][0-9a-fA-F]+|0[bB][01]+|\d+)
  | (?P<dir>\.[A-Za-z_][A-Za-z0-9_]*)
  | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>::|--|!=|<<|>>|[,:\[\]()+\-*/|&^!~<=])
""", re.VERBOSE)

def _is_ts(tok):
    """NANDseq-P's `ts` source (isa.md 9.1). Not a keyword, so programs may still use `ts` as a name:
    a source position takes only keywords, so the two cannot be confused."""
    return tok.kind == "id" and tok.text.lower() == "ts"


KEYWORDS = {
    "jmp", "wait", "in", "out", "push", "pull", "mov", "irq", "set", "nop", "public", "optional", "opt",
    "side", "sideset", "side_set", "pin", "gpio", "osre", "pins", "null", "pindirs", "x", "y", "pc",
    "exec", "isr", "osr", "status", "block", "noblock", "iffull", "ifempty", "rel", "clear", "nowait",
    "jmppin", "next", "prev", "txrx", "tx", "rx", "txput", "txget", "putget", "one", "zero", "rp2040",
    "rp2350", "rxfifo", "txfifo", "left", "right", "auto", "manual",
}


@dataclass
class Tok:
    kind: str           # num, float, dir, kw, id, op, eol
    text: str
    value: object = None


def _strip_comments(source):
    """Remove /* */ comments and %{ %} code blocks, keeping line breaks so line numbers stay right."""
    out, i, n = [], 0, len(source)
    while i < n:
        if source.startswith("/*", i):
            j = source.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * source.count("\n", i, j))
            i = j
        elif source[i] == "%" and (i == 0 or source[i - 1] == "\n" or source[:i].split("\n")[-1].strip() == ""):
            m = re.match(r"%[ \t]*[^%\n{]*\{", source[i:])
            if m:
                j = source.find("%}", i)
                j = n if j < 0 else j + 2
                out.append("\n" * source.count("\n", i, j))
                i = j
            else:
                out.append(source[i])
                i += 1
        else:
            out.append(source[i])
            i += 1
    return "".join(out)


def _tokenize(line, where):
    line = re.split(r";|//", line, maxsplit=1)[0]
    toks, pos = [], 0
    while pos < len(line):
        m = _TOKEN.match(line, pos)
        if not m:
            raise AsmError(f"{where}: invalid character {line[pos]!r}")
        pos = m.end()
        kind = m.lastgroup
        text = m.group()
        if kind == "ws":
            continue
        if kind == "num":
            t = text.lower()
            v = int(t, 16) if t.startswith("0x") else int(t, 2) if t.startswith("0b") else int(t)
            toks.append(Tok("num", text, v))
        elif kind == "float":
            toks.append(Tok("float", text, float(text)))
        elif kind == "id":
            low = text.lower()
            if low in ("one", "zero"):
                toks.append(Tok("num", text, 1 if low == "one" else 0))
            elif low in KEYWORDS:
                toks.append(Tok("kw", low))
            else:
                toks.append(Tok("id", text))
        elif kind == "dir":
            toks.append(Tok("dir", text.lower()))
        else:
            toks.append(Tok("op", text))
    toks.append(Tok("eol", ""))
    return toks


# ----------------------------------------------------------- expressions
class _Expr:
    """A parsed expression; resolved against a symbol table in pass 2."""

    def __init__(self, kind, *args, where=""):
        self.kind, self.args, self.where = kind, args, where

    def eval(self, syms, stack=()):
        k, a = self.kind, self.args
        if k == "int":
            return a[0]
        if k == "name":
            name = a[0]
            if name not in syms:
                raise AsmError(f"{self.where}: undefined symbol '{name}'")
            if name in stack:
                raise AsmError(f"{self.where}: symbol '{name}' is defined in terms of itself")
            v = syms[name]
            return v.eval(syms, stack + (name,)) if isinstance(v, _Expr) else v
        if k == "neg":
            return -a[0].eval(syms, stack)
        if k == "rev":
            return int(f"{a[0].eval(syms, stack) & 0xFFFFFFFF:032b}"[::-1], 2)
        x, y = a[1].eval(syms, stack), a[2].eval(syms, stack)
        op = a[0]
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            if y == 0:
                raise AsmError(f"{self.where}: division by zero")
            q = abs(x) // abs(y)
            return q if (x >= 0) == (y >= 0) else -q       # C++ truncates toward zero
        if op == "|":
            return x | y
        if op == "&":
            return x & y
        if op == "^":
            return x ^ y
        if op == "<<":
            return x << y
        return x >> y


# pioasm precedence, lowest first: '::' prefix; << >>; + -; * /; & | ^   (parser.yy %left lines)
_BINARY_LEVELS = [("<<", ">>"), ("+", "-"), ("*", "/"), ("&", "|", "^")]


class _Line:
    def __init__(self, toks, where):
        self.toks, self.i, self.where = toks, 0, where

    def peek(self, k=0):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def next(self):
        t = self.peek()
        self.i += 1
        return t

    def at(self, kind, text=None):
        t = self.peek()
        return t.kind == kind and (text is None or t.text == text)

    def accept(self, kind, text=None):
        if self.at(kind, text):
            return self.next()
        return None

    def expect(self, kind, text=None, what=None):
        t = self.accept(kind, text)
        if t is None:
            raise AsmError(f"{self.where}: expected {what or text or kind}, found {self.peek().text or 'end of line'!r}")
        return t

    def comma(self):
        self.accept("op", ",")

    def done(self):
        if not self.at("eol"):
            raise AsmError(f"{self.where}: unexpected {self.peek().text!r}")

    # values and expressions
    def value(self):
        t = self.peek()
        if t.kind == "num":
            self.next()
            return _Expr("int", t.value, where=self.where)
        if t.kind == "id":
            self.next()
            return _Expr("name", t.text, where=self.where)
        if self.accept("op", "("):
            e = self.expression()
            self.expect("op", ")")
            return e
        raise AsmError(f"{self.where}: expected a value, found {t.text or 'end of line'!r}")

    def expression(self):
        if self.accept("op", "::"):
            return _Expr("rev", self.expression(), where=self.where)
        return self._binary(0)

    def _binary(self, level):
        if level == len(_BINARY_LEVELS):
            return self._unary()
        left = self._binary(level + 1)
        while self.peek().kind == "op" and self.peek().text in _BINARY_LEVELS[level]:
            op = self.next().text
            right = self._binary(level + 1)
            left = _Expr("bin", op, left, right, where=self.where)
        return left

    def _unary(self):
        if self.accept("op", "-"):
            return _Expr("neg", self._unary(), where=self.where)
        if self.accept("op", "::"):
            return _Expr("rev", self._unary(), where=self.where)
        return self.value()


# ----------------------------------------------------------- programs
@dataclass
class Program:
    name: str
    where: str
    origin: int = -1
    pio_version: int = 0
    sideset_bits: int = 0           # data bits, without the enable bit
    sideset_opt: bool = False
    sideset_pindirs: bool = False
    sideset_where: str = ""
    wrap_target: int = None
    wrap: int = None
    instrs: list = field(default_factory=list)     # (where, kind, payload)
    symbols: dict = field(default_factory=dict)
    public: list = field(default_factory=list)      # (name, is_label)
    words: list = field(default_factory=list)
    lang_opts: list = field(default_factory=list)
    config: dict = field(default_factory=dict)      # from .in/.out/.set/.mov_status/.clock_div/.fifo

    @property
    def sideset_total(self):
        return self.sideset_bits + (1 if self.sideset_opt else 0)

    def symbol(self, name):
        """The value of a label or .define in this program (a label is its address from the start)."""
        v = self.symbols[name]
        return v.eval(self.symbols) if isinstance(v, _Expr) else v

    def default_registers(self, offset=0):
        """Register values like pioasm's <name>_program_get_default_config(offset)."""
        exe = isa.RESET_EXECCTRL & ~((31 << 12) | (31 << 7))
        exe |= ((offset + self.wrap) & 31) << 12 | ((offset + self.wrap_target) & 31) << 7
        if self.sideset_opt:
            exe |= 1 << 30
        if self.sideset_pindirs:
            exe |= 1 << 29
        pin = isa.RESET_PINCTRL
        if self.sideset_total:
            pin = (pin & ~(7 << 29)) | (self.sideset_total << 29)
        shift = isa.RESET_SHIFTCTRL
        cfg = self.config
        if "out" in cfg:
            count, right, auto, thresh = cfg["out"]
            pin = (pin & ~(63 << 20)) | ((count & 63) << 20)
            shift = (shift & ~((1 << 19) | (1 << 17) | (31 << 25))) | (right << 19) | (auto << 17) | ((thresh & 31) << 25)
        if "in" in cfg:
            count, right, auto, thresh = cfg["in"]
            shift = (shift & ~((1 << 18) | (1 << 16) | (31 << 20) | 31)) | (right << 18) | (auto << 16) | ((thresh & 31) << 20)
            shift |= count & 31
        if "set" in cfg:
            pin = (pin & ~(7 << 26)) | ((cfg["set"] & 7) << 26)
        if "mov_status" in cfg:
            sel, n = cfg["mov_status"]
            exe = (exe & ~0x7F) | (sel << 5) | (n & 31)
        div = isa.RESET_CLKDIV
        if "clock_div" in cfg:
            div = isa.clkdiv(int(cfg["clock_div"]))
        return {"clkdiv": div, "execctrl": exe, "shiftctrl": shift, "pinctrl": pin}


def relocate(words, offset):
    """Add a load offset to JMP targets, as the Pico SDK does when it loads a program."""
    out = []
    for w in words:
        if w >> 13 == isa.OP_JMP:
            w = (w & ~31) | ((w + offset) & 31)
        out.append(w)
    return out


# ----------------------------------------------------------- assembler
class Assembler:
    def __init__(self, filename="<input>"):
        self.filename = filename
        self.programs = []
        self.globals = {}
        self.global_public = []
        self.default_version = 0

    @property
    def current(self):
        return self.programs[-1] if self.programs else None

    def need_program(self, where, what):
        if not self.current:
            raise AsmError(f"{where}: {what} is not allowed before the first .program")
        return self.current

    def need_before_instructions(self, p, where, what):
        if p.instrs:
            raise AsmError(f"{where}: {what} must appear before the first instruction")

    def need_version(self, p, where, what):
        if p.pio_version < 1:
            raise AsmError(f"{where}: {what} requires .pio_version 1 (RP2350)")

    def assemble(self, source):
        source = _strip_comments(source)
        for lineno, text in enumerate(source.split("\n"), 1):
            where = f"{self.filename}:{lineno}"
            line = _Line(_tokenize(text, where), where)
            if line.at("eol"):
                continue
            if line.at("dir"):
                self.directive(line)
            else:
                self.statement(line)
        for p in self.programs:
            self.encode(p)
        return self.programs

    # directives
    def directive(self, ln):
        d = ln.next().text
        where = ln.where
        if d == ".program":
            name = ln.expect("id", what="a program name").text
            if any(p.name == name for p in self.programs):
                raise AsmError(f"{where}: program {name} already exists")
            self.programs.append(Program(name, where, pio_version=self.default_version))
        elif d == ".define":
            public = bool(ln.accept("kw", "public") or ln.accept("op", "*"))
            name = ln.expect("id", what="a symbol name").text
            expr = ln.expression()
            table, pub = (self.current.symbols, self.current.public) if self.current else (self.globals, self.global_public)
            if name in table:
                raise AsmError(f"{where}: symbol '{name}' is already defined")
            table[name] = expr
            if public:
                pub.append((name, False))
        elif d == ".origin":
            p = self.need_program(where, ".origin")
            self.need_before_instructions(p, where, ".origin")
            p.origin = ln.value().eval(self.symtab(p))
            if not 0 <= p.origin < isa.IMEM_WORDS:
                raise AsmError(f"{where}: .origin must be between 0 and {isa.IMEM_WORDS - 1}")
        elif d == ".pio_version":
            # allowed before the first .program, where it sets the default for the file
            p = self.current
            if p:
                self.need_before_instructions(p, where, ".pio_version")
            if ln.accept("kw", "rp2040"):
                v = 0
            elif ln.accept("kw", "rp2350"):
                v = 1
            else:
                v = ln.expect("num", what="0, 1, RP2040 or RP2350").value
            if v > 1:
                raise AsmError(f"{where}: unknown .pio_version {v}")
            if p:
                p.pio_version = v
            else:
                self.default_version = v
        elif d == ".side_set":
            p = self.need_program(where, ".side_set")
            self.need_before_instructions(p, where, ".side_set")
            bits = ln.value().eval(self.symtab(p))
            p.sideset_opt = bool(ln.accept("kw", "optional") or ln.accept("kw", "opt"))
            p.sideset_pindirs = bool(ln.accept("kw", "pindirs"))
            if bits < 0:
                raise AsmError(f"{where}: number of side set bits must be positive")
            if bits + p.sideset_opt > 5:
                raise AsmError(f"{where}: maximum number of side set bits " + ("with optional is 4" if p.sideset_opt else "is 5"))
            p.sideset_bits, p.sideset_where = bits, where
        elif d == ".wrap_target":
            p = self.need_program(where, ".wrap_target")
            if p.wrap_target is not None:
                raise AsmError(f"{where}: .wrap_target was already specified")
            p.wrap_target = len(p.instrs)
        elif d == ".wrap":
            p = self.need_program(where, ".wrap")
            if p.wrap is not None:
                raise AsmError(f"{where}: .wrap was already specified")
            if not p.instrs:
                raise AsmError(f"{where}: .wrap cannot be placed before the first program instruction")
            p.wrap = len(p.instrs) - 1
        elif d == ".word":
            p = self.need_program(where, "instruction")
            p.instrs.append((where, "word", ln.value()))
        elif d == ".lang_opt":
            p = self.need_program(where, ".lang_opt")
            p.lang_opts.append(ln.toks[1:-1])
            return
        elif d in (".in", ".out"):
            p = self.need_program(where, d)
            self.need_before_instructions(p, where, d)
            count = ln.value().eval(self.symtab(p))
            right = 0 if ln.accept("kw", "left") else 1
            ln.accept("kw", "right")
            auto = 1 if ln.accept("kw", "auto") else 0
            ln.accept("kw", "manual")
            thresh = ln.value().eval(self.symtab(p)) if not ln.at("eol") else 32
            p.config[d[1:]] = (count, right, auto, thresh)
        elif d == ".set":
            p = self.need_program(where, ".set")
            self.need_before_instructions(p, where, ".set")
            p.config["set"] = ln.value().eval(self.symtab(p))
        elif d == ".clock_div":
            p = self.need_program(where, ".clock_div")
            t = ln.next()
            if t.kind not in ("num", "float"):
                raise AsmError(f"{where}: .clock_div needs a number")
            if t.value != int(t.value):
                raise AsmError(f"{where}: NANDseq-P v1 has an integer clock divider; .clock_div {t.text} is fractional")
            p.config["clock_div"] = int(t.value)
        elif d == ".fifo":
            p = self.need_program(where, ".fifo")
            self.need_before_instructions(p, where, ".fifo")
            mode = ln.next().text
            if mode != "txrx":
                raise AsmError(f"{where}: .fifo {mode}: FIFO joining is not in NANDseq-P ISA v1")
            p.config["fifo"] = mode
        elif d == ".mov_status":
            p = self.need_program(where, ".mov_status")
            self.need_before_instructions(p, where, ".mov_status")
            if ln.accept("kw", "txfifo") or (ln.at("kw", "tx") and ln.next()):
                ln.expect("op", "<")
                p.config["mov_status"] = (0, ln.value().eval(self.symtab(p)))
            elif ln.accept("kw", "rxfifo"):
                ln.expect("op", "<")
                p.config["mov_status"] = (1, ln.value().eval(self.symtab(p)))
            elif ln.accept("kw", "irq"):
                ln.accept("kw", "next") or ln.accept("kw", "prev")
                ln.expect("kw", "set")
                p.config["mov_status"] = (2, ln.value().eval(self.symtab(p)))
            else:
                raise AsmError(f"{where}: expected 'txfifo < N', 'rxfifo < N' or 'irq set N'")
        else:
            raise AsmError(f"{where}: unknown directive {d}")
        ln.done()

    def symtab(self, p):
        t = dict(self.globals)
        if p:
            t.update(p.symbols)
        return t

    # labels and instructions
    def statement(self, ln):
        where = ln.where
        p = None
        # label: [PUBLIC|*] ID ':'
        k = 0
        public = False
        if ln.at("kw", "public") or ln.at("op", "*"):
            public, k = True, 1
        if ln.peek(k).kind == "id" and ln.peek(k + 1).kind == "op" and ln.peek(k + 1).text == ":":
            p = self.need_program(where, "label")
            ln.i += k
            name = ln.next().text
            ln.next()
            if name in p.symbols:
                raise AsmError(f"{where}: symbol '{name}' is already defined")
            p.symbols[name] = _Expr("int", len(p.instrs), where=where)
            if public:
                p.public.append((name, True))
            if ln.at("eol"):
                return
        p = self.need_program(where, "instruction")
        p.instrs.append((where, "instr", self.instruction(ln, p)))

    def instruction(self, ln, p):
        where = ln.where
        t = ln.next()
        if t.kind != "kw":
            raise AsmError(f"{where}: unknown instruction {t.text!r}")
        m = t.text
        ins = {"m": m}
        if m == "nop":
            pass
        elif m == "jmp":
            cond = 0
            if ln.accept("op", "!"):
                if ln.accept("kw", "x"):
                    cond = 1
                elif ln.accept("kw", "y"):
                    cond = 3
                else:
                    ln.expect("kw", "osre", what="x, y or osre")
                    cond = 7
            elif ln.at("kw", "x") or ln.at("kw", "y"):
                r = ln.next().text
                if ln.accept("op", "--"):
                    cond = 2 if r == "x" else 4
                elif r == "x" and ln.accept("op", "!="):
                    ln.expect("kw", "y")
                    cond = 5
                else:
                    raise AsmError(f"{where}: expected a jmp condition")
            elif ln.accept("kw", "pin"):
                cond = 6
            ln.comma()
            ins.update(cond=cond, target=ln.expression())
        elif m == "wait":
            pol = None
            if not (ln.at("kw", "irq") or ln.at("kw", "gpio") or ln.at("kw", "pin") or ln.at("kw", "jmppin")):
                pol = ln.value()
            ins["pol"] = pol or _Expr("int", 1, where=where)
            src = ln.next()
            if src.kind != "kw" or src.text not in ("irq", "gpio", "pin", "jmppin"):
                raise AsmError(f"{where}: expected irq, gpio, pin or jmppin")
            mode = 0
            if src.text == "irq":
                if ln.accept("kw", "prev"):
                    self.need_version(p, where, "irq prev")
                    mode = 1
                elif ln.accept("kw", "next"):
                    self.need_version(p, where, "irq next")
                    mode = 3
                ln.comma()
                idx = ln.value()
                if ln.accept("kw", "rel"):
                    if mode:
                        raise AsmError(f"{where}: 'rel' is not supported for 'irq prev' or 'irq next'")
                    mode = 2
                ins.update(src=2, idx=idx, mode=mode)
            elif src.text == "jmppin":
                self.need_version(p, where, "wait jmppin")
                idx = ln.value() if ln.accept("op", "+") else _Expr("int", 0, where=where)
                ins.update(src=3, idx=idx, mode=0)
            else:
                ln.comma()
                ins.update(src=0 if src.text == "gpio" else 1, idx=ln.value(), mode=0)
        elif m in ("in", "out"):
            table = {"in": {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 5, "isr": 6, "osr": 7},
                     "out": {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6, "exec": 7}}[m]
            t2 = ln.next()
            if m == "in" and _is_ts(t2):
                sel = 4                                        # TS, NANDseq-P's source 100 (isa.md 9.1)
            elif t2.kind != "kw" or t2.text not in table:
                raise AsmError(f"{where}: invalid {m} {'source' if m == 'in' else 'destination'} {t2.text!r}")
            else:
                sel = table[t2.text]
            ln.comma()
            ins.update(sel=sel, count=ln.value())
        elif m in ("push", "pull"):
            flag = ln.accept("kw", "iffull" if m == "push" else "ifempty") is not None
            block = True
            if ln.accept("kw", "noblock"):
                block = False
            else:
                ln.accept("kw", "block")
            ins.update(flag=flag, block=block)
        elif m == "mov":
            dsts = {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "exec": 4, "pc": 5, "isr": 6, "osr": 7}
            t2 = ln.next()
            if t2.kind == "kw" and t2.text == "rxfifo":
                raise AsmError(f"{where}: mov rxfifo[] is not in NANDseq-P ISA v1")
            if t2.kind != "kw" or t2.text not in dsts:
                raise AsmError(f"{where}: invalid mov destination {t2.text!r}")
            if t2.text == "pindirs":
                self.need_version(p, where, "mov pindirs")
            ln.comma()
            op = 0
            if ln.accept("op", "!") or ln.accept("op", "~"):
                op = 1
            elif ln.accept("op", "::"):
                op = 2
            srcs = {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 5, "isr": 6, "osr": 7}
            t3 = ln.next()
            if t3.kind == "kw" and t3.text == "rxfifo":
                raise AsmError(f"{where}: mov from rxfifo[] is not in NANDseq-P ISA v1")
            if _is_ts(t3):
                src = 4                                        # TS (isa.md 9.1)
            elif t3.kind != "kw" or t3.text not in srcs:
                raise AsmError(f"{where}: invalid mov source {t3.text!r}")
            else:
                src = srcs[t3.text]
            ins.update(dst=dsts[t2.text], op=op, src=src)
        elif m == "irq":
            mode = 0
            if ln.accept("kw", "prev"):
                self.need_version(p, where, "irq prev")
                mode = 1
            elif ln.accept("kw", "next"):
                self.need_version(p, where, "irq next")
                mode = 3
            mod = 0                                   # 0 set, 1 set+wait, 2 clear (pioasm enum irq)
            if ln.accept("kw", "clear"):
                mod = 2
            elif ln.accept("kw", "wait"):
                mod = 1
            else:
                ln.accept("kw", "nowait") or ln.accept("kw", "set")
            idx = ln.value()
            if ln.accept("kw", "rel"):
                if mode:
                    raise AsmError(f"{where}: 'rel' is not supported for 'irq prev' or 'irq next'")
                mode = 2
            ins.update(mod=mod, idx=idx, mode=mode)
        elif m == "set":
            dsts = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}
            t2 = ln.next()
            if t2.kind != "kw" or t2.text not in dsts:
                raise AsmError(f"{where}: invalid set destination {t2.text!r}")
            ln.comma()
            ins.update(dst=dsts[t2.text], value=ln.value())
        else:
            raise AsmError(f"{where}: unknown instruction {m!r}")
        # side-set and delay, either order
        ins["side"] = ins["delay"] = None
        for _ in range(2):
            if ln.at("kw", "side") or ln.at("kw", "sideset") or ln.at("kw", "side_set"):
                ln.next()
                if ins["side"] is not None:
                    raise AsmError(f"{where}: side set specified twice")
                ins["side"] = ln.value()
            elif ln.accept("op", "["):
                if ins["delay"] is not None:
                    raise AsmError(f"{where}: delay specified twice")
                ins["delay"] = ln.expression()
                ln.expect("op", "]")
        ln.done()
        return ins

    # pass 2
    def encode(self, p):
        syms = self.symtab(p)
        n = len(p.instrs)
        if n == 0:
            raise AsmError(f"{p.where}: program {p.name} has no instructions")
        if p.origin >= 0 and p.origin + n > isa.IMEM_WORDS:
            raise AsmError(f"{p.where}: program {p.name} does not fit at .origin {p.origin}")
        if n > isa.IMEM_WORDS:
            raise AsmError(f"{p.where}: program {p.name} has {n} instructions; the memory holds {isa.IMEM_WORDS}")
        if p.wrap_target is None:
            p.wrap_target = 0
        if p.wrap is None:
            p.wrap = n - 1
        delay_max = 31 >> p.sideset_total
        side_max = (1 << p.sideset_bits) - 1
        words = []
        for where, kind, ins in p.instrs:
            ev = lambda e: e.eval(syms)  # noqa: E731
            if kind == "word":
                v = ev(ins)
                if not 0 <= v <= 0xFFFF:
                    raise AsmError(f"{where}: .word value must be a positive 16 bit value")
                words.append(v)
                continue
            m = ins["m"]
            if m == "nop":
                op, a1, a2 = isa.OP_MOV, 2, 2                         # mov y, y
            elif m == "jmp":
                tgt = ev(ins["target"])
                if tgt < 0:
                    raise AsmError(f"{where}: jmp target address must be positive")
                if tgt >= n:
                    raise AsmError(f"{where}: jmp target address {tgt} is beyond the end of the program")
                op, a1, a2 = isa.OP_JMP, ins["cond"], tgt
            elif m == "wait":
                pol, idx = ev(ins["pol"]), ev(ins["idx"])
                if pol not in (0, 1):
                    raise AsmError(f"{where}: 'wait' polarity must be 0 or 1")
                limit = {0: 31, 1: 31, 2: 7, 3: 3}[ins["src"]]
                what = {0: "absolute GPIO number", 1: "pin number", 2: "irq number", 3: "jmppin offset"}[ins["src"]]
                if not 0 <= idx <= limit:
                    raise AsmError(f"{where}: {what} must be >= 0 and <= {limit}")
                op, a1, a2 = isa.OP_WAIT, (pol << 2) | ins["src"], idx | (ins["mode"] << 3)
            elif m in ("in", "out"):
                cnt = ev(ins["count"])
                if not 1 <= cnt <= 32:
                    raise AsmError(f"{where}: '{m}' bit count must be >= 1 and <= 32")
                op, a1, a2 = (isa.OP_IN if m == "in" else isa.OP_OUT), ins["sel"], cnt & 31
            elif m in ("push", "pull"):
                op, a1, a2 = isa.OP_PUSHPULL, ((m == "pull") << 2) | (ins["flag"] << 1) | ins["block"], 0
            elif m == "mov":
                op, a1, a2 = isa.OP_MOV, ins["dst"], ins["src"] | (ins["op"] << 3)
            elif m == "irq":
                idx = ev(ins["idx"])
                if not 0 <= idx <= 7:
                    raise AsmError(f"{where}: irq number must be >= 0 and <= 7")
                op, a1, a2 = isa.OP_IRQ, ins["mod"], idx | (ins["mode"] << 3)
            else:
                v = ev(ins["value"])
                if not 0 <= v <= 31:
                    raise AsmError(f"{where}: 'set' value must be >= 0 and <= 31")
                op, a1, a2 = isa.OP_SET, ins["dst"], v
            delay = ev(ins["delay"]) if ins["delay"] is not None else 0
            if delay < 0:
                raise AsmError(f"{where}: instruction delay must be positive")
            if delay > delay_max:
                if delay_max == 31:
                    raise AsmError(f"{where}: instruction delay must be <= 31")
                raise AsmError(f"{where}: the instruction delay limit is {delay_max} because of the side set "
                               f"specified at {p.sideset_where}")
            ss = 0
            if ins["side"] is not None:
                if p.sideset_total == 0:
                    raise AsmError(f"{where}: side set is specified but the program has no .side_set")
                ss = ev(ins["side"])
                if ss < 0:
                    raise AsmError(f"{where}: side set value must be >=0")
                if ss > side_max:
                    raise AsmError(f"{where}: the maximum side set value is {side_max} based on the configuration "
                                   f"specified at {p.sideset_where}")
                ss <<= 5 - p.sideset_total
                if p.sideset_opt:
                    ss |= 0x10
            elif p.sideset_total and not p.sideset_opt:
                raise AsmError(f"{where}: instruction requires 'side' to specify side set value for the instruction "
                               f"because non optional sideset was specified for the program at {p.sideset_where}")
            words.append((op << 13) | ((delay | ss) << 8) | (a1 << 5) | (a2 & 31))
        p.words = words


def assemble(source, filename="<input>"):
    """Assemble source text; returns a list of Program objects."""
    return Assembler(filename).assemble(source)


def assemble_one(source, filename="<input>"):
    """Assemble source text that holds one program; returns that Program."""
    progs = assemble(source, filename)
    if len(progs) != 1:
        raise AsmError(f"{filename}: expected one program, found {len(progs)}")
    return progs[0]


def assemble_file(path):
    with open(path) as f:
        return assemble(f.read(), str(path))


# ----------------------------------------------------------- outputs
def to_readmemh(words):
    return "".join(f"{w:04x}\n" for w in words)


def spi_load_frame(words, addr=0):
    """Bytes of one WRITE_IMEM frame (docs/info.md): 0x01, address, then each word high byte first."""
    out = bytearray([0x01, addr & 31])
    for w in words:
        out += bytes([w >> 8, w & 0xFF])
    return bytes(out)


def listing(p):
    lines = [f"; .program {p.name}  ({len(p.words)} words, wrap {p.wrap_target}..{p.wrap})"]
    for i, w in enumerate(p.words):
        mark = " <- wrap_target" if i == p.wrap_target else ""
        mark += " <- wrap" if i == p.wrap else ""
        lines.append(f"{i:2d}: {w:04x}  {isa.disasm(w, p.sideset_total, p.sideset_opt)}{mark}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nandseq.asm", description=__doc__.split("\n")[0])
    ap.add_argument("source")
    ap.add_argument("-f", "--format", choices=["list", "hex", "spi", "json"], default="list")
    ap.add_argument("-o", "--output")
    ap.add_argument("-p", "--program", help="program name, if the file holds several")
    ap.add_argument("--offset", type=int, default=0, help="load address: relocates JMP targets")
    args = ap.parse_args(argv)
    try:
        progs = assemble_file(args.source)
    except AsmError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.program:
        progs = [p for p in progs if p.name == args.program]
        if not progs:
            print(f"error: no program named {args.program}", file=sys.stderr)
            return 1
    chunks = []
    for p in progs:
        words = relocate(p.words, args.offset)
        if args.format == "list":
            chunks.append(listing(p))
        elif args.format == "hex":
            chunks.append(to_readmemh(words))
        elif args.format == "spi":
            chunks.append(spi_load_frame(words, args.offset).hex(" "))
        else:
            chunks.append(json.dumps({"name": p.name, "words": words, "origin": p.origin,
                                      "wrap_target": p.wrap_target, "wrap": p.wrap,
                                      "sideset": {"bits": p.sideset_bits, "opt": p.sideset_opt,
                                                  "pindirs": p.sideset_pindirs},
                                      "registers": p.default_registers(args.offset)}, indent=2))
    text = "\n".join(chunks).rstrip("\n") + "\n"
    if args.output:
        with open(args.output, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
