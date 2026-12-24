# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""BUF, the data plane's SRAM, as docs/isa.md 14.1 has it, rule by rule: SPI frames in, MISO bytes out.

The tests compare the RTL with this model (test/port, test/test_buf.py). It knows nothing about clock
cycles: 14.1 promises what a frame does, not when.
"""
from .host import CMD_BUF_READ, CMD_BUF_WRITE

STATUS = "status"      # a MISO byte that carries the status byte
UNKNOWN = None         # a word that nobody has written since the last reset, and its MISO bytes


class Buf:
    def __init__(self, words=1024):
        self.words = words                       # 1024, 512, or 0: a chip without BUF
        self.reset()

    def reset(self):
        self.mem = [UNKNOWN] * self.words        # B8: not cleared, but nothing is promised either

    def frame(self, data, bits=None):
        """One frame. `data` is what the host sends; CS_N rises after `bits` SCK rising edges (all of
        them by default). Returns what MISO carries: one entry for each byte that was started, which is
        STATUS, a value from BUF, or UNKNOWN."""
        bits = 8 * len(data) if bits is None else bits
        whole = bits // 8                                   # a byte counts once its last bit is in
        miso = [STATUS] * ((bits + 7) // 8)                 # B6
        if not self.words or whole < 3:                     # B10; or the address never arrived
            return miso
        address = int.from_bytes(data[1:3], "big")
        if data[0] == CMD_BUF_WRITE:
            for k in range((whole - 3) // 4):               # B3: only words that arrived whole
                self.mem[(address + k) % self.words] = int.from_bytes(data[3 + 4 * k:7 + 4 * k], "big")
        elif data[0] == CMD_BUF_READ:
            for i in range(4, len(miso)):                   # after the command, the address and the dummy byte
                word = self.mem[(address + (i - 4) // 4) % self.words]      # B2
                miso[i] = UNKNOWN if word is UNKNOWN else (word >> (24 - 8 * ((i - 4) % 4))) & 0xFF
        return miso
