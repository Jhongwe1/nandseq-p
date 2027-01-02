# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""fpga/board.py, the program on the PC, against the board in simulation. Only its serial port is another one."""
import sys

import cocotb
from cocotb.task import bridge, resume
from cocotb.triggers import Timer

from test_board import BIT, LANES, ROOT, power_on

sys.path.insert(0, str(ROOT / "fpga"))
import board as tool  # noqa: E402
from nandseq import host, isa  # noqa: E402

GO = host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO).hex() + "\n"


class Port:
    path = "the simulation"

    def __init__(self, usb):
        self.usb, self.read = usb, len(usb.text)

    @resume
    async def exchange(self, text, lines, seconds=5):
        if text == GO:                                                  # a character takes 80 clock cycles here, and 400 on a board. CS# is low until the end of the line, and a program can see that
            await self.usb.send(text[:-1])
            await Timer(320 * 25, unit="ns")
            text = "\n"
        await self.usb.send(text)
        for _ in range(20_000):
            if self.usb.text.count("\n", self.read) >= lines:
                break
            await Timer(self.usb.bit, unit="ns")
        got, self.read = self.usb.text[self.read:], len(self.usb.text)
        return got

    def rate(self, baud):
        self.usb.bit = {tool.SLOW: BIT, tool.FAST: 200}[baud]            # the bench has other rates (board_tb.v)

    @resume
    async def drop(self):
        await Timer(50, unit="us")                                      # the program has slept, and no time has passed here
        self.read = len(self.usb.text)


class Quick(tool.Board):
    """An image takes 16 ms to get through the port. After the first one they are put into the block RAM directly"""

    def __init__(self, port, dut):
        super().__init__(port)
        self.ram, self.slow = dut.board.chip.dp.g_buf.g_mem.sram.ram.mem, 1

    @resume
    async def put(self, words):
        for k, word in enumerate(words):
            self.ram[k].value = word
        await Timer(1, unit="ns")

    def frame(self, data):
        if data[0] != host.buf_write(0, [0])[0] or self.slow:
            self.slow -= data[0] == host.buf_write(0, [0])[0]
            return super().frame(data)
        self.put([int.from_bytes(data[k:k + 4], "big") for k in range(len(data) - 4 * tool.WORDS, len(data), 4)])
        return data


@cocotb.test()
async def test_random_experiments(dut):
    """Random images on the board and on the model: the same TRACE. And one that is wrong on purpose is found"""
    usb = await power_on(dut)
    kept = [e for e in (tool.experiment(seed, LANES) for seed in range(24)) if e]
    more, wanted, said = [(999, kept[0][1], kept[0][2] ^ 1)], [999], []
    if LANES == 4:                                                      # the programs of other chips are other ones
        seed151, seed68 = tool.experiment(151), tool.experiment(68)
        assert seed151[2] == 0x2241ED59, "the answer of the first borrowed board (acorn.md)"
        more += [seed151, (998, seed151[1], 0xC0F64672), (68, seed68[1], seed68[2] ^ 1)]        # 998: if CS# went high at once. 68 reads the clock, so nobody can say that it is wrong
        wanted += [998]

    def on_the_pc():
        board = Quick(Port(usb), dut)
        board.say("L07")                                                # a flash is in use, and somebody has left a line open
        assert board.tune()
        assert board.read(isa.REG_ID) == tool.ID and board.read(isa.REG_DP_INFO) == tool.WORDS
        assert dut.eight_on.value == 1 and dut.other_oe_n.value == 0, "asking who is there has taken the supply away"
        assert board.begin() == LANES and dut.eight_on.value == 0
        board.faster()
        return tool.compare(board, [*kept, *more], said.append, LANES)
    n, wrong = await bridge(on_the_pc)()
    dut._log.info(f"{n} random experiments; not the TRACE of the model: seeds {wrong}, and these are wrong on purpose")
    assert wrong == wanted and len(kept) > 10, said
    assert sum("reads the clock" in line for line in said) == (LANES == 4), said
