# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the recorded D+ and D-, and the host gets the same packets.

The recording has 12 samples a bit. Each is held for 8 clock cycles, a quarter of USB's speed for a 36 MHz
clock, because the host reads slowly. A copy with one bit inverted on the wires must give another packet.
"""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from test_usb_signalling import DM, DP, PACKETS, Fields, packet  # noqa: E402
from nandseq import asm, isa  # noqa: E402

PROGRAM = asm.assemble_file(HERE / "listen.pio")[0]
HOLD, CLKDIV = 8, 4                             # 12 * 8 clock cycles a bit are 24 ticks of the lane
END = 0xFFFFFFFF
BOTH = 1 << DP | 1 << DM


@cocotb.test()
async def listen(dut):
    fields = Fields(payload(RANDOMNESS, "usb_signalling", 1024))
    packets = [packet(fields) for _ in range(PACKETS)]
    sent = [bytes(sum(bit << i for i, bit in enumerate(bits[k:k + 8])) for k in range(0, len(bits), 8)) for bits in packets]
    samples = read_samples(OUT.parent / "samples.bin")
    first = next(i for i, sample in enumerate(samples) if sample >> DP & 1)       # the first K
    se0 = next(i for i, sample in enumerate(samples) if not sample & BOTH)        # the first end of packet
    bad = samples[:se0 + 600]                                                     # the first packet alone...
    for i in range(first + 8 * 12, first + 9 * 12):                               # ...J and K exchanged in PID bit 0
        bad[i] ^= BOTH

    h = await start(dut, pull=1 << DM)
    await h.write_reg(isa.REG_NSCTRL, 1)                                          # WAIT timeout for lane 0
    await h.load(PROGRAM, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=DP, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=0, in_base=DP))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {DP: DP, DM: DM}, hold=HOLD))
        heard, data = [], bytearray()
        while True:
            if (await h.status())["rx_not_empty"] & 1:
                entry = (await h.pop(1))[0]
                if entry == END:
                    heard.append(bytes(data))
                    data.clear()
                else:
                    data.append(entry >> 24)
            elif playing.done():
                return heard

    assert await hear(samples) == sent
    assert await hear(bad) == [bytes([sent[0][0] ^ 0b11]) + sent[0][1:]]          # one level, two NRZI bits
    assert await h.read_reg(isa.REG_FDEBUG) & 15 == 0, "the RX FIFO was full: the lane had to wait"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
