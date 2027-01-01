# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The FPGA board (fpga/top.v) from its USB serial port to a NAND: what a person with the board does, in simulation."""
import random
import re
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw"), str(ROOT / "test")]
from build import LANES  # noqa: E402
from nand_model import RB_BIT, NandOnChip  # noqa: E402
from nandseq import asm, host, isa, onfi, powercut  # noqa: E402
from test_dp import DELAYS, ROWS  # noqa: E402
from test_onfi import ONFI  # noqa: E402

BIT = 250                                      # ns: 4 Mbaud here, 115200 on the board
NO_LANE = f"{0xF & ~((1 << LANES) - 1):02x}"     # the status byte: a lane that is not there reads as full
SELF_TEST = [2 * NO_LANE + "00000400", 23 * NO_LANE, 6 * NO_LANE, 4 * NO_LANE + "0000000a"]


class Usb:
    """The other end of the serial port."""

    def __init__(self, dut):
        self.dut, self.bit, self.text = dut, BIT, ""
        cocotb.start_soon(self._listen())

    async def _listen(self):
        while True:
            await FallingEdge(self.dut.usb_tx)
            if self.dut.board.lent.value:
                continue
            await Timer(self.bit * 3 // 2, unit="ns")
            value = 0
            for k in range(8):
                value |= int(self.dut.usb_tx.value) << k
                await Timer(self.bit, unit="ns")
            assert self.dut.usb_tx.value == 1, "stop bit"
            self.text += chr(value)

    async def send(self, text):
        for ch in text.encode():
            for level in [0, *((ch >> k) & 1 for k in range(8)), 1]:
                self.dut.usb_rx.value = level
                await Timer(self.bit, unit="ns")

    async def frame(self, data):
        """One frame of the SPI port. Returns what MISO said."""
        start = len(self.text)
        await self.send(data.hex() + "\n")
        while "\n" not in self.text[start:]:
            await Timer(self.bit, unit="ns")
        return bytes.fromhex(self.text[start:].strip())

    async def reg(self, index):
        return host.words_from_reply(await self.frame(host.read_regs(index)), 2)[0]


async def power_on(dut):
    dut.usb_rx.value, dut.rb_n.value, dut.uio_in.value, dut.rst_n.value = 1, 1, 0, 0
    dut.their_cs_n.value, dut.their_sck.value, dut.their_mosi.value, dut.flash_do.value = 1, 0, 0, 0
    cocotb.start_soon(Clock(dut.clk, 25, unit="ns").start())
    usb = Usb(dut)
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await with_timeout(RisingEdge(dut.board.test_done), 2, "ms")
    await Timer(1, unit="us")
    return usb


def image_of_info_md():
    """The frames of "An image" in docs/info.md."""
    part = (ROOT / "docs/info.md").read_text().split("### An image", 1)[1].split("\n## ", 1)[0]
    return [f.replace(" ", "") for f in re.findall(r"^\d\. [^`]*`((?:[0-9a-f]{2} )+[0-9a-f]{2})`", part, re.M)]


@cocotb.test()
async def test_the_board_tests_itself(dut):
    """Nothing connected and nobody typing: the LED comes on, both sockets stay off. What it types is what docs/info.md says."""
    typed = "".join(re.findall(r'"((?:[0-9a-f]|\\n)+)"', (ROOT / "fpga/self_test.v").read_text().split("TEXT =", 1)[1].split("};", 1)[0]))
    assert typed.split("\\n")[1:-1] == image_of_info_md()
    usb = await power_on(dut)
    assert usb.text.split() == SELF_TEST
    assert dut.led.value[0] == 1 and dut.nand_on.value == 0 and dut.eight_on.value == 0
    assert dut.uo_out.value[5:0] == 0 and dut.uio_oe.value == 0
    assert await usb.reg(isa.REG_ID) == 0x4E530200


@cocotb.test()
async def test_text(dut):
    """What the text port takes and what it leaves alone: blanks, capitals, comments, half a byte, a character at the wrong rate."""
    usb = await power_on(dut)
    usb.text = ""
    await usb.send("# 07 80: nothing in here counts\n\r\n  07 80 00 00 00 00   # the ID\r\n0")
    await usb.send("\n07B0 0000\t0000\n")
    await Timer(30, unit="us")
    assert usb.text.split() == [2 * NO_LANE + "4e530200", 2 * NO_LANE + "00000400"], usb.text
    # 5 Mbaud characters while the board listens at 4: at worst a frame that nobody meant, never one that stays open
    await usb.send("X")
    usb.bit = 200
    assert await usb.reg(isa.REG_ID) == 0x4E530200
    await usb.send("N")
    await Timer(1, unit="us")
    assert (dut.nand_on.value, dut.eight_on.value) == (1, 0)
    await usb.send("S")
    await Timer(1, unit="us")
    assert (dut.nand_on.value, dut.eight_on.value) == (0, 1)
    await usb.send("IO")
    await Timer(1, unit="us")
    assert (dut.nand_on.value, dut.eight_on.value) == (0, 0)


@cocotb.test()
async def test_the_chip_borrows_the_wires(dut):
    """After U the chip has the two wires of the serial port for 8,000 clock cycles here: it hears on ui_in[3] what the computer sends, and what it says on uo_out[0] goes
    to the computer. The text port hears nothing of that, and says nothing. Then it has its wires again."""
    usb = await power_on(dut)
    echo = asm.assemble_one(".program echo\n.pio_version 1\n.wrap_target\n mov pins, ~pins\n.wrap\n")
    for frame in host.load_frames(echo, 0, pinctrl=isa.pinctrl(out_count=1, out_base=8, in_base=19, set_count=0)):
        await usb.frame(frame)
    await usb.frame(host.write_regs(isa.REG_CTRL, isa.ctrl(enable=1)))
    assert dut.usb_tx.value == 1 and dut.board.uo.value[0] == 1                 # it hears 0 where nobody has the pins, and says the opposite
    lent, r = [], random.Random(5)

    async def watch():
        for edge in (RisingEdge, FallingEdge):
            await edge(dut.board.lent)
            lent.append(get_sim_time("ns"))
    watching = cocotb.start_soon(watch())
    await usb.send("U")
    await Timer(1, unit="us")
    for level in [0, 1, *(r.getrandbits(1) for _ in range(300))]:
        dut.usb_rx.value = level
        await Timer(r.choice([250, 300, 475]), unit="ns")                       # the chip needs a few cycles until it has heard it
        assert dut.usb_tx.value == 1 - level
    dut.usb_rx.value = 1
    await Timer(1, unit="us")
    for level in [0, *((ord("N") >> k) & 1 for k in range(8)), 1]:              # a letter, but not for the text port
        dut.usb_rx.value = level
        await Timer(usb.bit, unit="ns")
    await with_timeout(watching, 200, "us")
    assert lent[1] - lent[0] == 8000 * 25
    await Timer(5, unit="us")                                                   # our listener has taken the chip's levels for characters
    usb.text = ""
    assert dut.nand_on.value == 0 and dut.usb_tx.value == 1
    assert await usb.reg(isa.REG_ID) == 0x4E530200


async def their_frame(dut, data, half):
    """Another controller sends `data`, SPI mode 0, on a clock that is not ours: `half` ns up, `half` ns down."""
    dut.their_cs_n.value = 0
    await Timer(half, unit="ns")
    for byte in data:
        for k in reversed(range(8)):
            dut.their_mosi.value = byte >> k & 1
            await Timer(half, unit="ns")
            dut.their_sck.value = 1
            await Timer(half, unit="ns")
            dut.their_sck.value = 0
    await Timer(half, unit="ns")
    dut.their_cs_n.value = 1


@cocotb.test()
async def test_another_controller(dut):
    """A computer uses the SPI flash and the chip listens. It cannot disturb the bus, whatever its program does, and when the power
    goes, the computer's signals go on the same clock edge: none of them can feed the flash."""
    usb = await power_on(dut)
    bus = lambda: (int(dut.eight_1.value), int(dut.eight_6.value), int(dut.eight_5.value))      # noqa: E731 - CS#, CLK, DI
    assert dut.other_oe_n.value == 1 and bus() == (0, 0, 0)
    for letter, on in [("N", 0), ("S", 1), ("I", 1), ("O", 0)]:
        await usb.send(letter)
        await Timer(1, unit="us")
        assert (dut.other_oe_n.value, dut.eight_on.value) == (1, on), letter
        assert bus() == (on, on, on), "CS# is high with its supply: an SPI flash next to an EEPROM is not selected"

    await usb.send("L")
    drive = asm.assemble_one(".program d\n.pio_version 1\n mov pindirs, ~null\n").words[0]       # and all of them low
    await usb.frame(host.write_regs(isa.reg_sm(0, isa.SM_PINCTRL), isa.pinctrl(out_count=8, set_count=0, in_base=0, out_base=0)))
    await usb.frame(host.force(drive))
    assert dut.board.oe.value == 0xFF and (dut.nand_on.value, dut.eight_on.value, dut.other_oe_n.value) == (0, 1, 0)
    for level in range(8):
        dut.their_cs_n.value, dut.their_sck.value, dut.their_mosi.value = level >> 2, level >> 1 & 1, level & 1
        dut.flash_do.value = level & 1
        await Timer(30, unit="ns")
        cs_n, sck, di = level >> 2, level >> 1 & 1, level & 1
        assert bus() == (cs_n, sck, di) and dut.eight_2.value == di
        assert int(dut.board["in"].value) & 0x1F == cs_n << 4 | sck << 3 | di << 2 | di << 1 | cs_n     # CS# at both of its places
    await usb.send("S")
    await Timer(1, unit="us")
    assert dut.other_oe_n.value == 1 and bus() == (0, 0, 0), "the chip has the bus, and the buffer is off"
    for pin, low in [(0, 0), (4, 0), (1, 2), (3, 1)]:                       # one pin of the chip driven low, and which wire that is
        for word in asm.assemble_one(f".program low\n.pio_version 1\n set x, {1 << pin}\n mov pindirs, x\n").words:
            await usb.frame(host.force(word))
        assert [k for k, level in enumerate(bus()) if not level] == [low], pin
    dut.their_sck.value, dut.their_mosi.value = 0, 0
    await usb.send("RL")
    await Timer(5, unit="us")
    assert dut.board.oe.value == 0 and bus() == (1, 0, 0)

    delay, width, erase = 200, 400, bytes([0xD8, 0, 1, 0x40])
    for half in (61, 113, 127, 250):
        await usb.frame(host.write_regs(isa.REG_MATCH_CTRL, 0))
        await usb.frame(host.write_regs(isa.REG_IRQ, 1 << 7))
        await usb.frame(host.write_regs(isa.REG_TRIG_DELAY, delay, width))
        await usb.frame(host.write_regs(isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=7, pin=powercut.CUT)))
        await usb.frame(host.write_regs(isa.REG_MATCH_CTRL, isa.match_ctrl(flag=7, strobe=0, mask=0)))    # CS# goes high
        await their_frame(dut, erase, half)
        begin = get_sim_time("ns")
        await with_timeout(FallingEdge(dut.eight_on), 20, "us")
        waited = get_sim_time("ns") - begin
        assert (delay + 4) * 25 <= waited <= (delay + 5) * 25, waited
        await Timer(1, unit="ps")
        assert dut.other_oe_n.value == 1 and bus() == (0, 0, 0) and dut.their_cs_n.value == 1
        await with_timeout(RisingEdge(dut.eight_on), 20, "us")
        assert get_sim_time("ns") - begin - waited == width * 25
        await Timer(1, unit="ps")
        assert dut.other_oe_n.value == 0 and bus() == (1, 0, 0)


