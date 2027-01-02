# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: a second program hears the wires that test_sda2506.py recorded, and hands the host the
same operations, with their addresses and bytes. From a copy with one bit inverted it must hear another one."""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
from test_sda2506 import CE, CLK, D, ERASE, ERASE_WRITE, READ, WRITE, messages  # noqa: E402

HEAR = {D: 19, CLK: 20, CE: 21}                 # ui_in[3], ui_in[4], ui_in[5]
HOLD = 2        # clock cycles a sample, so a tick is 1.25 us: in a recorded read D follows the clock by 5 us


def as_message(word):
    """(operation, byte, address), as test_sda2506.py has them, from a word of listen.pio."""
    operation, cb, address, byte = word >> 30, word >> 29 & 1, word >> 22 & 0x7F, word >> 14 & 0xFF
    assert cb == (operation != READ) and word & 0x3FFF == 0, hex(word)
    return operation, None if operation == ERASE else byte, address


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def listen(dut):
    sent, _ = messages()
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    for wire in (D, CE):
        h.set_ui(HEAR[wire] - 16, 1)            # the idle bus
    await h.load(asm.assemble_file(Path(__file__).with_name("listen.pio"))[0],
                 execctrl=isa.execctrl(jmp_pin=HEAR[CE], wrap_top=0), shiftctrl=isa.shiftctrl(in_count=1),
                 pinctrl=isa.pinctrl(set_count=0, in_base=HEAR[D]))
    await h.start()

    async def hear(recording):
        playing, heard = cocotb.start_soon(replay(dut, h, recording, HEAR, hold=HOLD)), []
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard += [as_message(word) for word in await h.pop(1)]
        return heard

    assert await hear(samples) == sent
    assert not await h.read_reg(isa.REG_FDEBUG) & 1, "the RX FIFO was full: the lane may have missed something"

    def moves(wire, to):
        """The samples at which a wire goes to a level."""
        return [i for i in range(1, len(samples)) if (samples[i - 1] >> wire & 1, samples[i] >> wire & 1) == (1 - to, to)]

    operation, byte, address = sent[0]
    over = moves(CE, 1)[1 if operation == ERASE_WRITE else 0]
    bad = samples[:over + 10]                   # the first operation alone, with its first bit inverted
    fell = moves(CLK, 0)[0]
    for i in range(fell - 2, fell + 2):
        bad[i] ^= 1 << D
    other = (operation, byte ^ 1, address) if operation in (WRITE, ERASE_WRITE) else (operation, byte, address ^ 1)
    assert await hear(bad) == [other]
