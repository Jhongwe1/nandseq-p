# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate model of one NANDseq-P lane and its TX FIFO (spike subset).

The model follows src/nandseq_lane.v clock edge by clock edge: call clock()
once per rising edge while the lane is enabled, then read .pins. The tests
compare these pins with the RTL's on every cycle.
"""
from collections import deque

M16 = 0xFFFF


class Lane:
    def __init__(self, program, clkdiv=1, out_base=0, out_count=0, set_base=0, set_count=0, jmp_pin=0):
        if len(program) > 32:
            raise ValueError("the spike window holds 32 instructions")
        self.imem = list(program) + [0] * (32 - len(program))
        self.clkdiv, self.jmp_pin = clkdiv & M16, jmp_pin & 7
        self.out_base, self.out_count = out_base & 7, out_count & 15
        self.set_base, self.set_count = set_base & 7, set_count & 7
        self.txf = deque()
        self.restart()

    def restart(self):
        self.pc = self.x = self.y = self.osr = 0
        self.osr_count, self.delay, self.div, self.pins = 16, 0, 0, 0
        self.illegal = False
        self.txf.clear()

    def push(self, value):
        if len(self.txf) < 4:              # a push into a full FIFO is dropped (RTL sets overflow)
            self.txf.append(value & M16)

    def _write_pins(self, base, count, val):
        for i in range(min(count, 8)):
            p = (base + i) & 7
            self.pins = (self.pins & ~(1 << p)) | (((val >> i) & 1) << p)

    @property
    def stalled(self):
        return self.delay == 0 and self._pull_waits()

    def _decode(self):
        w = self.imem[self.pc]
        return w >> 13, (w >> 8) & 31, (w >> 5) & 7, w & 31, w

    def _pull_takes(self):
        op, _, _, _, w = self._decode()
        is_pull, if_empty = (w >> 7) & 1, (w >> 6) & 1
        return op == 0b100 and is_pull and not (if_empty and self.osr_count < 16)

    def _pull_waits(self):
        _, _, _, _, w = self._decode()
        return self._pull_takes() and not self.txf and bool((w >> 5) & 1)

    def clock(self, pins_in=0):
        """One rising clock edge with the lane enabled."""
        bypass = self.clkdiv <= 1
        wrap = self.div == ((self.clkdiv - 1) & M16)
        tick = bypass or wrap
        self.div = 0 if (bypass or wrap) else (self.div + 1) & M16
        if not tick:
            return
        if self.delay:
            self.delay -= 1
            return
        if self._pull_waits():
            return                                         # stall: PC and delay stay
        op, delay, sel, low5, w = self._decode()
        takes = self._pull_takes()                         # decide everything before any state changes
        x, y = self.x, self.y                              # conditions use the values before the edge
        self.pc, self.delay = (self.pc + 1) & 31, delay
        if op == 0b000:                                    # JMP
            cond = [True, x == 0, x != 0, y == 0, y != 0, x != y,
                     bool((pins_in >> self.jmp_pin) & 1), self.osr_count < 16][sel]
            if cond:
                self.pc = low5
            if sel == 2:
                self.x = (x - 1) & M16
            if sel == 4:
                self.y = (y - 1) & M16
        elif op == 0b011:                                  # OUT
            n = 16 if (low5 == 0 or low5 > 16) else low5
            val = self.osr & ((1 << n) - 1)
            self.osr = 0 if n == 16 else self.osr >> n
            self.osr_count = min(self.osr_count + n, 16)
            if sel == 0:
                self._write_pins(self.out_base, self.out_count, val)
            elif sel == 1:
                self.x = val
            elif sel == 2:
                self.y = val
            elif sel != 3:
                self.illegal = True
        elif op == 0b100:                                  # PUSH/PULL
            if not (w >> 7) & 1:
                self.illegal = True
            elif takes:
                self.osr_count = 0
                self.osr = self.txf.popleft() if self.txf else x
        elif op == 0b111:                                  # SET
            if sel == 0:
                self._write_pins(self.set_base, self.set_count, low5)
            elif sel == 1:
                self.x = low5
            elif sel == 2:
                self.y = low5
            else:
                self.illegal = True
        else:
            self.illegal = True


def uart_decode(samples, bit_cycles, pin=0):
    """Decode 8N1 bytes from a per-cycle list of pin bytes; returns (bytes, framing_errors)."""
    out, errors, i, n = bytearray(), 0, 1, len(samples)
    bit = lambda k: (samples[k] >> pin) & 1
    while i < n:
        if bit(i - 1) == 1 and bit(i) == 0:                # falling edge: start bit
            mid = i + bit_cycles // 2
            if mid + 9 * bit_cycles >= n:
                break
            if bit(mid) != 0:
                i += 1
                continue
            value = sum(bit(mid + (k + 1) * bit_cycles) << k for k in range(8))
            if bit(mid + 9 * bit_cycles) != 1:
                errors += 1
            out.append(value)
            i = mid + 9 * bit_cycles
        else:
            i += 1
    return bytes(out), errors
