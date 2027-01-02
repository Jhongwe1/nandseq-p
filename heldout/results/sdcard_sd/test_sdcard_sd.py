# Copyright (c) 2027 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The command line of an SD card in SD mode. The chip is the host and sends commands; the bench is the card.

Each message is one command of 48 bits. The payload fills it, the card's answer, and the time between them.
[4.9] is a section or table of the Physical Layer Simplified Specification, version 3.01, and [M 4-17] a table
of SanDisk's SD Card Product Manual, version 1.9, which has the timing that the simplified specification omits.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, host, isa

PROGRAM = asm.assemble_file(Path(__file__).with_name("sdcard_sd.pio"))[0]
CMD, CLK = 0, 8                                     # lane pins: uio[0], uo_out[0]
SD_HZ = 400_000                                     # the most that a card takes before it has an address [M 3-7]
CHIP_HZ = 8_000_000                                 # divider 5; at 40 MHz it would be 25, five times the simulation
MESSAGES = 64

# A field is (bits, allowed): None if the specification leaves it open, a number if it fixes it, and a range
# or a set if it allows only those values. Reserved bits are 0; stuff bits are open.
OPEN = [(32, None)]                                 # an address, a length, a count, or stuff bits
ZERO = [(32, 0)]
RCA = [(16, None), (16, None)]                      # the card's address, stuff bits
VOLTAGES = [(9, None), (15, 0)]                     # 2.7 to 3.6 V in steps of 0.1 V, reserved [5-1]


def r1(flags, app=0):
    """Answer R1, the card status [4-36]. `flags`: the bits that the command may set [4-37], without the card's
    state (bits 12:9) and without bit 5, `app`: an application command is expected, or was this one."""
    def flag(bit):
        return 1, None if flags >> bit & 1 else 0
    return "R1", [*map(flag, range(31, 12, -1)), (4, range(9)), flag(8), (2, 0), (1, app), (5, 0)]


ASCII, DIGIT = (8, range(0x20, 0x7F)), (4, range(10))
CID = "R2", [(8, None), *2 * [ASCII], *5 * [ASCII], DIGIT, DIGIT, (32, None), (4, 0), (8, None), (4, range(1, 13))]
CSD = "R2", [(2, 1), (6, 0), (8, 0x0E), (8, 0), (8, {0x32, 0x5A, 0x0B, 0x2B}), (2, 1), (1, None), (9, 0b110110101),
             (4, 9), (3, 0), (1, None), (6, 0), (22, range(0xFFFF, 1 << 22)), (1, 0), (1, 1), (7, 0x7F), (7, 0),
             (3, 0), (3, 2), (4, 9), (7, 0), *3 * [(1, None)], (4, 0)]         # version 2.0, an SDXC card's [5-16]

