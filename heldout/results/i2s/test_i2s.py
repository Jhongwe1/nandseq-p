# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip as an I2S controller and transmitter: 64 words of 32 random bits, left and right in turn, at the
data rate that the specification (NXP UM11732) takes for its own example, 2.5 MHz."""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

I2S = asm.assemble_file(HERE / "i2s.pio")[0]
CLOCK_HZ = 40_000_000
CLKDIV = 8                                              # a bit is 2 ticks: 16 clock cycles, 400 ns
SD, SCK, WS = 8, 9, 10                                  # uo_out[0], uo_out[1], uo_out[2]
WORDS, BITS = 64, 32
CHANNELS = (("left", "Left channel"), ("right", "Right channel"))               # WS = 0, WS = 1


class Receiver:
    """The other device, an I2S receiver. It only listens, like the one in Figure 6 of the specification: it
    reads SD and WS when SCK rises. Where WS changes, the bit it reads is the last one of a word, and it takes
    that word over with the next clock. It also times the wires, in clock cycles."""

    def __init__(self, dut):
        self.dut = dut
        self.words = []                                 # (WS, number of bits, value), if it saw the word's start
        self.clocks = 0
        self.high, self.low = set(), set()              # how long SCK was high, and low between two clocks
        self.delay = set()                              # from a rising SCK to a change of SD or WS

    def pins(self):
        levels = int(self.dut.uo_out.value) << 8
        return levels >> SCK & 1, (levels >> WS & 1, levels >> SD & 1)

    async def run(self, count):
        """Listen until `count` words are complete."""
        channel, started, bits, value, ended = None, False, 0, 0, None
        rose = fell = None
        now, (sck, data) = 0, self.pins()
        while len(self.words) < count:
            await FallingEdge(self.dut.clk)
            now, sck_was, data_was = now + 1, sck, data
            sck, data = self.pins()
            if data != data_was and rose is not None:
                self.delay.add(now - rose)
            if sck_was and not sck and rose is not None:
                fell = now
                self.high.add(now - rose)
            if sck and not sck_was:
                if fell is not None:
                    self.low.add(now - fell)
                rose, self.clocks = now, self.clocks + 1
                if ended:
                    self.words.append(ended)
                    ended = None
                ws, sd = data
                bits, value = bits + 1, value << 1 | sd
                if ws != channel:
                    if started:
                        ended = channel, bits, value
                    started = channel is not None       # the first clock of all shows a level, not a change
                    channel, bits, value = ws, 0, 0


async def begin(dut):
    """The chip with the program on lane 0, which rests until the first word comes, and a receiver."""
    h = await start(dut)
    await h.load(I2S, clkdiv=CLKDIV, pinctrl=isa.pinctrl(set_count=0, out_count=1, out_base=SD, sideset_base=SCK))
    await h.start()
    return h, Receiver(dut)


def random_words(count):
    data = payload(RANDOMNESS, "i2s", 4 * count)
    return [int.from_bytes(data[i:i + 4], "big") for i in range(0, len(data), 4)]


async def feed(h, words):
    """Push the words, four in one SPI frame. That frame takes longer to come in than the lane takes for three
    words, so there is room for all four once the FIFO is not full."""
    for i in range(0, len(words), 4):
        while (await h.status())["tx_full"] & 1:
            pass
        await h.push32(words[i:i + 4])


@cocotb.test(timeout_time=5, timeout_unit="ms")
async def i2s(dut):
    """The recording for the judge."""
    words = random_words(WORDS)
    h, receiver = await begin(dut)
    listening = cocotb.start_soon(receiver.run(WORDS))
    await h.record()
    await feed(h, words)
    await listening
    await h.stop_recording()

    # the receiver heard the words, and nothing was lost on the way into the chip
    assert receiver.words == [(i % 2, BITS, word) for i, word in enumerate(words)]
    assert await h.read_reg(isa.REG_FDEBUG) == 1 << 24, "TXSTALL only, from the rest before the first word"
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    # SCK ran without a pause: a clock with WS = 1, one where WS falls, one a bit, and one to take over the last word
    assert receiver.clocks == 2 + WORDS * BITS + 1
    assert receiver.high == receiver.low == receiver.delay == {CLKDIV}, (receiver.high, receiver.low, receiver.delay)
    # Table 1 of the specification, a controller that transmits at 2.5 MHz, in ns
    half = CLKDIV * 1_000_000_000 // CLOCK_HZ
    assert 360 <= 2 * half <= 440 and half >= 160, "clock period T, clock HIGH tHC, clock LOW tLC"
    assert 100 <= half <= 300, "hold time thtr and delay tdtr of SD and WS, both from the rising SCK"
    dut._log.info(f"{receiver.clocks} clocks of {2 * half} ns without a pause; SD and WS change {half} ns after SCK rises")

    (OUT / "plan.json").write_text(json.dumps({"decoder": "i2s", "wires": {"sck": SCK, "ws": WS, "sd": SD},
                                               "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    expected = [(*CHANNELS[i % 2], word) for i, word in enumerate(words)]
    (OUT / "expected.txt").write_text("".join(f"{kind}\t{name}: {word:08x}\n" for kind, name, word in expected))


@cocotb.test(timeout_time=5, timeout_unit="ms")
async def late_host(dut):
    """Not recorded: a host that lets the chip run dry after every pair of words. SCK goes on, and the receiver
    hears zeros in between, one left word and one right word, so that no channel gets the other one's words."""
    words = random_words(8)
    h, receiver = await begin(dut)
    listening = cocotb.start_soon(receiver.run(8 + 2 * 3))
    for i in range(0, 8, 2):
        await h.push32(words[i:i + 2])
        await ClockCycles(dut.clk, 2000 + 77 * i)
    await listening
    heard = [(ws, value) for ws, _, value in receiver.words]
    assert heard == [(k % 2, value) for i in range(0, 8, 2) for k, value in enumerate([*words[i:i + 2], 0, 0])][:-2]
    assert receiver.high == receiver.low == {CLKDIV}, (receiver.high, receiver.low)
