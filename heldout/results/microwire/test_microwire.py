# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""MICROWIRE: the chip (microwire.pio) works with a 93C46 EEPROM, which `Eeprom` below plays.

A message is one instruction of the EEPROM. The specification is the NM93C46 datasheet (Fairchild, Rev. E, February
2000); its columns for 2.7 to 5.5 V apply, because the chip's pins are 3.3 V.
"""
import json
import os
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ClockCycles, FallingEdge, First, Timer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import OUT, RANDOMNESS, payload, start  # noqa: E402
from nandseq import asm, host, isa  # noqa: E402

CLK_NS, US = 25, 40                             # 40 MHz: one clock cycle in ns, one microsecond in cycles
CLKDIV = 20                                     # SK at 250 kHz, the most that a 2.7 V part takes
SK, CS, SI, SO = 8, 9, 10, 0                    # lane pins: uo_out[0], [1], [2] and uio[0], which has a pull-up
PROGRAM = asm.assemble_file(HERE / "microwire.pio")[0]
MESSAGES = 64
WORDS, ERASED = 64, 0xFFFF
PROGRAMS = ("WRITE", "WRALL", "ERASE", "ERAL")  # what changes the memory, and only while it is write-enabled


def instruction(op, address):
    """Table 1 of the datasheet: the opcode, and for opcode 00 the first two address bits, name the instruction."""
    return ("", "WRITE", "READ", "ERASE")[op] or ("WDS", "WRALL", "ERAL", "WEN")[address >> 4]


def draw_messages(data):
    """The messages, [(opcode, address, data word or None)], and what the memory holds before and after them.

    The fields come from the payload one after the other, as they go on the wire. The datasheet does not allow
    every value at every moment: the EEPROM powers up write-disabled, and "all programming operations must be
    preceded by a Write Enable (WEN) instruction". A value that breaks this is passed over. The word that a READ
    returns is a field too, but it is open only if the session has not set that address before."""
    take = iter(data)
    enabled, memory, before, messages = False, {}, {}, []
    while len(messages) < MESSAGES:
        op = next(b & 3 for b in take if enabled or b & 3 in (0b00, 0b10))
        address = next(b & 63 for b in take if enabled or instruction(op, b & 63) not in PROGRAMS)
        kind, word = instruction(op, address), None
        if kind in ("WRITE", "WRALL") or kind == "READ" and address not in memory:
            word = next(take) << 8 | next(take)
        if kind == "READ":
            if word is not None:
                memory[address] = before[address] = word
            word = memory[address]
        elif kind in ("WRITE", "ERASE"):
            memory[address] = ERASED if word is None else word
        elif kind in ("WRALL", "ERAL"):
            memory = dict.fromkeys(range(WORDS), ERASED if word is None else word)
        else:
            enabled = kind == "WEN"
        messages.append((op, address, word))
    return messages, *([m.get(a, ERASED) for a in range(WORDS)] for m in (before, memory))


def annotations(messages):
    """What the decoder must say. It names the start bit, then the level of both data wires for every bit. SO is high
    while nobody drives it. A READ is answered by a 0 after the last address bit, and then the word."""
    said = []
    for op, address, word in messages:
        kind = instruction(op, address)
        si, so = f"{op:02b}{address:06b}", "11111111"
        if kind == "READ":
            si, so = si + "0" * 16, f"11111110{word:016b}"
        elif word is not None:
            si, so = si + f"{word:016b}", so + "1" * 16
        said.append(("start-bit", "Start bit"))
        for i, o in zip(si, so):
            said += [("si-bit", f"SI bit: {i}"), ("so-bit", f"SO bit: {o}")]
        if kind in PROGRAMS:
            said += [("status-check-busy", "Busy"), ("status-check-ready", "Ready")]
    return said


class Eeprom:
    """An NM93C46L. It knows only its wires, and what its memory holds when it gets power. `faults` collects every
    minimum time of the datasheet that is not kept, and everything else that a real one could not work with."""

    LEAST = {"tSKH": 1, "tSKL": 1, "1/fSK": 4, "tSKS": 0.2, "tCS": 1, "tCSS": 0.2, "tDIS": 0.4, "tDIH": 0.4, "tCSH": 0}
    # Its own delays: tPD, tSV and tDF, as a part of the datasheet's maxima. Programming takes 20 us and one more for
    # each address (the datasheet says at most 15 ms, and gives no minimum).
    T_PD, T_SV, T_DF = (round(float(os.environ.get("DELAY", 0.5)) * t * US) for t in (2, 1, 0.4))

    def __init__(self, dut, memory):
        self.dut, self.memory = dut, list(memory)
        self.heard, self.faults, self.shortest = [], [], {}
        self.enabled = False                    # the write-enable latch
        self.bits = None                        # what came after the start bit, or None before it
        self.status = self.ready_at = None      # "busy" or "ready" as long as DO shows it, and when busy ends
        self.now, self.due = 0, None            # in clock cycles; (when, level): DO's next change, None = high-Z

    def fault(self, text):
        self.faults.append(f"cycle {self.now}: {text}")

    def check(self, name, since):
        us = (self.now - since) / US
        self.shortest[name] = min(us, self.shortest.get(name, us))
        if us < self.LEAST[name]:
            self.fault(f"{name} is {us} us")

    def clocked(self, si):
        """SK rises while CS is high."""
        if self.bits is not None:
            self.bits += str(si)
            n = len(self.bits) - 8
            if n >= 0 and self.bits.startswith("10"):               # READ: a 0 with the last address bit, then the word
                answer = f"0{self.memory[int(self.bits[2:8], 2)]:016b}"
                self.due = self.now + self.T_PD, int(answer[n]) if n <= 16 else None
        elif si:                                                    # the start bit, which also ends the status display
            if self.status == "busy":
                self.fault("an instruction while the EEPROM is busy")
            self.bits, self.status, self.due = "", None, (self.now, None)

    def deselected(self):
        """CS falls: the instruction is complete, and programming starts."""
        self.due = self.now + self.T_DF, None
        bits, self.bits = self.bits, None
        if bits is None:                                            # no start bit: it was a status check
            return
        if len(bits) < 8:
            return self.fault(f"only {len(bits)} bits after the start bit")
        op, address, word = int(bits[:2], 2), int(bits[2:8], 2), None
        kind = instruction(op, address)
        if len(bits) != (24 if kind in ("READ", "WRITE", "WRALL") else 8):
            return self.fault(f"{kind} with {len(bits)} bits after the start bit")
        if kind == "READ":
            word = self.memory[address]
        elif kind in ("WRITE", "WRALL"):
            word = int(bits[8:], 2)
        self.heard.append((op, address, word))
        if kind in ("WEN", "WDS"):
            self.enabled = kind == "WEN"
        elif kind in PROGRAMS:
            if not self.enabled:
                return self.fault(f"{kind} while write-disabled")
            for a in range(WORDS) if kind in ("WRALL", "ERAL") else [address]:
                self.memory[a] = ERASED if word is None else word
            self.status, self.ready_at = "busy", self.now + (20 + address) * US

    async def run(self):
        """Wakes when an output of the chip changes, or when a time of its own has come. The chip's outputs change on
        rising edges of clk, so everything here happens on the falling edge after one."""
        sk = cs = si = 0
        sk_rose = sk_moved = cs_moved = si_moved = -1000 * US
        while True:
            times = [t for t in (self.due and self.due[0], self.ready_at) if t is not None]
            alarm = [Timer((min(times) - self.now - 0.5) * CLK_NS, "ns")] if times else []
            await First(self.dut.uo_out.value_change, *alarm)
            await FallingEdge(self.dut.clk)
            self.now = int(get_sim_time("ns") // CLK_NS)
            was_sk, was_cs, was_si = sk, cs, si
            sk, cs, si = (int(self.dut.uo_out.value) >> pin - 8 & 1 for pin in (SK, CS, SI))

            if self.ready_at is not None and self.now >= self.ready_at:
                self.status, self.ready_at = "ready", None
                if cs and was_cs and self.due is None:
                    self.due = self.now, "status"
            if si != was_si:
                self.check("tDIH", sk_rose)
                si_moved = self.now
            if cs != was_cs:
                if sk or was_sk:
                    self.fault("CS moves while SK is high or with it")
                if cs:
                    self.check("tCS", cs_moved)
                    self.check("tSKS", sk_moved)
                    if self.status:
                        self.due = self.now + self.T_SV, "status"
                else:
                    self.check("tCSH", sk_moved)
                    self.deselected()
                cs_moved = self.now
            if sk != was_sk:
                if not cs:
                    self.fault("SK moves while CS is low")
                if sk:
                    self.check("tSKL", sk_moved)
                    self.check("1/fSK", sk_rose)
                    self.check("tCSS", cs_moved)
                    self.check("tDIS", si_moved)
                    self.clocked(si)
                    sk_rose = self.now
                else:
                    self.check("tSKH", sk_moved)
                sk_moved = self.now
            if self.due and self.now >= self.due[0]:
                level = int(self.status == "ready") if self.due[1] == "status" else self.due[1]
                self.dut.dev_out.value = (level or 0) << SO
                self.dut.dev_oe.value = (level is not None) << SO
                self.due = None


async def host_side(h, messages):
    """The host pushes each message's fields, 8 bits an entry, as soon as the TX FIFO has room for them, and takes the
    words that were read. It returns these when the lane waits for more."""
    got = []

    async def room():
        level = await h.read_reg(isa.REG_FLEVEL)                    # lane 0: 3:0 TX, 7:4 RX
        if level >> 4 & 15:
            got.extend(await h.pop(level >> 4 & 15))
        return isa.FIFO_DEPTH - (level & 15)

    for op, address, word in messages:
        fields = bytes([op << 6 | address])
        if instruction(op, address) in ("WRITE", "WRALL"):
            fields += word.to_bytes(2, "big")
        while await room() < len(fields):
            await Timer(20, "us")
        await h.xfer(host.push8(fields))
    while True:
        execctrl, _, pc = await h.read_reg(isa.reg_sm(0, isa.SM_EXECCTRL), 3)
        if execctrl >> 31 and pc == PROGRAM.symbol("idle") + 1:     # stalled at `pull block`
            await room()
            return got
        await Timer(20, "us")


@cocotb.test()
async def microwire(dut):
    messages, before, after = draw_messages(payload(RANDOMNESS, "microwire", 1024))
    h = await start(dut, clk_ns=CLK_NS)                             # it also puts pull-ups on uio
    eeprom = Eeprom(dut, before)
    cocotb.start_soon(eeprom.run())
    await h.load(PROGRAM, clkdiv=CLKDIV, entry="idle", pinctrl=isa.pinctrl(
        out_count=1, out_base=SI, set_count=1, set_base=SI, sideset_base=SK, in_base=SO))
    await h.start()
    await ClockCycles(dut.clk, 100)
    await h.record()
    got = await host_side(h, messages)
    await h.stop_recording()

    assert not eeprom.faults, eeprom.faults[:5]
    assert eeprom.heard == messages, "the EEPROM's own view of the instructions"
    assert eeprom.memory == after, "what the EEPROM holds in the end"
    assert got == [word for op, _, word in messages if op == 0b10], "what the chip read"
    kinds = [instruction(op, address) for op, address, _ in messages]
    dut._log.info("sent " + ", ".join(f"{kinds.count(k)} {k}" for k in sorted(set(kinds))))
    dut._log.info("shortest times in us: " + ", ".join(f"{k} {v:g}" for k, v in eeprom.shortest.items()))
    (OUT / "plan.json").write_text(json.dumps({
        "decoder": "microwire", "wires": {"cs": CS, "sk": SK, "si": SI, "so": SO}, "options": {},
        "clock_hz": 10**9 // CLK_NS}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{c}\t{t}\n" for c, t in annotations(messages)))