COMMANDS = {                                        # index: name, argument, answer [4-19 to 4-28]
    0: ("GO_IDLE_STATE", OPEN, None),
    2: ("ALL_SEND_CID", OPEN, CID),
    3: ("SEND_RELATIVE_ADDR", OPEN, ("R6", [(16, range(1, 1 << 16)), *3 * [(1, None)], (4, range(9)), (9, 0)])),
    4: ("SET_DSR", RCA, None),
    6: ("SWITCH_FUNC", [(1, None), (7, 0), *2 * [(4, {0, 15})], *4 * [(4, None)]], r1(0x82F80000)),
    7: ("SELECT/DESELECT_CARD", RCA, r1(0x0FF9E100)),
    8: ("SEND_IF_COND", [(20, 0), (4, 1), (8, None)], ("R7", None)),           # R7 repeats the argument
    9: ("SEND_CSD", RCA, CSD),
    10: ("SEND_CID", RCA, CID),
    11: ("VOLTAGE_SWITCH", ZERO, r1(0x02C80000)),
    12: ("STOP_TRANSMISSION", OPEN, r1(0xC6F84000)),
    13: ("SEND_STATUS", RCA, r1(0xCFF9C100)),
    15: ("GO_INACTIVE_STATE", [(16, None), (16, 0)], None),
    16: ("SET_BLOCKLEN", OPEN, r1(0x2FF9E000)),
    17: ("READ_SINGLE_BLOCK", OPEN, r1(0xCFF9E000)),
    18: ("READ_MULTIPLE_BLOCK", OPEN, r1(0xCFF9E000)),
    19: ("SEND_TUNING_BLOCK", ZERO, r1(0xCFF9E000)),
    20: ("SPEED_CLASS_CONTROL", [(4, {0, 1, 4}), (28, 0)], r1(0xEFF9E100)),    # values: version 9.10, figure 4-53
    23: ("SET_BLOCK_COUNT", OPEN, r1(0xEFF9E000)),
    24: ("WRITE_BLOCK", OPEN, r1(0xEFF9E100)),
    25: ("WRITE_MULTIPLE_BLOCK", OPEN, r1(0xEFF9E100)),
    27: ("PROGRAM_CSD", OPEN, r1(0x0FF9E000)),
    28: ("SET_WRITE_PROT", OPEN, r1(0x8FF9E000)),
    29: ("CLR_WRITE_PROT", OPEN, r1(0x8FF9E000)),
    30: ("SEND_WRITE_PROT", OPEN, r1(0x8FF9E000)),
    32: ("ERASE_WR_BLK_START", OPEN, r1(0x9FF9E000)),
    33: ("ERASE_WR_BLK_END", OPEN, r1(0x9FF9E000)),
    38: ("ERASE", OPEN, r1(0x1FF9E000)),
    42: ("LOCK_UNLOCK", ZERO, r1(0x0FF9E000)),
    55: ("APP_CMD", RCA, r1(0x0FF9E000, app=1)),
    56: ("GEN_CMD", [(31, None), (1, None)], r1(0x0FF9E100, app=None)),
}
APP_COMMANDS = {                                    # the same for the command after CMD55 [4-27]
    6: ("SET_BUS_WIDTH", [(30, None), (2, {0, 2})], r1(0x8FF9E000, app=1)),
    13: ("SD_STATUS", OPEN, r1(0x0FF9E000, app=1)),
    22: ("SEND_NUM_WR_BLOCKS", OPEN, r1(0x0FF9E000, app=1)),
    23: ("SET_WR_BLK_ERASE_COUNT", [(9, None), (23, None)], r1(0x0FF9E000, app=1)),
    41: ("SD_SEND_OP_COND", [(1, 0), (1, None), (1, 0), (1, None), (3, 0), (1, None), *VOLTAGES],
         ("R3", [(1, None), (1, None), (5, 0), (1, None), *VOLTAGES])),
    42: ("SET_CLR_CARD_DETECT", [(31, None), (1, None)], r1(0x0FF9E000, app=1)),
    51: ("SEND_SCR", OPEN, r1(0x0FF9E000, app=1)),
    55: ("Non-existant", None, None),               # not a command, but a name that the decoder gives
}
# What may follow CMD4 and CMD15. They have no answer, but the decoder waits for one: it takes the next command for
# it, and stays one frame behind. CMD0, which has no answer either, is legal at any time and ends that.
RESET = {0: COMMANDS[0]}


