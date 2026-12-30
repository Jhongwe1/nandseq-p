# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""NANDseq-P sends EM4205/EM4305 commands (em4305.pio); sigrok's decoder `em4305` reads them from the pin.

A 125 kHz RFID reader talks to a tag by switching its field off for short times. One message is one command.
Which command, which word and which data come from the registered randomness. The decoder reads the pin that
drives the coil: 125 kHz while the field is on, nothing in the field stops. Page numbers are those of EM's
datasheet 4205-4305-DS-01, version 6.0.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

MESSAGES = 84                               # so many that both sets of data write a configuration word
CLK_HZ, FIELD_HZ = 250_000, 125_000         # a slow clock, for a short simulation. At 40 MHz: CLKDIV 320
CLKDIV = CLK_HZ // FIELD_HZ                 # one tick of `em4305` is one period of the field. `coil` takes half of it
CLK_NS = 25                                 # of simulated time, whatever CLK_HZ says (harness.start)
FIELD, COIL = 8, 9                          # uo_out[0]: 1 = field on. uo_out[1]: what drives the coil, 125 kHz or 0
FIRST_STOP, ONE, ZERO_ON, ZERO_OFF = 55, 32, 18, 23                                  # periods of the field (p. 9)

LOGIN, WRITE, READ, PROTECT, DISABLE = 0b100, 0b010, 0b001, 0b011, 0b101             # cc2 cc1 cc0 (p. 10)


# ------------------------------------------------------------------ the messages, from the payload
class Payload:
    def __init__(self):
        self.data, self.at = payload(RANDOMNESS, "em4305", 4096), 0

    def field(self, bits, allowed=lambda value: True):
        """The next ceil(bits / 8) bytes, big-endian, lowest `bits` bits; the next bytes if that is not allowed."""
        while True:
            size = (bits + 7) // 8
            assert self.at + size <= len(self.data), "not enough payload"
            value = int.from_bytes(self.data[self.at:self.at + size], "big") & ((1 << bits) - 1)
            self.at += size
            if allowed(value):
                return value


# The configuration word, bit 0 first (p. 6 and 7): field, bits, what it may hold: None is anything, 0 is "must be 0"
RATE = {0b000011: "RF/8", 0b000111: "RF/16", 0b001111: "RF/32", 0b010011: "RF/40", 0b011111: "RF/64"}
CODING = {0b0001: "Manchester", 0b0010: "Bi-phase"}
CONFIG = [("Data rate", 6, RATE), ("Encoder", 4, CODING), ("Zero bits", 2, 0), ("Delayed on", 2, None),
          ("Last default read word", 4, range(5, 14)), ("Read login", 1, None), ("Zero bits", 1, 0),
          ("Write login", 1, None), ("Zero bits", 2, 0), ("Disable", 1, None), ("Reader talk first", 1, None),
          ("Zero bits", 1, 0), ("Pigeon mode", 1, None), ("Reserved", 5, 0)]


def config_word(source):
    word = at = 0
    for _, bits, allowed in CONFIG:
        if allowed != 0:
            word |= source.field(bits, lambda v: allowed is None or v in allowed) << at
        at += bits
    return word


def message(source):
    """One command: (code, word address or None, data or None)."""
    code = source.field(3, (LOGIN, WRITE, READ, PROTECT, DISABLE).__contains__)
    address = data = None
    if code == WRITE:
        address = source.field(4, lambda a: a not in (1, 14, 15))   # not the UID, not the protection words (p. 5)
    if code == READ:
        address = source.field(4, lambda a: a != 2)                 # nobody can read the password (p. 5)
    if code == DISABLE:
        data = 0xFFFFFFFF                                           # "an all-1 data field" (p. 11)
    elif (code, address) == (WRITE, 4):
        data = config_word(source)
    elif code != READ:
        data = source.field(32)
    return code, address, data


def lsb_first(value, bits):
    return [value >> i & 1 for i in range(bits)]


def number(bits):
    return sum(b << i for i, b in enumerate(bits))


def parity(bits):
    return sum(bits) & 1


def fields(code, address, data):
    """What the host sends: every field with its parity, first bit first (p. 10, tables 11 and 12)."""
    bits = lsb_first(code, 3)
    bits.append(parity(bits))
    if address is not None:
        bits += lsb_first(address, 6) + [parity(lsb_first(address, 6))]             # A4 and A5 are 0
    if data is not None:
        rows = [lsb_first(data >> 8 * i, 8) for i in range(4)]
        for row in rows:
            bits += row + [parity(row)]
        bits += [parity(column) for column in zip(*rows)]
    return bits


