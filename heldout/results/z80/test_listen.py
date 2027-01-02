# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: the chip listens to the recorded bus, and hands the host what the sending host gave away: of
each machine cycle the kind, A1 and A0, and the byte. The recording plays at a quarter of its speed, because
the host reads slowly. The chip must hear the same message, and not from a copy with one bit inverted.

The lane holds each word until the next thing happens on the bus. So four transfers in a row can give five words, one
more than the FIFO takes, and the lane waits for the host. It can: a pause of 1500 samples or more follows."""
from pathlib import Path

import cocotb

from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa
from test_z80 import WIRES, Cpu

PROGRAM = asm.assemble_file(Path(__file__).with_name("listen.pio"))[0]
PINS = {**{i: i for i in range(8)}, WIRES["rd"]: 19, WIRES["wr"]: 20, WIRES["mreq"]: 21, WIRES["a0"]: 22, WIRES["a1"]: 23}
KINDS = {0b0101: "fetch", 0b0100: "memrd", 0b0010: "memwr", 0b1100: "iord", 0b1010: "iowr"}    # bits 3:0 of a word


@cocotb.test()
async def listen(dut):
    cpu, sent = Cpu(payload(RANDOMNESS, "z80", 1 << 16)), []
    for _ in range((OUT.parent / "expected.txt").read_text().count("instr\t")):
        cpu.instruction()
        sent += cpu.cycles
    cpu.instruction()
    sent.append(cpu.cycles[0])                                  # the fetch that follows the last message
    sent = [(kind, address & 3, value) for kind, address, value in sent]

    samples = read_samples(OUT.parent / "samples.bin")
    bad, i = samples[:], next(i for i, s in enumerate(samples) if not s >> WIRES["rd"] & 1)
    while not bad[i] >> WIRES["rd"] & 1:                        # D0 of the first opcode
        bad[i] ^= 1 << WIRES["d0"]
        i += 1

    h = await start(dut)
    for pin in range(19, 24):
        h.set_ui(pin - 16, 1)
    await h.load(PROGRAM, pinctrl=isa.pinctrl(in_base=19))
    await h.start()

    async def hear(recording):
        playing, heard = cocotb.start_soon(replay(dut, h, recording, PINS, hold=4)), []
        while True:
            over, waiting = playing.done(), await h.read_reg(isa.REG_FLEVEL) >> 4 & 15
            if waiting:
                heard += [(KINDS[w & 15], w >> 4 & 3, w >> 14 & 0xFF) for w in await h.pop(waiting)]
            elif over:
                return heard

    heard = await hear(samples)
    dut._log.info(f"{len(heard)} machine cycles heard, {len(sent)} sent")
    assert heard == sent
    kind, address, value = sent[0]
    assert await hear(bad) == [(kind, address, value ^ 1), *sent[1:]]
