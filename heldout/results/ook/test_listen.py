# SPDX-License-Identifier: Apache-2.0
"""The other direction: listen.pio hears the wire that test_ook.py recorded, and the host gets the same messages.
It must also hear one bit that was inverted in a copy of the recording, so it can't just know the answer."""
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402
import test_ook as sent  # noqa: E402  as a module, so that its own test does not run here

PROGRAM = next(p for p in asm.assemble_file(HERE / "listen.pio") if p.name == "listen")
RX_PIN = 19                     # ui_in[3]


def packed(nibbles):
    return bytes(low | high << 4 for low, high in zip(nibbles[::2], nibbles[1::2]))


def one_bit_inverted(samples, message):
    """The first message of the recording with one bit inverted, and what it says then. The bit is the first one
    after the sensor ID with a 0 behind it: where the copy is joined, that leaves the level in the middle of the
    next bit as it was."""
    bits = sent.on_air(message)
    head = len(sent.PREAMBLE + sent.SYNC)
    k = next(k for k in range(head + 16, len(bits) - 1) if bits[k + 1] == 0)
    on = next(i for i, s in enumerate(samples) if s >> sent.PIN & 1)        # tick 2 of the first bit
    copy = samples[:on + (len(bits) + 8) * sent.BIT]
    at = on - 2 * sent.CLKDIV + k * sent.BIT
    for i in range(at, at + sent.BIT):
        copy[i] ^= 1 << sent.PIN
    data = bytearray(packed(message))
    data[(k - head) // 8] ^= 1 << (k - head) % 8
    return copy, bytes(data)


@cocotb.test()
async def listen(dut):
    fields = sent.Fields(payload(RANDOMNESS, "ook", 1 << 14))
    messages = [sent.pcr800(fields) for _ in range(sent.MESSAGES)]
    samples = read_samples(OUT.parent / "samples.bin")
    bad, said_by_bad = one_bit_inverted(samples, messages[0])

    h = await start(dut)
    await h.load(PROGRAM, clkdiv=sent.CLKDIV // 2,
                 execctrl=isa.execctrl(jmp_pin=RX_PIN, wrap_top=0, wrap_bottom=0),     # the program's own wrap is added
                 shiftctrl=isa.shiftctrl(in_shiftdir=1, autopush=1, push_thresh=8),
                 pinctrl=isa.pinctrl(set_count=0, in_base=RX_PIN))
    await h.start()

    async def hear(recording):
        playing = cocotb.start_soon(replay(dut, h, recording, {sent.PIN: RX_PIN}))
        heard = bytearray()
        while not playing.done() or (await h.status())["rx_not_empty"] & 1:
            if (await h.status())["rx_not_empty"] & 1:
                heard.append((await h.pop(1))[0] >> 24)
        return bytes(heard)

    assert await hear(bad) == said_by_bad
    assert await hear(samples) == b"".join(packed(m) for m in messages)
    assert await h.read_reg(isa.REG_FDEBUG) & 0xF0F == 0, "the RX FIFO ran over, or the host read it empty"
    dut._log.info(f"heard {len(messages)} messages of {len(packed(messages[0]))} bytes, and the inverted bit")