class Fields:
    """Takes the payload field by field. Bits are strings of 0 and 1 here, the first one on the wire first."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, bits, allowed):
        if isinstance(allowed, int):
            return f"{allowed:0{bits}b}"
        while True:
            first, self.at = self.at, self.at + (bits + 7) // 8
            assert self.at <= len(self.data), "the payload is too short"
            value = int.from_bytes(self.data[first:self.at], "big") & (1 << bits) - 1
            if allowed is None or value in allowed:
                return f"{value:0{bits}b}"

    def all(self, layout):
        return "".join(self.take(*field) for field in layout)


def crc7(bits):
    """x^7 + x^3 + 1 [4.5]"""
    crc = 0
    for bit in bits:
        crc = crc << 1 & 0x7F ^ 9 * (crc >> 6 ^ int(bit))
    return f"{crc:07b}"


def frame(sender, index, argument):
    """A command (sender 1, the host) or an answer (0, the card) of 48 bits."""
    bits = f"0{sender}{index}{argument}"
    return bits + crc7(bits) + "1"


assert frame(1, "010001", "0" * 32)[40:47] == "0101010"                        # the examples of [4.5]
assert frame(0, "010001", f"{0x900:032b}")[40:47] == "0110011"


def texts(bits, command, argument, crc):
    """What the decoder says of a frame, in the order of judge.py: each bit, and after it the field it begins."""
    fields = {0: ("field-start", "Start bit"),
              1: ("field-transmission", "Transmission: " + ("host" if bits[1] == "1" else "card")),
              2: ("field-cmd", command), 8: ("field-arg", argument), 40: crc and ("field-crc", crc),
              len(bits) - 1: ("field-end", "End bit")}
    return [said for i, bit in enumerate(bits) for said in (("bits", bit), fields.get(i)) if said]


def numbers(bits, table):
    """The same for a frame whose index, argument and CRC the decoder shows as numbers."""
    index, argument, crc = (int(bits[a:b], 2) for a, b in ((2, 8), (8, 40), (40, 47)))
    name = table[index][0] if index in table else "Unknown"
    return texts(bits, f"Command: {name} ({index})", f"Argument: 0x{argument:08x}", f"CRC: 0x{crc:x}")


def conversation(data, count):
    """[(command, answer or "", clocks between them, what the decoder says of both)] for `count` commands."""
    fields, table, talk = Fields(data), COMMANDS, []
    for _ in range(count):
        index = fields.take(6, [i for i in table if table[i][1]])
        number = int(index, 2)
        _, layout, answer = table[number]
        argument = fields.all(layout)
        command, reply, clocks = frame(1, index, argument), "", 0
        said = numbers(command, table)
        # for the next command; and the decoder names an answer as if it were that command
        table = APP_COMMANDS if number == 55 else RESET if number in (4, 15) else COMMANDS
        if answer:
            kind, layout = answer
            clocks = 5 if number == 2 or kind == "R3" else int(fields.take(7, range(2, 65)), 2)     # [M 4-17]
            content = argument if kind == "R7" else fields.all(layout)
            if kind == "R2":
                reply = "00111111" + content + crc7(content) + "1"
                said += texts(reply, "Reserved", "Argument", None)
            elif kind == "R3":
                reply = "00111111" + content + "1111111" + "1"
                said += texts(reply, "Reserved", "Argument", "Reserved")
            else:
                reply = frame(0, index, content)
                said += numbers(reply, table)
        talk.append((command, reply, clocks, said))
    return talk


class Card:
    """The SD card. It reads CMD when CLK rises, and changes it 14 ns after CLK falls, the longest delay allowed."""

    def __init__(self, dut):
        self.dut, self.rose = dut, float("-inf")

    async def clk(self, level):
        """Wait until CLK changes to `level`."""
        while True:
            before = int(self.dut.uo_out.value) >> CLK - 8 & 1
            await self.dut.uo_out.value_change
            if before != level == int(self.dut.uo_out.value) >> CLK - 8 & 1:
                return

    async def hear(self):
        """The bit at the next rising edge of CLK."""
        await self.clk(1)
        now = get_sim_time("ns")
        assert now - self.rose > 0.999e9 / SD_HZ, "the clock is too fast"
        self.rose = now
        return str(int(self.dut.uio.value) >> CMD & 1)

    async def say(self, bit):
        """Put a bit on CMD at the next falling edge of CLK; None lets go of it."""
        await self.clk(0)
        await Timer(14, unit="ns")
        self.dut.dev_out.value = (bit or 0) << CMD
        self.dut.dev_oe.value = (bit is not None) << CMD

    async def run(self, talk):
        """Check each command, and answer it."""
        least = 74                                  # clocks before the first command [6.4.1]
        for command, reply, clocks, _ in talk:
            quiet = 0
            while await self.hear() == "1":
                quiet += 1
            assert quiet >= least, f"only {quiet} clocks before a command"
            heard = "0" + "".join([await self.hear() for _ in range(47)])
            assert heard == command, "this is not the command that the host meant"
            if reply:
                for i in range(clocks):
                    await self.say(None if i < 2 else 1)
                for bit in reply:
                    await self.say(int(bit))
                await self.say(None)
            least = 8                               # clocks after a frame [4.4, M 4-17]
        for _ in range(least):
            assert await self.hear() == "1"


async def feed(h, data):
    """Push a byte whenever the TX FIFO has room. It holds 4, so the end of a command follows while it is sent."""
    for byte in data:
        while (await h.status())["tx_full"] & 1:
            pass
        await h.xfer(host.push8([byte]))


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def sdcard_sd(dut):
    talk = conversation(payload(RANDOMNESS, "sdcard_sd", 1 << 16), MESSAGES)
    h = await start(dut, clk_ns=10**9 // CHIP_HZ)
    await h.load(PROGRAM, clkdiv=CHIP_HZ // (4 * SD_HZ), execctrl=isa.execctrl(jmp_pin=CMD, wrap_top=0, wrap_bottom=0),
                 pinctrl=isa.pinctrl(out_count=1, out_base=CMD, set_count=1, set_base=CMD, sideset_base=CLK))
    card = cocotb.start_soon(Card(dut).run(talk))
    await h.start()
    await h.record()
    # all that the host says: index, argument and CRC7 are the 45 bits after the transmission bit
    await feed(h, b"".join(int(command[2:47], 2).to_bytes(6, "big") for command, *_ in talk))
    await card
    await h.stop_recording(260 * CHIP_HZ // SD_HZ)  # by then the chip has stopped its clock
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "sdcard_sd", "wires": {"cmd": CMD, "clk": CLK}, "options": {}, "clock_hz": CHIP_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for *_, said in talk for c, t in said))
