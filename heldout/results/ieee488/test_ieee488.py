# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""IEEE 488.1 (GPIB): the chip clears the bus, then sends 16 addressed transfers to a listener that this file plays.

"4-2" and the like are pages of the CB7210.2 User's Guide, which reprints the standard's tables and state diagrams.
"""
import json
import random
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from harness import OUT, RANDOMNESS, payload, start
from nandseq import asm, host, isa

TALK, HANDSHAKE = asm.assemble_file(Path(__file__).with_name("ieee488.pio"))
DATA_BYTES = TALK.symbol("DATA_BYTES")
DIO, DAV, ATN, EOI, IFC, REN = 0, 8, 9, 10, 11, 12          # DIO1-8 are lane pins 0-7
NRFD, NDAC, SRQ = 19, 20, 21                                # the other devices drive these: ui_in[3..5]
CLK_HZ, CLKDIV = 40_000_000, 11
MESSAGES = 16
CLASSES = "raw cmd laddr taddr saddr data eoi text".split()   # pool.csv


def fields(data):
    """The open fields of every message, in the order of the wire: talk, listen and secondary address (5 bits each;
    31 is not allowed, because it means untalk, unlisten or nothing: 4-3, 4-4, 4-8), then the data bytes."""
    data = iter(data)

    def address():
        return next(b & 31 for b in data if b & 31 != 31)
    return [((address(), address(), address()), bytes(next(data) for _ in range(DATA_BYTES))) for _ in range(MESSAGES)]


# ------------------------------------------------------------------ what the decoder must say
CONTROL = ("NUL SOH STX ETX EOT ENQ ACK BEL BS TAB LF VT FF CR SO SI "
           "DLE DC1 DC2 DC3 DC4 NAK SYN ETB CAN EM SUB ESC FS GS RS US").split()


def shown(byte):
    """A data byte as the decoder writes it: a printable character as it is, all others in brackets."""
    if 0x20 <= byte < 0x7F:
        return chr(byte)
    return f"[{CONTROL[byte]}]" if byte < 0x20 else "[DEL]" if byte == 0x7F else f"[{byte:02x}]"


def expected(sent):
    """(class, text) in the judge's order: by the first moment, then the last, then the class. The unit of time is one
    byte on the bus: DAV is true for the first half of it. A text goes from the first data byte to the last. EOI
    becomes true before the last byte is valid, because it must settle as the data lines do."""
    said, k = [], 0
    for (talk, listen, second), data in sent:
        for code, kind, text in ((0x3F, "cmd", "Unlisten"), (0x40 + talk, "taddr", f"Talk {talk}"),
                                 (0x20 + listen, "laddr", f"Listen {listen}"), (0x60 + second, "saddr", f"Secondary {second}")):
            said += [(k, k + .5, "raw", f"/{code:02x}"), (k, k + .5, kind, text)]
            k += 1
        said.append((k, k + len(data) - .5, "text", "".join(map(shown, data))))
        for byte in data:
            said += [(k, k + .5, "raw", f"{byte:02x}"), (k, k + .5, "data", shown(byte))]
            k += 1
        said.append((k - 1.2, k - .3, "eoi", "EOI"))
    said.sort(key=lambda s: (s[0], s[1], CLASSES.index(s[2])))
    return [(kind, text) for _, _, kind, text in said]


# ------------------------------------------------------------------ the other end of the bus
class Listener:
    """An extended listener at every address: the state diagrams of the acceptor handshake (4-2) and of the
    listener (4-4). It takes a random time, up to 3 us, to get ready and to take a byte. It also keeps the
    levels it saw."""

    LINES = {"AIDS": (1, 1), "ANRS": (0, 0), "ACRS": (1, 0), "ACDS": (0, 0), "AWNS": (0, 1)}     # NRFD, NDAC

    def __init__(self, dut, h):
        self.dut, self.h, self.random = dut, h, random.Random(RANDOMNESS)
        self.talk = self.primary = self.second = None
        self.listening, self.data, self.heard, self.seen = False, bytearray(), [], []
        self.enter("AIDS", 0)

    def enter(self, state, most=120):
        self.state, self.pause = state, self.random.randint(0, most)
        for pin, level in zip((NRFD, NDAC), self.LINES[state]):
            self.h.set_ui(pin - 16, level)

    async def run(self):
        while True:
            await FallingEdge(self.dut.clk)
            levels = int(self.dut.sample.value)
            self.seen.append(levels)
            dav, atn, eoi, ifc = (not levels >> pin & 1 for pin in (DAV, ATN, EOI, IFC))
            if ifc:
                self.listening = False
            involved = atn or self.listening
            if self.state == "AIDS":
                if involved:
                    self.enter("ANRS")
            elif not involved:
                self.enter("AIDS", 0)
            elif self.pause:
                self.pause -= 1
            elif self.state == "ANRS" and not dav:
                self.enter("ACRS", 0)
            elif self.state == "ACRS" and dav:
                self.enter("ACDS")
            elif self.state == "ACDS":
                self.accept(~levels & 0xFF, atn, eoi)
                self.enter("AWNS", 0)
            elif self.state == "AWNS" and not dav:
                self.enter("ANRS")

    def accept(self, byte, atn, eoi):
        if not atn:
            self.data.append(byte)
            if eoi:
                self.heard.append(((self.talk, self.primary, self.second), bytes(self.data)))
                self.data.clear()
            return
        assert not self.data, "a new command before END"
        group, address = byte >> 5, byte & 31
        if byte == 0x3F:
            self.primary, self.listening = None, False
        elif group == 0b010:
            self.talk = address
        elif group == 0b001:
            self.primary, self.listening = address, False           # it listens after its secondary address
        else:
            assert group == 0b011 and self.primary is not None, f"command {byte:02x}"
            self.second, self.listening = address, True


def times(seen):
    """The shortest times on the wires, in clock cycles, and the rules that have no number: (T1, T7 + T9, T8 of
    IFC, T8 of REN). DAV true must mean that nothing else moves and that every listener was ready."""
    pins = {"dio": 0xFF, **{name: 1 << pin for name, pin in dict(DAV=DAV, ATN=ATN, EOI=EOI, IFC=IFC, REN=REN).items()}}
    since = dict.fromkeys(pins, 0)
    t1, t79, ifc, ren = [], [], [], []
    for i in range(1, len(seen)):
        before, now = seen[i - 1], seen[i]
        moved = [name for name, mask in pins.items() if (before ^ now) & mask]
        assert now >> DAV & 1 or not {"dio", "ATN", "EOI"} & set(moved), f"{moved} while DAV is true"
        assert now >> ATN & 1 or now >> EOI & 1, "ATN and EOI: a parallel poll"
        if "DAV" in moved and not now >> DAV & 1:
            assert now >> NRFD & 1 and not now >> NDAC & 1, "DAV true before every listener was ready"
            t1.append(i - max(since["dio"], since["EOI"], since["ATN"]))
        if "dio" in moved and since["ATN"] > since["dio"] and not now >> ATN & 1:
            t79.append(i - since["ATN"])
        if "IFC" in moved and now >> IFC & 1:
            ifc.append(i - since["IFC"])
        if "REN" in moved and not now >> REN & 1:
            ren.append(i - since["REN"])
        since.update(dict.fromkeys(moved, i))
    return min(t1), min(t79), min(ifc), min(ren)


# ------------------------------------------------------------------ the test
def idle(side_set, instruction):
    """One instruction for the host to force on a stopped lane."""
    return asm.assemble_one(f".program idle\n.side_set {side_set}\n{instruction}\n").words[0]


async def feed(h, data):
    """Push bytes into lane 0 as its FIFO takes them."""
    for i in range(0, len(data), 4):
        while await h.read_reg(isa.REG_FLEVEL) & 15:
            pass
        await h.xfer(host.push8(data[i:i + 4]))


@cocotb.test()
async def ieee488(dut):
    sent = fields(payload(RANDOMNESS, "ieee488", 32 * MESSAGES))
    h = await start(dut)
    await h.load(TALK, lane=0, clkdiv=CLKDIV, shiftctrl=isa.shiftctrl(autopull=1, pull_thresh=5),
                 pinctrl=isa.pinctrl(out_count=8, out_base=DIO, set_count=3, set_base=DIO + 5, sideset_base=ATN))
    await h.load(HANDSHAKE, lane=1, clkdiv=CLKDIV, offset=len(TALK.words),
                 pinctrl=isa.pinctrl(set_count=2, set_base=IFC, sideset_base=DAV))
    # Lane outputs are 0 after a reset, and a low line is true here: all five high before anybody looks at the bus
    await h.force(idle(2, "mov y, y side 0b11"), lane=0)
    await h.force(idle(1, "set pins, 0b11 side 1"), lane=1)
    h.set_ui(SRQ - 16, 1)                                       # nobody asks for service
    listener = Listener(dut, h)
    cocotb.start_soon(listener.run())
    await h.record()
    await h.start(0b11)                                         # both lanes on one edge: lane 1 begins with IFC
    await feed(h, b"".join(bytes(addresses) + data for addresses, data in sent))
    for _ in range(100):
        if len(listener.heard) == len(sent):
            break
        await ClockCycles(dut.clk, 1000)
    await h.stop_recording(400)
    assert listener.heard == sent, listener.heard

    t1, t79, ifc, ren = times(listener.seen)
    us = 1e6 / CLK_HZ
    dut._log.info(f"T1 {t1 * us:.2f} us, T7 + T9 {t79 * us:.2f} us, IFC {ifc * us:.1f} us, REN false {ren * us:.1f} us")
    assert t1 * us >= 2 and t79 * us >= 2 and ifc * us > 100 and ren * us > 100

    wires = {f"dio{k + 1}": DIO + k for k in range(8)}
    wires.update(dav=DAV, atn=ATN, eoi=EOI, ifc=IFC, ren=REN, nrfd=NRFD, ndac=NDAC, srq=SRQ)
    (OUT / "plan.json").write_text(json.dumps(
        {"decoder": "ieee488", "wires": wires, "options": {"delim": "none"}, "clock_hz": CLK_HZ}) + "\n")
    (OUT / "expected.txt").write_text("".join(f"{kind}\t{text}\n" for kind, text in expected(sent)))