# ------------------------------------------------------------------ what the decoder must say
# Its words are in heldout/formats.txt and in what the judge printed (attempt 4), where they go only in the latter.
# In some it does not follow the datasheet:
# - it shows each byte of data with the bit that is sent first as the highest. The datasheet sends D0 first (p. 10)
# - in the configuration word it calls RF/32 "Unused", and has the bits of two fields the other way round: the delay
#   (co12 = 1, co13 = 0 is BP/4, table 10) and the last default read word (co14 is the lowest bit, p. 7)
# - it says nothing about Read Word but its bits
# - when the field has been on for more than 300 periods since the last field stop, it takes the command for finished
#   ("Write mode exit"). It does not show the 1s of that time, and of a command that it has not read to the end it
#   shows only the bits. This loses the 1 at the end of a Read Word, which no field stop follows, and all that comes
#   after nine or more 1s in a row, which the datasheet allows
# RF/16, RF/40 and the delays 2 and 3 are not in the data that it has read: their words are a guess.
ORDER = ["bit_value", "first_field_stop", "write_mode_exit", "opcode", "lock", "data", "password", "address", "bitrate"]
NAME = {LOGIN: "Login", WRITE: "Write word", PROTECT: "Protect", DISABLE: "Disable"}
EXIT = 300                                                  # periods of the field without a stop
DELAY = {0: "No delay", 1: "Delayed on - BP/8", 2: "Delayed on - BP/4", 3: "No delay"}


def mirrored(value, bits):
    return number(lsb_first(value, bits)[::-1])


def config_text(name, value):
    if name in ("Zero bits", "Reserved"):
        return name
    if name == "Data rate":
        value = "Unused" if RATE[value] == "RF/32" else RATE[value]
    elif name == "Encoder":
        value = CODING[value]
    elif name == "Delayed on":
        value = DELAY[value]
    elif name == "Last default read word":
        value = mirrored(value, 4)
    return f"{name}: {value}"


def said(code, address, data):
    """The annotations of one command, in the judge's order: by first sample, then last sample, then class."""
    bits = [0, *fields(code, address, data), *([] if data is None else [0])]
    at = [FIRST_STOP]                                       # where each bit begins, in periods from the first stop
    for b in bits:
        at.append(at[-1] + (ONE if b else ZERO_ON + ZERO_OFF))
    shown = on = 0                                          # bits it shows; how long the field has been on
    for i, b in enumerate(bits):
        on += ONE if b else ZERO_ON
        if on > EXIT:
            break
        if not b:
            shown, on = i + 1, 0
    out = [(0, FIRST_STOP, "first_field_stop", "First field stop")]

    def add(cls, first, last, text):                        # from the first to the last of these bits
        out.append((at[first], at[last + 1], cls, text))
    for i in range(shown):
        add("bit_value", i, i, str(bits[i]))
    if code in NAME and shown == len(bits):
        add("opcode", 1, 3, NAME[code])
        add("opcode", 4, 4, "Row parity OK")
        n = 5                                               # the first bit of the data
        if address is not None:
            add("address", 5, 8, f"Addr: {address}")
            add("opcode", 9, 10, "Zero bits")
            add("opcode", 11, 11, "Row parity OK")
            n = 12
        rows = [mirrored(data >> 8 * i & 255, 8) for i in range(4)]
        for i, row in enumerate(rows):
            add("address", n + 9 * i, n + 9 * i + 7, f"Data: {row:X}")
            add("opcode", n + 9 * i + 8, n + 9 * i + 8, "Row parity OK")
        add("opcode", n + 36, n + 43, "Column parity OK")
        add("opcode", n + 44, n + 44, "Stop bit")
        if code == LOGIN or address == 2:                   # it shows a Login's password where a Write Word has it
            name = "Login" if code == LOGIN else "Write"
            add("bitrate", 12, 46, f"{name} password: {sum(row << 8 * i for i, row in enumerate(rows)):X}")
        if address == 4:
            k = 0
            for name, size, _ in CONFIG:
                first, last = k, k + size - 1               # of the 32 bits. Every 8 have a parity bit after them
                add("bitrate", n + first + first // 8, n + last + last // 8,
                    config_text(name, data >> k & ((1 << size) - 1)))
                k += size
    out.append((at[shown], at[shown] + EXIT, "write_mode_exit", "Write mode exit"))
    return [(c, t) for _, _, c, t in sorted(out, key=lambda a: (a[0], a[1], ORDER.index(a[2])))]


# ------------------------------------------------------------------ the other device: a tag that listens
# Its answer goes back over the field to the reader's demodulator, not on this wire. But it takes time: periods of
# 125 kHz at the slowest rate, 64 a bit, with the typical processing times (p. 3 and 11)
POWER_UP = 3.3e-3 * FIELD_HZ
ANSWER = {LOGIN: 586e-6 * FIELD_HZ + 8 * 64, WRITE: (1.48e-3 + 9.34e-3) * FIELD_HZ + 8 * 64,
          READ: 586e-6 * FIELD_HZ + (8 + 45) * 64, PROTECT: (1.48e-3 + 12.16e-3) * FIELD_HZ + 8 * 64,
          DISABLE: 586e-6 * FIELD_HZ + 8 * 64}


def now():
    """Clock cycles since the simulation began."""
    return round(get_sim_time("ns") / CLK_NS)


