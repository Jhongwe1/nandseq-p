# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The chip as the controller of a Siemens SDA 2506-5, an EEPROM of 128 bytes on three wires.

It does 32 operations with data from the draw, and the test bench plays the EEPROM. That model is written
from the datasheet (06.94) and checks the chip too: every time in the datasheet's table, and at the end that
the EEPROM did what the host asked for. What sigrok should say is computed from the payload alone.
"""
import json
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, First
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

COUNT = 32
CLOCK_HZ, CLKDIV = 400_000, 1                   # so one tick of the program is 2.5 us
D, CLK, CE = 0, 8, 9                            # lane pins: uio[0], uo_out[0], uo_out[1]
READ, ERASE, WRITE, ERASE_WRITE = range(4)      # a) to d) in the datasheet's list of data formats


def messages(count=COUNT):
    """The operations as [(operation, byte, address)], and what the EEPROM holds before them, {address: byte}.
    `byte` is what is written, or what a read returns, or None for an erase.

    Every field takes the next payload byte, in the order of the wire. Before them come 2 bits for the
    operation, because that decides which fields there are. The byte that a read returns is such a field too,
    unless earlier operations have fixed what the EEPROM holds at that address."""
    stream = iter(payload(RANDOMNESS, "sda2506", 3 * count))
    out, before, holds, fixed = [], {}, {}, set()
    for _ in range(count):
        operation = next(stream) & 3
        byte = next(stream) if operation in (WRITE, ERASE_WRITE) else None
        address = next(stream) & 0x7F
        now = holds.get(address, 0xFF)
        if operation == READ:
            if address not in fixed:
                before[address] = next(stream)
                now &= before[address]
            byte = now
        elif operation == ERASE:
            now = 0xFF
        elif operation == WRITE:
            now &= byte                         # a write only turns ones into zeros, so it fixes only those
        else:
            now = byte
        holds[address] = now
        if operation != WRITE:
            fixed.add(address)
        out.append((operation, byte, address))
    return out, before


def to_host_bytes(operation, byte, address):
    """What the host pushes for one operation: sda2506.pio says what the bytes are."""
    if operation in (WRITE, ERASE_WRITE):
        return bytes([1 if operation == WRITE else 2, byte, address | 0x80])
    return bytes([0, address | (operation == ERASE) << 7])


def seen_by_eeprom(operation, byte, address):
    """One entry for each time CE# is low: (what the EEPROM does, how many bits came before, address, byte)."""
    return {READ: [("read", 8, address, byte)], ERASE: [("erase", 8, address, None)],
            WRITE: [("write", 16, address, byte)],
            ERASE_WRITE: [("erase", 16, address, byte), ("write", 0, address, byte)]}[operation]


def expected(operation, byte, address):
    """What the decoder should say about one operation: [(class, text)] in the judge's order. It explains the
    control word each time CE# falls, so twice for an erase and write, and the data in it only for the write."""
    def field(cls, value, bits, *texts):
        """A line for each bit, lowest first; after the first one, what is said about all of them."""
        said = [(cls, str(value >> k & 1)) for k in range(bits)]
        return [said[0], *texts, *said[1:]]

    cb, falls = int(operation != READ), 2 if operation == ERASE_WRITE else 1
    said = field("cmdbit", byte, 8, ("data", f"data: {byte:02X}")) if operation in (WRITE, ERASE_WRITE) else []
    read = [("data", f"read: {address:02X}"), ("cmd", "read")] if operation == READ else []
    said += field("cmdbit", address, 7, *[("data", f"addr: {address:02X}")] * falls, *read)
    said += field("cmdbit", cb, 1, *[("data", f"CB: {cb:02X}")] * falls)
    if operation == READ:
        said += field("databit", byte, 8, ("data", f"{byte:02X}"))
    if operation in (ERASE, ERASE_WRITE):
        said.append(("cmd", f"Erase: {address:02X}"))
    if operation in (WRITE, ERASE_WRITE):
        said.append(("cmd", f"Write to {address:02X}: {byte:02X}"))
    return said


