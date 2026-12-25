# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""A chip built without BUF (make BUF_AW=0 COCOTB_TEST_MODULES=test,test_onfi,test_nobuf): rule B10 of
docs/isa.md 14.1. formal/v12.sh proves the stronger statement, that such a chip is v1.2, but for the number in ID."""
import cocotb

from test import ABSENT, start
from build import BUF_WORDS
from test_buf import shift
from nandseq import host, isa


@cocotb.test()
async def test_no_buf(dut):
    """B10: DP_INFO reads 0, and both commands are unknown ones: status on MISO, and nothing happens."""
    h = await start(dut)
    assert BUF_WORDS == 0, "this build has BUF: run test_buf"
    assert await h.read_reg(isa.REG_DP_INFO) == 0
    await h.push32([1, 2, 3, 4], lane=1)                      # lane 1's TX FIFO is full
    status = f"{0b0010 | ABSENT:08b}"
    assert await shift(h, host.buf_write(5, [0x11223344, 0x55667788])) == [status] * 11
    assert await shift(h, host.buf_read(5, 2)) == [status] * 12
    assert await h.read_reg(isa.REG_ID) == isa.ID_VALUE
    assert await h.read_reg(isa.REG_FLEVEL) == 4 << 8, "lane 1's four words are still all there is"
