# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""PS/2: the chip is a keyboard that sends random bytes, and the bench is the PC at the other end of the cable.

ps2      32 frames, recorded for the judge
cut_off  not recorded: the PC stops the chip before, in and after a frame, as the specification lets it
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ValueChange
from cocotb.utils import get_sim_time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

PROGRAM = asm.assemble_file(HERE / "ps2.pio")[0]
CLK, DATA = 0, 1                         # uio[0] and uio[1]: an open-drain wire needs a pin that can let go
US = 10                                  # clock cycles in a microsecond: 10 MHz, because PS/2 is slow and 40 MHz
CLOCK_HZ = US * 1_000_000                # takes four times as long to simulate. There the divider is 200, not 50
FRAMES = 32


class PC:
    """The PC's end. It reads DATA each time the chip makes CLK fall, and checks every frame and its times (in
    microseconds, against IBM's figure 6). It can pull both lines low; the pull-ups are the bench's.

    With `busy` it also does what a PC does after each byte, steps 5 and 7 of IBM's sequence: it holds CLK low for
    so many microseconds, until it has dealt with the byte. The chip must wait."""

    def __init__(self, dut):
        self.dut = dut
        self.received, self.bits = [], []
        self.pulses = 0                                     # whole clock pulses since the PC last touched a line
        self.pulling = False
        self.busy = 0

    def pull(self, clk=0, data=0):
        self.pulling, self.bits, self.pulses = bool(clk or data), [], 0
        self.dut.dev_oe.value = clk << CLK | data << DATA   # dev_out stays 0: low, or let go

    async def deal_with_byte(self):
        await ClockCycles(self.dut.clk, 5 * US)             # T5: at most 50 us after clock 11, which fell 40 us ago
        self.pull(clk=1)
        await ClockCycles(self.dut.clk, self.busy * US)
        self.pull()

    async def run(self):
        clk, data = 1, 1
        rose = changed = float("-inf")
        fell = None                                         # when the chip pulled CLK low, while it does
        while True:
            await ValueChange(self.dut.uio)
            await FallingEdge(self.dut.clk)                 # by now the wires have settled
            now, wires = get_sim_time("us"), int(self.dut.uio.value)
            was_clk, was_data, clk, data = clk, data, wires >> CLK & 1, wires >> DATA & 1
            if data != was_data:
                assert self.pulling or clk and now - rose >= 5, "T2: DATA changes too soon after CLK rises"
                changed = now
            if clk and not was_clk:
                if fell is not None:
                    assert 30 <= now - fell <= 50, "T3: CLK low"
                    self.pulses += 1
                    if self.busy and self.pulses == 11:
                        cocotb.start_soon(self.deal_with_byte())
                rose, fell = now, None
            if was_clk and not clk and not self.pulling:
                fell = now
                assert now - changed >= 5 and (changed < rose or now - changed <= 25), "T1: DATA, then CLK falls"
                if self.bits:
                    assert 30 <= now - rose <= 50, "T4: CLK high"
                else:
                    assert now - rose >= 50, "T5: the PC had no time to stop this frame"
                self.bits.append(data)
                if len(self.bits) == 11:
                    begin, *byte, parity, stop = self.bits
                    assert (begin, stop) == (0, 1) and (sum(byte) + parity) % 2 == 1, self.bits
                    self.received.append(sum(b << k for k, b in enumerate(byte)))
                    self.bits = []


async def plug_in(dut):
    """Reset the chip, load and start the program, and connect the PC."""
    h, pc = await start(dut, clk_ns=1000 // US), PC(dut)    # so simulated time is real time
    cocotb.start_soon(pc.run())
    await h.load(PROGRAM, clkdiv=5 * US,
                 execctrl=isa.execctrl(jmp_pin=CLK, wrap_top=0),       # its default, 31, would undo the program's .wrap
                 pinctrl=isa.pinctrl(sideset_base=CLK, in_base=CLK, out_base=DATA, out_count=1, set_base=DATA, set_count=1))
    await h.start()
    return h, pc


def said(byte):
    """What the decoder must say about one frame: the 11 bits as they go on the wire, and the byte. The byte
    covers the eight data bits: it begins with the first of them and ends later, so it comes after that one."""
    data = [byte >> k & 1 for k in range(8)]
    parity = 1 - sum(data) % 2
    bits = [("bit", str(b)) for b in (0, *data, parity, 1)]
    return bits[:2] + [("word", f"Data: {byte:02x}")] + bits[2:]


@cocotb.test()
async def ps2(dut):
    data = payload(RANDOMNESS, "ps2", FRAMES)
    h, pc = await plug_in(dut)
    pc.busy = 300                                           # longer than the chip needs to get the next frame ready
    await h.record(100 * US)
    for byte in data:                                       # the host's whole part: a byte when there is room for one
        while (await h.status())["tx_full"] & 1:
            await ClockCycles(dut.clk, 100 * US)
        await h.xfer(host.push8([byte]))
    while len(pc.received) < len(data):
        await ClockCycles(dut.clk, 100 * US)
    await h.stop_recording(500 * US)
    assert bytes(pc.received) == data, "what the PC read"
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "ps2", "wires": {"clk": CLK, "data": DATA}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for byte in data for c, t in said(byte)))


@cocotb.test()
async def cut_off(dut):
    """The PC holds CLK low, and then asks to send something itself: CLK high, DATA low. Up to the 10th clock pulse
    that cuts a frame off: the chip lets go of both lines, and sends the frame again when they are free. After the
    11th the PC has the byte, and the chip must not repeat it."""
    h, pc = await plug_in(dut)
    # After how many pulses the PC cuts in, and the byte. 32h begins with a 0, so then the chip is pulling DATA low
    for pulses, byte in (0, 0x1C), (1, 0x32), (10, 0x21), (11, 0x23):
        pc.received, pc.pulses = [], 0
        if pulses == 0:
            pc.pull(clk=1)
        await h.xfer(host.push8([byte]))
        while pc.pulses < pulses:
            await ClockCycles(dut.clk, US)
        for lines in {"clk": 1}, {"data": 1}:
            pc.pull(**lines)
            await ClockCycles(dut.clk, 100 * US)            # the chip may take so long to notice
            for _ in range(200):
                assert int(dut.uio_oe.value) == 0, "the chip has not let go of both lines"
                await ClockCycles(dut.clk, US)
        assert len(pc.received) == (pulses == 11)
        pc.pull()
        await ClockCycles(dut.clk, 1500 * US)               # time for the frame, and to begin one too many
        assert (pc.received, pc.pulses) == ([byte], 0 if pulses == 11 else 11), (pulses, pc.received, pc.pulses)
