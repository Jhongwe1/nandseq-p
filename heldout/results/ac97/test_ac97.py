# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""AC'97: the chip is the controller, and this test plays the host and the codec.

A message is one output frame, from the controller to the codec. Numbers in brackets are sections of the
"AC '97 Component Specification", revision 2.3. BIT_CLK runs at a tenth of its real 12.288 MHz (notes.md).
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, isa  # noqa: E402

MESSAGES = 24
CLOCK_HZ = 39_321_600
BIT = 32                                                    # clock cycles per BIT_CLK: 1.2288 MHz
RESET, GATE, SYNC, SDATA_OUT, BIT_CLK, SDATA_IN = 8, 9, 10, 11, 12, 20
WIRE, FRAME, COMMAND, READY = range(4)                      # the lanes, in the order of ac97.pio
CONFIG = {                                                  # load() ORs execctrl into the program's wrap: wrap_top=0
    "wire": dict(clkdiv=BIT // 16, execctrl=isa.execctrl(jmp_pin=GATE, wrap_top=0), entry="start",
                 shiftctrl=isa.shiftctrl(out_shiftdir=0, autopull=1),
                 pinctrl=isa.pinctrl(sideset_base=BIT_CLK, set_count=0, out_count=1, out_base=SDATA_OUT)),
    "frame": dict(clkdiv=BIT // 2, entry="start",
                  pinctrl=isa.pinctrl(set_count=2, set_base=GATE, out_count=1, out_base=GATE, in_base=SDATA_OUT)),
    "command": dict(clkdiv=BIT // 2, execctrl=isa.execctrl(jmp_pin=SDATA_OUT, wrap_top=0), entry="start",
                    pinctrl=isa.pinctrl(set_count=2, set_base=RESET, out_count=1, out_base=GATE, in_base=SDATA_OUT)),
    "ready": dict(clkdiv=BIT // 2, shiftctrl=isa.shiftctrl(in_shiftdir=0, autopush=1, push_thresh=16),
                  pinctrl=isa.pinctrl(set_count=0, in_base=SDATA_IN)),
}
SET_X_TO_255 = asm.assemble_one(".program setup\n mov isr, ~null\n in null, 24\n mov x, isr").words