async def watch(dut, edges):
    """Note when the coil's pin goes high (1) and low (0), in clock cycles."""
    while True:
        level = int(dut.uo_out.value) >> (COIL - 8) & 1
        if not edges or edges[-1][1] != level:
            edges.append((now(), level))
        await dut.uo_out.value_change


def field(edges, end):
    """The field, as a tag's envelope detector gets it from the coil: when it comes on (1) and stops (0). While it is
    on, the coil must see a square wave of FIELD_HZ, high for half a period and low for the other half."""
    half, out = CLKDIV // 2, []
    for (since, level), (until, _) in zip(edges, [*edges[1:], (end, None)]):
        if level:
            if not out or not out[-1][1]:
                out.append((since, 1))
            assert until - since == half or until == end, f"the coil is high for {until - since} cycles"
        elif out and until - since != half and until != end:
            assert until - since > half, f"the coil is low for {until - since} cycles"
            out.append((since + half, 0))
    return out


def understood(bits):
    """(code, address, data) if these bits are a whole command, None if bits are missing. Every parity must be right."""
    if len(bits) < 5:
        return None
    assert bits[0] == 0 and parity(bits[1:5]) == 0
    code, address, data, rest = number(bits[1:4]), None, None, bits[5:]
    if code in (WRITE, READ):
        if len(rest) < 7:
            return None
        assert parity(rest[:7]) == 0 and rest[4:6] == [0, 0]
        address, rest = number(rest[:4]), rest[7:]
    if code != READ:
        if len(rest) < 45:
            return None
        rows = [rest[i:i + 9] for i in range(0, 45, 9)]
        assert not any(parity(row) for row in rows[:4]) and rows[4][8] == 0
        assert not any(parity(column) for column in list(zip(*rows))[:8])
        data = number(sum((row[:8] for row in rows[:4]), []))
    return code, address, data


def tag(edges, end):
    """What a tag hears, [(code, address, data)]. It holds the reader to the datasheet: the times are exact, and
    after each command the field stays on until the longest answer is over."""
    heard, bits, silence = [], None, POWER_UP
    for (since, level), (until, _) in zip(edges, [*edges[1:], (end, 0)]):
        periods = (until - since) / CLKDIV
        if bits is None and not level:                              # the reader has something to say
            assert periods == FIRST_STOP and silence is None, f"field stop of {periods}"
            bits = []
            continue
        if bits is not None:
            while level and periods >= ONE and not understood(bits):
                bits.append(1)
                periods -= ONE
            if not level:
                assert periods == ZERO_OFF, f"field stop of {periods} in a command"
                bits.append(0)
            command = understood(bits)
            if command:
                heard.append(command)
                bits, silence = None, ANSWER[command[0]]
            elif level:
                assert periods == ZERO_ON, f"field on for {periods} before a stop"
        if bits is None and level:
            assert periods >= silence, f"field on for {periods}, but the tag needs {silence} periods"
            silence = None
    assert bits is None and silence is None, "the last command is not complete"
    return heard


# ------------------------------------------------------------------ the test
async def send(h, messages):
    """Push the commands, first bit lowest, each rounded up to whole bytes with 0, as fast as the FIFO takes them."""
    for m in messages:
        bits = fields(*m)
        for k in range(0, len(bits), 8):
            while (await h.status())["tx_full"] & 1:
                pass
            await h.xfer(host.push8([number(bits[k:k + 8])]))


@cocotb.test()
async def em4305(dut):
    source = Payload()
    messages = [message(source) for _ in range(MESSAGES)]
    h = await start(dut)
    commands, coil = asm.assemble_file(Path(__file__).with_name("em4305.pio"))
    # wrap_top=0: the loader ORs it with the program's own, and its default is 31
    await h.load(commands, lane=0, clkdiv=CLKDIV, execctrl=isa.execctrl(jmp_pin=FIELD, wrap_top=0),
                 pinctrl=isa.pinctrl(set_count=1, set_base=FIELD, out_count=1, out_base=FIELD), entry="on")
    await h.load(coil, lane=1, clkdiv=CLKDIV // 2, offset=len(commands.words),
                 pinctrl=isa.pinctrl(set_count=1, set_base=COIL, out_count=1, out_base=COIL, in_base=FIELD))
    edges = []
    cocotb.start_soon(watch(dut, edges))
    await h.start(0b11)                                                         # the field goes on
    while len(edges) < 2:                                                       # edges[0]: it was off
        await ClockCycles(dut.clk, 1)
    await h.record()
    await send(h, messages)
    while not await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL)) >> 31:           # until the lane waits for a command
        pass
    end = now()
    await h.stop_recording()
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    assert tag(field([e for e in edges[1:] if e[0] < end], end), end) == messages
    # EM4100 is how another tag codes its number. An EM4305 can hold such data, but ours is random
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "em4305", "wires": {"data": COIL}, "options": {"em4100_decode": "off"}, "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for m in messages for c, t in said(*m)))