class Eeprom:
    """The SDA 2506-5. It sees the wires once per clock cycle, as the recorder does, and only ever pulls D low."""

    # microseconds: tH, tL, tCE; then tHD, tDD and dt, which are all 2.5; then tER and tWR
    T_HIGH, T_LOW, T_CE, T_D, T_WORK = (2.5, 60), 5, 5, 2.5, (10_000, 20_000)

    def __init__(self, dut, before):
        self.dut = dut
        self.memory = bytearray(before.get(address, 0xFF) for address in range(128))
        self.shift = 0                          # the shift register: 16 bits, the newest on top
        self.log, self.shortest = [], {}

    def wires(self):
        """Clock, CE#, D, and whether the chip lets go of D."""
        uo, uio = int(self.dut.uo_out.value), int(self.dut.uio.value)
        pulls = int(self.dut.uio_oe.value) & ~int(self.dut.uio_out.value)
        return uo >> (CLK - 8) & 1, uo >> (CE - 8) & 1, uio >> D & 1, not pulls >> D & 1

    def check(self, name, value, least, most=float("inf")):
        assert least <= value <= most, f"{name}: {value} us, not {least} to {most}"
        self.shortest[name] = min(self.shortest.get(name, value), value)

    async def put(self, level):
        """D as the EEPROM drives it, half a clock cycle later than the 2.5 us of the datasheet."""
        await ClockCycles(self.dut.clk, round(self.T_D * CLOCK_HZ / 1e6), rising=False)
        self.dut.dev_oe.value = 0 if level else 1 << D

    async def run(self):
        clk, ce, d, free = self.wires()
        assert (clk, ce, d) == (0, 1, 1), "the bus should be idle"
        rose = fell = ce_moved = d_moved = -1e9
        pulses, mode = 0, None                  # clock pulses since CE# moved; what CE# low means
        while True:
            await First(self.dut.uo_out.value_change, self.dut.uio.value_change)
            await FallingEdge(self.dut.clk)
            now = get_sim_time("ns") / 25 / CLOCK_HZ * 1e6
            was_clk, was_ce, was_free = clk, ce, free
            clk, ce, d, free = self.wires()
            if free != was_free:
                assert mode != "read", "the chip moves D while the EEPROM drives it"
                self.check("D still after CE# moved", now - ce_moved, self.T_D)
                self.check("D held after the clock fell", now - fell, self.T_D)
                d_moved = now
            if clk and not was_clk:
                self.check("clock low", now - fell, self.T_LOW)
                self.check("clock low after CE# moved", now - ce_moved, self.T_CE)
                rose = now
            if was_clk and not clk:
                self.check("clock high", now - rose, *self.T_HIGH)
                fell = now
                pulses += 1
                if mode != "read":
                    self.check("D set before the clock falls", now - d_moved, self.T_D)
                if ce:
                    self.shift = self.shift >> 1 | d << 15
                elif mode == "read":
                    assert pulses <= 8, "all 8 bits are out"
                    cocotb.start_soon(self.put(self.memory[address] >> (pulses - 1) & 1))
            if ce != was_ce:
                assert not clk and not was_clk, "CE# moves while the clock is high"
                self.check("clock low before CE# moves", now - fell, self.T_CE)
                self.check("D still before CE# moves", now - d_moved, self.T_D)
                ce_moved = now
                if not ce:                      # the control word is complete: do what it says
                    entered, pulses = pulses, 0
                    data, address, cb = self.shift & 0xFF, self.shift >> 8 & 0x7F, self.shift >> 15
                    mode = ("erase" if d else "write") if cb else "read"
                    assert mode != "read" or free, "the chip should let go of D for a read"
                else:
                    self.dut.dev_oe.value = 0
                    assert pulses == (8 if mode == "read" else 1), f"{pulses} clock pulses to {mode}"
                    if mode != "read":
                        self.check(f"time to {mode}", now - fell, *self.T_WORK)
                        self.memory[address] = 0xFF if mode == "erase" else self.memory[address] & data
                    self.log.append((mode, entered, address, self.memory[address] if mode == "read" else
                                     data if mode == "write" or entered == 16 else None))
                    pulses, mode = 0, None


async def operate(h, sent):
    """The host: pushes the bytes of an operation when the TX FIFO has room for them all. Returns what it got back."""
    got = []

    async def waiting():
        """Empty the RX FIFO, and return how many bytes wait in the TX FIFO."""
        levels = await h.read_reg(isa.REG_FLEVEL)
        if levels >> 4 & 15:
            got.extend(await h.pop(levels >> 4 & 15))
        return levels & 15

    for message in sent:
        data = to_host_bytes(*message)
        while await waiting() + len(data) > isa.FIFO_DEPTH:
            pass
        await h.xfer(host.push8(data))
    while await waiting() or len(got) < sum(operation == READ for operation, _, _ in sent):
        pass
    return got


@cocotb.test(timeout_time=COUNT * CLKDIV, timeout_unit="ms")    # 40,000 cycles an operation: four times what one needs
async def sda2506(dut):
    sent, before = messages()
    steps = [step for message in sent for step in seen_by_eeprom(*message)]
    h = await start(dut)
    await h.load(asm.assemble_file(Path(__file__).with_name("sda2506.pio"))[0], clkdiv=CLKDIV,
                 execctrl=isa.execctrl(jmp_pin=D, wrap_top=0), shiftctrl=isa.shiftctrl(autopull=1, pull_thresh=8),
                 pinctrl=isa.pinctrl(out_count=1, out_base=D, set_count=1, set_base=D, in_base=D, sideset_base=CLK))
    await h.write_reg(isa.REG_PAD_OEINV, 1 << D)
    await h.start()
    await ClockCycles(dut.clk, 100)
    eeprom = Eeprom(dut, before)
    model = cocotb.start_soon(eeprom.run())
    await h.record()
    got = await operate(h, sent)
    while len(eeprom.log) < len(steps):
        await ClockCycles(dut.clk, 100)
    await h.stop_recording()
    model.cancel()

    assert eeprom.log == steps, "the EEPROM did something else"
    assert got == [byte << 24 for operation, byte, _ in sent if operation == READ], [hex(w) for w in got]
    assert await h.read_reg(isa.REG_NSDEBUG) == 0
    for name, least in eeprom.shortest.items():
        dut._log.info(f"{name}: {least:g} us or more")
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "sda2506", "wires": {"clk": CLK, "d": D, "ce": CE}, "options": {}, "clock_hz": CLOCK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for message in sent for c, t in expected(*message)))