@cocotb.test()
async def test_power_cut_experiment(dut):
    """The image of test/test_dp.py through the serial port: three pages are programmed, and the power of each goes some clock cycles after the command. What the chip has counted in
    its memory is what the NAND has in its cells."""
    usb = await power_on(dut)
    nand = onfi.Nand()
    data = random.Random(7).randbytes(nand.geo.page_size)
    NandOnChip(dut, nand, lambda bit, level: setattr(dut.rb_n, "value", level) if bit == RB_BIT else None).start()
    await usb.send("N\nX")
    usb.bit = 200
    await Timer(60, unit="us")                                   # the NAND's supply comes up
    img = powercut.image(ONFI, nand.geo, data, ROWS, DELAYS, power_up=nand.busy.tPOR // 25 + 40)
    await usb.frame(host.buf_write(0, img.build()))
    await usb.frame(host.write_regs(isa.REG_SCRIPT_CTRL, isa.SCRIPT_GO))
    while await usb.reg(isa.REG_SCRIPT_CTRL) & isa.SCRIPT_RUN:
        pass
    out = host.words_from_reply(await usb.frame(host.buf_read(img.address("results"), powercut.RESULTS * len(ROWS))), 4)
    assert nand.violations == [], [(v.t, v.name, v.detail) for v in nand.violations]
    cuts = nand.cuts[1:]                                         # the first one is from before the N: the socket was off
    assert len(cuts) == len(DELAYS)
    for r, cut in enumerate(cuts):
        assert out[powercut.RESULTS * r] == powercut.expected_counts(nand.mem[(cut.block, cut.page)], data)
        dut._log.info(f"cut {DELAYS[r]} cycles after 10h: {out[powercut.RESULTS * r] & 0xFFFF} bits not yet programmed")
