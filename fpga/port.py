# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The serial port behind which the board is (text_host.v), for board.py and play.py. It needs nothing but Python."""
import errno
import fcntl
import os
import select
import struct
import sys
import termios
import time
import tty

SLOW, FAST = 115_200, 1_000_000             # the two rates of the board
IOSSIOSPEED = 0x80045402                    # macOS: any rate, <IOKit/serial/ioss.h>
TCGETS2, TCSETSW2, BOTHER, CBAUD = 0x802C542A, 0x402C542C, 0o10000, 0o10017        # Linux: any rate, <asm-generic/termbits.h>


class Port:
    """A serial port"""

    def __init__(self, path):
        self.path, self.fd = path, os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        self.rate(SLOW)
        self.drop()

    def drop(self):
        """What has come and nobody has read"""
        termios.tcflush(self.fd, termios.TCIFLUSH)

    def rate(self, baud):
        known = getattr(termios, f"B{baud}", None)
        now = termios.tcgetattr(self.fd)
        now[2] |= termios.CLOCAL | termios.CREAD
        now[4] = now[5] = known or termios.B115200
        termios.tcsetattr(self.fd, termios.TCSADRAIN, now)
        if known is None:
            try:
                if sys.platform == "linux":
                    t = list(struct.unpack("4IB19B2I", fcntl.ioctl(self.fd, TCGETS2, bytes(44))))
                    t[2], t[-2], t[-1] = t[2] & ~CBAUD | BOTHER, baud, baud
                    fcntl.ioctl(self.fd, TCSETSW2, struct.pack("4IB19B2I", *t))
                else:
                    fcntl.ioctl(self.fd, IOSSIOSPEED, struct.pack("I", baud))
            except OSError as e:
                if e.errno != errno.ENOTTY:
                    raise
                now[4] = now[5] = baud      # a pseudo terminal, behind which is a simulated board. It looks here
                termios.tcsetattr(self.fd, termios.TCSADRAIN, now)

    def exchange(self, text, lines, seconds=5):
        """Sends the text, and returns what comes until there are so many lines. The answer comes while the question is still on its way, and is as long"""
        out, got, end = text.encode(), b"", time.monotonic() + seconds
        while out or got.count(b"\n") < lines:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"{self.path}: {got.count(10)} of {lines} lines have come")
            can_read, can_write, _ = select.select([self.fd], [self.fd] if out else [], [], left)
            if can_read:
                got += os.read(self.fd, 4096)
            if can_write:
                out = out[os.write(self.fd, out[:256]):]
        termios.tcdrain(self.fd)
        return got.decode("ascii", "replace")
