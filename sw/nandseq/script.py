# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Images: a whole experiment as the words of BUF (v2 draft, docs/isa.md 14).

An Image is a script and its data. Each method below adds one command, or the register writes that start a
unit. A place in BUF is a label, a pair (label, offset), or an address; labels may come later. The host writes
image.build() to BUF address 0, writes GO to SCRIPT_CTRL, and reads the results.

    img = Image()
    img.frames(host.load_frames(program, lane=0))     # what the host would send, recorded instead
    img.label("round")
    img.feed(0, "page", 24, flag=0)
    img.wait(0, limit=100_000)
    img.djnz("rounds", "round")
    img.end(flags=1)
    img.data("page", words)
    img.data("rounds", [3])
"""
from . import host, isa

END, WRITE, STORE, WAIT, LOAD, ADD, DJNZ, JUMP = range(8)
CONDS = ["always", "errors", "no errors", "timed out", "not timed out"]


class Image:
    def __init__(self, words=1024):
        self.size = words
        self.code, self.tail, self.at = [], [], {}       # a word is a number, or a function of the labels

    # ---------------------------------------------------------- places
    def label(self, name):
        """The next command's address."""
        assert name not in self.at, f"label {name} twice"
        self.at[name] = ("code", len(self.code))

    def data(self, name, words):
        """Words after the script. `words` may be a number: that many words of 0."""
        assert name not in self.at, f"label {name} twice"
        self.at[name] = ("data", len(self.tail))
        self.tail += [0] * words if isinstance(words, int) else list(words)

    def address(self, place):
        if isinstance(place, int):
            return place
        name, offset = place if isinstance(place, tuple) else (place, 0)
        section, index = self.at[name]
        return index + offset + (len(self.code) if section == "data" else 0)

    def area(self, place, count):
        """PTR and COUNT, for a register or a data word."""
        return lambda: isa.area(self.address(place), count)

    def build(self):
        words = [w() if callable(w) else w for w in self.code + self.tail]
        assert len(words) <= self.size, f"{len(words)} words, and BUF has {self.size}"
        return [w & 0xFFFFFFFF for w in words]

    # -------------------------------------------------------- commands
    def end(self, flags=0):
        self.code.append(END << 28 | flags << 10)

    def write(self, reg, *values):
        """Values to consecutive registers, starting at `reg`."""
        self.code += [WRITE << 28 | len(values) << 18 | reg << 10, *values]

    def write_same(self, reg, values):
        """Every value to the one register `reg`: pushes, forced instructions."""
        self.code += [WRITE << 28 | 1 << 27 | len(values) << 18 | reg << 10, *values]

    def write_packed(self, reg, values):
        """16-bit values to consecutive registers, two to a word."""
        v = list(values) + [0]
        self.code.append(WRITE << 28 | 1 << 26 | len(values) << 18 | reg << 10)
        self.code += [v[i] | v[i + 1] << 16 for i in range(0, len(values), 2)]

    def store(self, reg, count=1):
        """`count` registers of the data plane to BUF at RP, which moves on (set it with write(REG_SCRIPT_RP))."""
        self.code.append(STORE << 28 | count << 18 | reg << 10)

    def wait(self, flag, limit=0, clear=True):
        """Until IRQ flag `flag` is set, for `limit` clock cycles at most (0: for ever)."""
        self.code += [WAIT << 28 | clear << 13 | flag << 10, limit]

    def pause(self, cycles):
        self.code += [WAIT << 28 | 1 << 14, cycles]

    def load(self, place, reg):
        self.code.append(lambda: LOAD << 28 | reg << 10 | self.address(place))

    def add(self, place, value):
        assert -1 << 17 <= value < 1 << 17, value
        self.code.append(lambda: ADD << 28 | (value & 0x3FFFF) << 10 | self.address(place))

    def djnz(self, place, target):
        self.code.append(lambda: DJNZ << 28 | self.address(target) << 10 | self.address(place))

    def jump(self, target, cond="always"):
        self.code.append(lambda: JUMP << 28 | self.address(target) << 10 | CONDS.index(cond))

    # ----------------------------------------------------------- units
    def feed(self, lane, place, count, **ctrl):
        """FEED `count` words from `place` to `lane`. With gen=1 `place` is the generator's seed."""
        if ctrl.get("gen"):
            self.write(isa.REG_FEED_DATA, place, isa.area(0, count), isa.feed_ctrl(lane, **ctrl))
        else:
            self.write(isa.REG_FEED_AREA, self.area(place, count), isa.feed_ctrl(lane, **ctrl))

    def drain(self, lane, count, place=0, seed=None, **ctrl):
        """DRAIN `count` words from `lane`: store=1 and check=1 work at `place`, check=1 with a seed on the
        generator's words; with neither, the words are dropped."""
        if seed is not None:
            self.write(isa.REG_DRAIN_DATA, seed, self.area(place, count), isa.drain_ctrl(lane, gen=1, **ctrl))
        else:
            self.write(isa.REG_DRAIN_AREA, self.area(place, count), isa.drain_ctrl(lane, **ctrl))

    # ------------------------------------------------ recorded frames
    def frames(self, frames):
        """What the host would send (host.py): register writes, instructions, pushes, forced instructions."""
        for f in frames:
            words = [int.from_bytes(f[i:i + 4], "big") for i in range(2, len(f) - 3, 4)]
            pairs = [int.from_bytes(f[i:i + 2], "big") for i in range(2, len(f) - 1, 2)]
            if f[0] == host.CMD_WRITE_REG:
                self.write(f[1], *words)
            elif f[0] == host.CMD_WRITE_IMEM:
                self.write_packed(isa.REG_INSTR_MEM0 + f[1], pairs)
            elif f[0] == host.CMD_TXF_PUSH32:
                self.write_same(isa.reg_txf(f[1]), words)
            elif f[0] == host.CMD_FORCE:
                self.write(isa.reg_sm(f[1], isa.SM_INSTR), pairs[0])
            else:
                raise ValueError(f"no script command does what frame {f[:2].hex()} does")
