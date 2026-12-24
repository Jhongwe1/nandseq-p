# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The model of BUF (nandseq/buf.py) keeps the rules of docs/isa.md 14.1, one test for each rule that a
model without clock cycles can show. The RTL is compared with the model in test/port and test/test_buf.py."""
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import host  # noqa: E402
from nandseq.buf import STATUS, UNKNOWN, Buf  # noqa: E402


def read(b, addr, count=1):
    return host.words_from_reply(bytes(b.frame(host.buf_read(addr, count))[4:]), 0)


@pytest.mark.parametrize("n", [1024, 512])
def test_b2_addresses_count_words_modulo_the_size(n):
    b = Buf(n)
    b.frame(host.buf_write(n - 2, [1, 2, 3]))
    assert (b.mem[n - 2], b.mem[n - 1], b.mem[0], b.mem[1]) == (1, 2, 3, UNKNOWN)
    assert read(b, 0xFC00 + n - 2, 3) == [1, 2, 3]                 # 0xFC00 is a multiple of both sizes


def test_b3_only_whole_words_are_written():
    b = Buf()
    b.frame(host.buf_write(4, [0xAAAAAAAA, 0xBBBBBBBB]))
    frame = host.buf_write(4, [0x11111111, 0x22222222])
    for bits in range(24 + 32):
        b.frame(frame, bits)
        assert b.mem[4:6] == [0xAAAAAAAA, 0xBBBBBBBB], bits
    b.frame(frame, 24 + 63)
    assert b.mem[4:6] == [0x11111111, 0xBBBBBBBB]
    b.frame(frame, 24 + 64)
    assert b.mem[4:6] == [0x11111111, 0x22222222]


def test_b4_reading_changes_nothing():
    b, rng = Buf(512), random.Random(1)
    b.frame(host.buf_write(0, [rng.getrandbits(32) for _ in range(512)]))
    before = list(b.mem)
    for _ in range(200):
        frame = host.buf_read(rng.randrange(1 << 16), rng.randint(0, 9))
        b.frame(frame, rng.randint(1, 8 * len(frame)))
    assert b.mem == before


def test_b6_status_wherever_no_word_is_returned():
    b = Buf()
    assert b.frame(host.buf_write(1, [0x01020304])) == [STATUS] * 7
    assert b.frame(host.buf_read(1)) == [STATUS] * 4 + [1, 2, 3, 4]
    assert b.frame(host.buf_read(1), bits=8 * 5 + 1) == [STATUS] * 4 + [1, 2]     # the second byte was started
    assert b.frame(host.status()) == [STATUS] * 2


def test_b8_a_reset_leaves_every_word_unknown():
    b = Buf(512)
    b.frame(host.buf_write(0, [7] * 512))
    b.reset()
    assert b.frame(host.buf_read(0, 2)) == [STATUS] * 4 + [UNKNOWN] * 8
    b.frame(host.buf_write(1, [9]))
    assert b.frame(host.buf_read(0, 2)) == [STATUS] * 4 + [UNKNOWN] * 4 + [0, 0, 0, 9]


def test_b10_without_buf_the_commands_are_unknown():
    b = Buf(0)
    assert b.frame(host.buf_write(0, [1])) == [STATUS] * 7
    assert b.frame(host.buf_read(0, 2)) == [STATUS] * 12
