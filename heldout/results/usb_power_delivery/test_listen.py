# SPDX-License-Identifier: Apache-2.0
"""USB Power Delivery, the other direction: the chip hears the recorded CC wire and hands the host every packet on it,
its own messages and the bench's GoodCRCs. And from a copy with one bit inverted it hears just that."""
import cocotb
from test_usb_power_delivery import BIT, CC, HERE, Payload, good_crc, messages, with_crc  # it also finds harness.py
from harness import OUT, RANDOMNESS, payload, read_samples, replay, start
from nandseq import asm, isa

RX = 19                                                 # CC comes in on ui_in[3]
NEW, NEWEST = 9, 8                                      # the pins of pd_rx_bmc
LANES = [  # lane 0 to 3: the program and its settings, as the .pio file gives them
    ("pd_rx_bmc", dict(entry="high", clkdiv=12, execctrl=isa.execctrl(jmp_pin=RX, wrap_top=0),
                       pinctrl=isa.pinctrl(sideset_base=NEWEST, set_count=0))),
    ("pd_rx_shift", dict(pinctrl=isa.pinctrl(in_base=1, out_base=0, out_count=8, set_count=0))),
    ("pd_rx_code", dict(entry="entry", execctrl=isa.execctrl(jmp_pin=7, wrap_top=0), shiftctrl=isa.shiftctrl(in_count=4),
                        pinctrl=isa.pinctrl(in_base=4, out_base=4, out_count=4, set_count=0))),
    ("pd_rx_words", dict(entry="entry", execctrl=isa.execctrl(jmp_pin=7, wrap_top=0),
                         shiftctrl=isa.shiftctrl(autopush=1, push_thresh=16), pinctrl=isa.pinctrl(in_base=3, set_count=0))),
]
SHIFTER, DECODER, WORDS = 1, 2, 3
END_OF_SOP = 0b10001110                                 # 01110001 on the wire, the first bit on pin 0


async def load(h):
    programs = {p.name: p for p in asm.assemble_file(HERE / "listen.pio")}
    offset = 0
    for lane, (name, settings) in enumerate(LANES):
        await h.load(programs[name], lane, offset=offset, **settings)
        offset += len(programs[name].words)
    for lane, name in (SHIFTER, "pd_rx_pins"), (DECODER, "pd_rx_table"):
        for word in programs[name].words:
            await h.force(word, lane)
    await h.write_reg(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=1, strobe=NEW, fall=1, pattern=END_OF_SOP))


async def hear(dut, h, samples):
    """Play a recording, and return the packets that the chip hands over meanwhile."""
    playing = cocotb.start_soon(replay(dut, h, samples, {CC: RX}))
    packets, packet = [], b""
    while not playing.done() or (await h.status())["rx_not_empty"] >> WORDS & 1:
        if (await h.status())["rx_not_empty"] >> WORDS & 1:
            word = (await h.pop(1, WORDS))[0]
            if word == 0xFFFFFFFF:
                packets, packet = packets + [packet], b""
            else:
                packet += (word >> 16).to_bytes(2, "little")
    return packets


def one_bit_inverted(samples, number):
    """A copy of the recording's first two packets with one bit of the first inverted. In BMC a bit is an edge or none in
    its middle, so this turns over all that the chip drives after that place."""
    drives = [s >> 24 + CC & 1 for s in samples[:1200 * BIT]]
    first = drives.index(1)
    last = drives.index(0, first)
    bad = samples[:drives.index(1, last)]
    for k in range(first + number * BIT + BIT // 2, last):
        bad[k] ^= 1 << CC
    return bad


@cocotb.test()
async def listen(dut):
    sent = messages(Payload(payload(RANDOMNESS, "usb_power_delivery", 4096)))
    both = [p for message in sent for p in (message, good_crc(message))]
    samples = read_samples(OUT.parent / "samples.bin")
    h = await start(dut)
    h.set_ui(RX - 16, 1)
    await load(h)
    await h.start(0b1111)
    assert await hear(dut, h, samples) == both

    bad = await hear(dut, h, one_bit_inverted(samples, 64 + 20))            # after preamble and SOP: header, bit 0
    assert bad == [bytes([both[0][0] ^ 1]) + both[0][1:], both[1]]
    assert bad[0] != with_crc(bad[0][:-4]) and bad[1] == with_crc(bad[1][:-4])
