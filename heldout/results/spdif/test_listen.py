# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: a lane hears the recorded S/PDIF wire at its full speed, and the host gets every subframe."""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
import test_spdif as sender  # noqa: E402

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
EAR = 19                                # ui_in[3]
SUBFRAME = 64 * sender.UI               # samples, and as many clock cycles
PREAMBLE = {"B": 1, "W": 2, "M": 4}     # bits 0-3 of the host's word


def heard(preamble, *fields):
    """What the host must get for a subframe: bit n of the word is time slot n."""
    w = sender.word(*fields)
    return PREAMBLE[preamble] | w << 4 | sender.parity(w) << 31


def everything():
    """The recording, and the words that it holds: the sender's own first subframe, then the messages."""
    return read_samples(OUT.parent / "samples.bin"), [heard("W", 0, 0, 0, 0, 0), *(heard(*m) for m in sender.messages())]


async def hear(dut, samples, count):
    """Play the samples to the lane, one in each clock cycle. Returns the words that the host reads meanwhile."""
    h = await start(dut)
    h.set_ui(EAR - 16, 0)
    await h.load(PROGRAM, execctrl=isa.execctrl(jmp_pin=EAR, wrap_top=0),       # 0: keep the program's wrap
                 pinctrl=isa.pinctrl(set_count=0, in_base=EAR))
    await h.start()
    playing = cocotb.start_soon(replay(dut, h, samples, {sender.WIRE: EAR}))
    while not (await h.status())["rx_not_empty"] & 1:
        pass
    words = await h.pop(count)          # one frame, at SCK = clk / 12: a word in 384 cycles, as fast as they come
    await playing
    assert await h.read_reg(isa.REG_FDEBUG) == 0, "no word was lost, and the host never found the FIFO empty"
    return words


@cocotb.test()
async def listen(dut):
    samples, want = everything()
    assert await hear(dut, samples, len(want)) == want


@cocotb.test()
async def listen_to_a_damaged_copy(dut):
    """The line is inverted from the middle of one bit to the middle of the parity bit. That is still good S/PDIF,
    with these two bits changed, and the host must see just that."""
    samples, want = everything()
    n, slot = 2, 9
    begin = next(i for i, s in enumerate(samples) if s >> sender.WIRE & 1) + n * SUBFRAME
    for i in range(begin + (2 * slot + 1) * sender.UI, begin + (2 * 31 + 1) * sender.UI):
        samples[i] ^= 1 << sender.WIRE
    want[n] ^= 1 << slot | 1 << 31
    assert await hear(dut, samples[:begin + 3 * SUBFRAME], n + 3) == want[:n + 3]
