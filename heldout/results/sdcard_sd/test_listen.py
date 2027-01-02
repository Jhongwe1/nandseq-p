# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip hears the recorded wires, and hands the host the commands that it once sent.

Two lanes run listen.pio at the same time. Lane 0 hears the recording that the judge saw. Lane 1 hears a copy with
one bit inverted, and must report exactly that difference.
"""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_sdcard_sd import CHIP_HZ, CLK, CMD, MESSAGES, SD_HZ, conversation

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
PINS = 19, 21                                       # of lane 0 and lane 1: CMD, and CLK on the next pin


@cocotb.test()
async def listen(dut):
    sent = [int(command[2:47], 2) for command, *_ in conversation(payload(RANDOMNESS, "sdcard_sd", 1 << 16), MESSAGES)]
    good = read_samples(OUT.parent / "samples.bin")
    bad, clock = good[:], CHIP_HZ // SD_HZ          # samples in one clock of the SD bus
    begin = next(i for i, sample in enumerate(good) if not sample >> CMD & 1)
    for i in range(begin + 46 * clock, begin + 47 * clock):     # the last bit of the first command's CRC7
        bad[i] ^= 1 << CMD

    h = await start(dut)
    for lane, pin in enumerate(PINS):
        await h.load(PROGRAM, lane, execctrl=isa.execctrl(jmp_pin=pin, wrap_top=0, wrap_bottom=0),
                     pinctrl=isa.pinctrl(set_count=0, in_base=pin))
    await h.start(0b11)
    playing = [cocotb.start_soon(replay(dut, h, samples, {CMD: pin, CLK: pin + 1}))
               for samples, pin in zip((good, bad), PINS)]
    heard = [], []
    over = False
    while not over:
        over = all(task.done() for task in playing)
        level = await h.read_reg(isa.REG_FLEVEL)
        for lane in 0, 1:
            if level >> 8 * lane + 4 & 15 >= 2:     # both words of a command
                high, low = await h.pop(2, lane)
                heard[lane].append(high << 32 | low)
                over = False
    assert heard[0] == sent
    assert heard[1] == [sent[0] ^ 1, *sent[1:]]