class Draw:
    """Fields from the payload: n bits are the lowest n of the next ceil(n / 8) bytes, big-endian. A value that
    the specification does not allow is dropped, and the next bytes are taken."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def __call__(self, bits, allowed=lambda value: True):
        while True:
            taken = self.data[self.at:self.at + (bits + 7) // 8]
            self.at += len(taken)
            assert self.at < len(self.data), "the payload is too short"
            value = int.from_bytes(taken, "big") & (1 << bits) - 1
            if allowed(value):
                return value


class NoMessage:
    """The output frame that the chip sends by itself."""
    slots, asks = [0] * 13, None


class Message:
    """An output frame (4.3), drawn field by field in the order of the wire. What the specification fixes is not
    drawn: "valid frame" is 1, and what each line below sets without draw()."""

    def __init__(self, draw):
        primary = draw(1)                                   # slot 1 is valid: a command for the primary codec
        writes = draw(1) if primary else 0                  # slot 2 is valid: the command writes (table 11)
        valid = [primary, writes] + [draw(1) for _ in range(3, 13)]
        codec = 0 if primary else draw(2, lambda c: c or any(valid))       # a valid frame holds something valid
        fields = [(1, 1)] + [(v, 1) for v in valid] + [(codec, 2)]
        self.slots = [1 << 15 | sum(v << 15 - slot for slot, v in enumerate(valid, 1)) | codec] + [0] * 12
        self.asks = None                                    # the register that the primary codec must return
        if primary or codec:
            read = 1 - writes if primary else draw(1)       # a secondary codec looks only at this bit (table 12)
            index = draw(7, lambda i: i % 2 == 0)           # odd registers are "reserved for future expansion"
            self.slots[1] = read << 19 | index << 12
            fields += [(read, 1), (index, 7)]
            if not read:                                    # bit 12 of register 26h would stop the link (3.5.1)
                data = draw(16, lambda d: index != 0x26 or not d >> 12 & 1)
                self.slots[2] = data << 4
                fields += [(data, 16)]
            elif primary:
                self.asks = index
        for slot in range(3, 13):
            if valid[slot - 1]:
                self.slots[slot] = draw(20)
                fields += [(self.slots[slot], 20)]
        self.bits = "".join(f"{value:0{bits}b}" for value, bits in fields)          # all that the host sends

    def words(self):
        """For the FIFO. The chip drops what fills up the last word."""
        return [int(self.bits[i:i + 32].ljust(32, "0"), 2) for i in range(0, len(self.bits), 32)]


class InputFrame:
    """What the codec sends in one frame (4.4). Without draw() it is not ready yet (4.4.1)."""

    def __init__(self, draw=None, answers=False):
        self.ready = draw is not None
        self.valid = [slot for slot in (3, 4, 5, 6, 10, 11, 12) if draw and draw(1)]                # 7-9: for vendors
        self.register = draw(16) if answers else 0
        self.samples = {slot: draw(20) for slot in self.valid}

    def slots(self, asked):
        """`asked`: the register that the output frame before asked for, or None."""
        tag = self.ready << 15 | sum(1 << 15 - slot for slot in self.valid)
        status = [0, 0]
        if asked is not None:
            tag, status = tag | 0b11 << 13, [asked << 12, self.register << 4]
        return [tag, *status, *(self.samples.get(slot, 0) for slot in range(3, 13))]


def to_bits(slots):
    return "".join(f"{value:0{20 if n else 16}b}" for n, value in enumerate(slots))


class Codec:
    """The primary codec. BIT_CLK comes from the controller (3.2). It trusts only its pins: it answers the
    command that it heard, and keeps what it heard for the test. It also checks the signals."""

    def __init__(self, dut, host, frames):
        self.dut, self.host, self.frames = dut, host, frames
        self.heard = []                                     # the output frames so far, as strings of bits

    def answer(self):
        """Its bits for the frame that begins."""
        before = self.heard[-2] if len(self.heard) > 1 else "0" * 256
        read = before[:3] == "110" and before[14:17] == "001"          # valid, slot 1 without 2; codec 0, R/W = 1
        return to_bits(self.frames[len(self.heard) - 1].slots(int(before[17:24], 2) if read else None))

    async def run(self):
        pins, bit, begins, answer = 0, None, 0, ""          # bit: where in the frame; None before the first
        age, cycles = 0, 0                                  # clock cycles since BIT_CLK changed; its rising edges
        while True:
            await FallingEdge(self.dut.clk)
            last, pins, age = pins, int(self.dut.uo_out.value) << 8, age + 1
            reset, sync, data, clk = (pins >> wire & 1 for wire in (RESET, SYNC, SDATA_OUT, BIT_CLK))
            moved = {wire for wire in (RESET, SYNC, SDATA_OUT, BIT_CLK) if (pins ^ last) >> wire & 1}
            if RESET in moved:
                assert reset and cycles >= 5, "RESET# rises once, after 5 cycles of BIT_CLK (3.2)"
                assert not sync and not data, "high when RESET# rises: a test mode (8.1)"
            if SYNC in moved or SDATA_OUT in moved:
                assert BIT_CLK in moved and clk, "SYNC and SDATA_OUT change with the rising edge of BIT_CLK (4.2)"
            if BIT_CLK not in moved:
                continue
            assert age == BIT // 2 or cycles < 2, "BIT_CLK is uneven"                  # only its first pulse is shorter
            age, cycles = 0, cycles + clk
            if clk and (begins or bit is not None):         # a rising edge: the next bit
                if begins:
                    self.heard.append("")
                    bit, answer = 0, self.answer()
                else:
                    bit += 1
                self.host.set_ui(SDATA_IN - 16, int(answer[bit]))
            elif not clk and bit is None:                   # a falling edge: the codec looks at SYNC and SDATA_OUT
                begins = sync and reset
            elif not clk:
                assert sync == (bit < 15 or bit == 255), f"SYNC is {sync} in bit {bit} (figure 11)"
                self.heard[-1] += str(data)
                begins = bit == 255


@cocotb.test()
async def ac97(dut):
    draw = Draw(payload(RANDOMNESS, "ac97", 8192))
    # what the two sides send, frame by frame. In frame 0 the codec is not ready, and in frame 1 the host learns
    # that it is. Then come the messages and two empty frames; the recording ends in the tag of the last one.
    outputs, inputs = [NoMessage, NoMessage], [InputFrame(), InputFrame(draw)]
    for n in range(MESSAGES + 2):
        asked = outputs[-1].asks
        outputs.append(Message(draw) if n < MESSAGES else NoMessage)
        inputs.append(InputFrame(draw, asked is not None))
    messages = outputs[2:2 + MESSAGES]

    h = await start(dut)
    offset = 0
    for lane, program in enumerate(asm.assemble_file(Path(__file__).with_name("ac97.pio"))):
        await h.load(program, lane=lane, offset=offset, **CONFIG[program.name])
        offset += len(program.words)
    for instruction in SET_X_TO_255:
        await h.force(instruction, WIRE)
    codec = Codec(dut, h, inputs)
    playing = cocotb.start_soon(codec.run())
    await h.start(0b1111)
    await h.record()

    tag = 0
    while not tag >> 14 & 1:                                # until the codec is ready
        while not (await h.status())["rx_not_empty"] >> READY & 1:
            pass
        tag, = await h.pop(1, READY)
    for message in messages:
        for word in message.words():
            while (await h.status())["tx_full"] >> WIRE & 1:
                pass
            await h.push32([word], WIRE)
    while len(codec.heard) < len(outputs):                  # the chip goes on alone
        await ClockCycles(dut.clk, BIT)
    await h.stop_recording(4 * BIT)
    playing.cancel()

    for n, frame in enumerate(outputs[:-1]):
        assert codec.heard[n] == to_bits(frame.slots), f"in frame {n} the codec heard {codec.heard[n]}"
    assert not await h.read_reg(isa.REG_FDEBUG) & 0x01010000 << WIRE, "lane `wire`'s FIFO ran empty or over"
    wires = {"sync": SYNC, "clk": BIT_CLK, "out": SDATA_OUT, "in": SDATA_IN, "rst": RESET}
    plan = {"decoder": "ac97", "wires": wires, "options": {}, "clock_hz": CLOCK_HZ}
    (OUT / "plan.json").write_text(json.dumps(plan) + "\n")
    with open(OUT / "expected.txt", "w") as f:
        for before, sent, answer in zip([NoMessage, *outputs], outputs[:-1], inputs):
            for n, (out, back) in enumerate(zip(sent.slots, answer.slots(before.asks))):            # at the same time
                digits = 5 if n else 4
                f.write(f"slot-out-raw\t{out:0{digits}x}\nslot-in-raw\t{back:0{digits}x}\n")
    dut._log.info("%d messages, %d bits; the FIFO took %d", MESSAGES, sum(len(m.bits) for m in messages), h.fifo_bits)
