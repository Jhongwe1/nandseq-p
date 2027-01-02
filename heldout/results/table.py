#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The tables of README.md, from the published files: the eight that were drawn, the other 36, how many are left if one
counts more strictly, and why attempts failed. Python 3.9 or newer, standard library only.

  python3 heldout/results/table.py              print the tables
  python3 heldout/results/table.py --check      does README.md have exactly these tables?
  python3 heldout/results/table.py --groups 10  the protocols in 10 groups that take about the same time to judge, as a
                                                JSON list, for the CI

Verdict and attempt come from the last line of attempts.jsonl, the clock from plan.json, the number of instructions
from the .pio file, assembled, and the minutes from sessions.csv: when session.sh began and ended each session. Where
that file has more than one session for a protocol, all but the last broke off before the first attempt. Each program of
a .pio file runs on a lane of its own, but for those in ONCE and FIRST.

What the host sends for a message is counted, not copied: `sizes` below reads the messages from expected.txt, which is
what sigrok read from the pins, and says how many bits the host has to send for each. Together that must be the number
of bits that the host did send, as harness.py has logged it. The speed on the wires is measured in samples.sr. By hand
are only the words in WHAT and REST, the highest speed that the standard or the data sheet allows, the pause in PAUSED,
and the names in STRICT, LEFT_OUT, CORRECTED and FAILED. FAILED must have as many attempts for each protocol as
attempts.jsonl.
"""
import csv
import datetime
import hashlib
import json
import re
import sys
import textwrap
import zipfile
from array import array
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "sw"), str(HERE.parent)]
from draw import DRAWN, payload, ticket  # noqa: E402
from nandseq import asm  # noqa: E402

# what it is; what one message is; how the listener heard the recording
WHAT = {
    "stepper_motor": ("stepper motor drivers", "steps", "yes"),
    "wiegand": ("card readers at doors", "cards", "yes"),
    "aud": ("the trace port of SuperH chips", "jumps", "at 1/3 speed"),
    "dali": ("lamps in buildings", "commands", "yes"),
    "em4305": ("RFID tags in pets: the reader", "commands", "yes"),
    "jtag": ("the debug port of most chips", "scans", "at 1/8 speed"),
    "usb_signalling": ("USB at low speed: keyboards, mice", "packets", "at 1/4 speed"),
    "ieee488": ("GPIB: laboratory instruments", "transfers", "yes"),
}
# the same for the other 36, and how fast the wires are: the wire, what is measured on it ("pulse": the shortest one,
# "rise": the commonest time from one rise to the next), how many bits or clocks that is, their unit, and the highest
# speed that the standard or the data sheet allows, if that is more. "not": the real thing always has that speed
REST = {
    "ir_rc6": ("infrared remote controls", "frames", "yes", "ir pulse 0.5 bit/s", ""),
    "ir_rc5": ("infrared remote controls, the older code", "commands", "yes", "ir pulse 0.5 bit/s", ""),
    "microwire": ("small EEPROMs", "instructions", "yes", "sk rise 1 Hz", "1 MHz"),
    "swim": ("the debug port of STM8 chips", "commands", "yes", "swim rise 1 bit/s", "800 kbit/s"),
    "qi": ("wireless charging: the phone", "packets", "yes", "qi pulse 0.5 bit/s", ""),
    "lpc": ("the slow bus of a PC's mainboard", "reads", "at 1/2 speed", "lclk rise 1 Hz", "not 33 MHz"),
    "flexray": ("control units in cars", "frames", "at 1/4 speed", "channel pulse 1 bit/s", ""),
    "dmx512": ("stage lighting", "packets", "yes", "dmx pulse 1 bit/s", ""),
    "sda2506": ("an EEPROM by Siemens", "operations", "yes", "clk rise 1 Hz", "133 kHz"),
    "z80": ("the Z80's bus: the processor", "instructions", "at 1/4 speed", "m1 rise 4 Hz", "with pauses"),
    "mdio": ("registers of Ethernet chips", "frames", "yes", "mdc rise 1 Hz", ""),
    "dcf77": ("the time signal for radio clocks", "minutes", "yes", "data rise 1 bit/s", ""),
    "avr_pdi": ("programming an XMEGA chip", "instructions", "at 1/4 speed", "reset rise 1 Hz", "10 MHz"),
    "maple_bus": ("SEGA's Dreamcast: the console", "frames", "yes", "sdcka rise 2 bit/s", ""),
    "can": ("control units in cars", "data frames", "yes", "can_rx pulse 1 bit/s", "1 Mbit/s"),
    "dsi": ("lamps in buildings, older than DALI", "frames", "yes", "dsi pulse 1 baud", ""),
    "t55xx": ("RFID cards: the reader", "commands", "yes", "data rise 1 Hz", ""),
    "em4100": ("RFID cards: the card", "frames", "yes", "data pulse 0.5 bit/s", ""),
    "swd": ("the debug port of ARM chips", "transfers", "yes", "swclk rise 1 Hz", ""),
    "tdm_audio": ("eight channels of sound on one wire", "frames", "at 1/2 speed", "clock rise 1 Hz", ""),
    "mcs48": ("the 8048 reads its program: the processor", "fetches", "at 1/4 speed", "ale rise 15 Hz", "11 MHz"),
    "spdif": ("digital sound between hi-fi devices", "subframes", "yes", "data pulse 0.5 bit/s", ""),
    "seven_segment": ("displays with seven segments", "characters", "yes", "a rise 1 digits/s", ""),
    "usb_power_delivery": ("USB-C: how much voltage and current", "messages", "yes", "cc1 pulse 0.5 bit/s", ""),
    "ps2": ("keyboards: the keyboard", "bytes", "yes", "clk rise 1 Hz", "16.7 kHz"),
    "sdcard_sd": ("SD cards, the command wire only", "commands", "yes", "clk rise 1 Hz", "25 MHz"),
    "ook": ("a rain gauge's radio", "messages", "yes", "data rise 1 bit/s", ""),
    "am230x": ("a humidity sensor: the sensor", "readings", "yes", "sda rise 1 bit/s", ""),
    "tlc5620": ("a digital-to-analog converter", "words", "yes", "clk rise 1 Hz", "1 MHz"),
    "rc_encode": ("garage doors, radio sockets", "code frames", "yes", "data rise 0.5 bit/s", ""),
    "cec": ("remote control through an HDMI cable", "messages", "yes", "cec rise 1 bit/s", ""),
    "st7735": ("small colour displays", "bytes", "at 1/8 speed", "clk rise 1 Hz", "15 MHz"),
    "graycode": ("a rotary encoder: the encoder", "steps", "yes", "d0 pulse 1 steps/s", "4,267 steps/s"),
    "i2s": ("sound from chip to chip", "words", "at 1/2 speed", "sck rise 1 Hz", ""),
    "miller": ("NFC: the reader", "frames", "yes", "data rise 1 bit/s", ""),
    "ac97": ("sound in PCs: the controller", "frames", "at 1/2 speed", "clk rise 1 Hz", "not 12.3 MHz"),
}


def sizes(name, said):
    """How many bits the host sends for each message, from what sigrok said about it: [(class, text)]."""
    def count(cls, start=""):
        return sum(c == cls and t.startswith(start) for c, t in said)
    if name == "stepper_motor":                     # sigrok reports a step when the next one comes: all but the last
        return [1] * (count("position") + 1)
    if name == "wiegand":                           # 26 bits, in a FIFO word of 32
        return [32] * count("state", "26 bits ")
    if name == "aud":                               # the address; the chip finds out how many bits of it to send
        return [32] * count("dest")
    if name == "dali":                              # two bytes; the lamps' answers are "Reply: .."
        return [16] * (count("raw", "Raw data: ") // 2)
    if name == "em4305":                            # the bits after the first "0" name the command: Read Word, Write Word, others
        commands = "".join({"first_field_stop": "|", "bit_value": t}.get(c, "") for c, t in said).split("|")[1:]
        return [{"0100": 16, "0010": 56}.get(c[:4], 48) for c in commands]
    if name == "ieee488":                           # three addresses and four data bytes
        return [56] * count("eoi")
    if name == "usb_signalling":                    # all bits of the packet but the 8 of SYNC
        packets = "".join({"sop": "|", "bit": "."}.get(c, "") for c, _ in said).split("|")[1:]
        return [len(p) - 8 for p in packets]
    if name == "jtag":                              # a header, the bits in whole bytes, and a byte to end a scan that rests in Pause
        out = []
        for c, t in said:
            if c == "bitstring-tdi":
                out.append(8 + (int(re.search(r"(\d+) bits$", t)[1]) + 7) // 8 * 8)
            elif c.startswith("pause-"):
                out[-1] += 8
        return out
    return REST_SIZES[name](said)


def parts(said, cls):
    """The lines in groups: one begins at each line of this class."""
    out = []
    for c, t in said:
        if c == cls:
            out.append([])
        if out:
            out[-1].append((c, t))
    return out


def texts(said, cls):
    return [t for c, t in said if c == cls]


def whole(bits, unit):
    """What `bits` bits take in whole bytes or words."""
    return -(-bits // unit) * unit


def qi(said):                                       # header, message and checksum, a byte each; the mark comes in the last byte
    out, count = [], 0
    for c, _ in said:
        count += 8 * (c == "bytes-start")
        if c == "packets-checksum-ok":
            out, count = out + [count], 0
    return out


def z80(said):                                      # 8 bits for each cycle of the bus, and 8 more for a byte to write
    out = []
    for i, (c, _) in enumerate(said):
        if c != "instr":                            # the first fetch of an instruction stands just before its name
            out += [0] * (i + 1 < len(said) and said[i + 1][0] == "instr")
            out[-1] += {"memrd": 8, "iord": 8, "memwr": 16, "iowr": 16}[c]
    return out


def cec(said):                                      # 9 bits for each block, also for those that the chip drops after a refusal
    sys.path.insert(0, str(HERE / "cec"))
    from messages import Fields, message
    fields = Fields(payload((HERE.parent / "randomness.txt").read_text().strip(), "cec", 1 << 16))
    drawn = [message(fields) for _ in texts(said, "st")]
    assert texts(said, "frames") == [":".join(f"{b:02x}" for b in m.sent) for m in drawn], "cec: other blocks on the wire"
    return [whole(9 * len(m.blocks), 8) for m in drawn]


def ac97(said):                                     # the tag, and what the tag says: a command, and the samples in slots 3 to 12
    out, slots = [], [int(t, 16) for t in texts(said, "slot-out-raw")]
    for tag, command in zip(slots[::13], slots[1::13]):
        if tag >> 15:
            asks = tag >> 14 & 1 or tag & 3
            out.append(whole(15 + (8 + 16 * (not command >> 19)) * bool(asks) + 20 * f"{tag >> 3 & 0x3FF:b}".count("1"), 32))
    return out


def ir_rc6(said):                                   # mode 0 or mode 6; the decoder says the mode twice where its light changes oddly
    out = []
    for c, t in said:
        if c == "field":
            bits = {"Field: 0": 24, "Field: 6": 40}[t]
        if c == "address":
            out.append(bits)
    return out


def microwire(said):                                # opcode and address, and 16 bits of data to write one word or all
    first = ["".join(t[-1] for t in texts(p, "si-bit")) for p in parts(said, "start-bit")]
    return [24 if re.match("01|0001", bits) else 8 for bits in first]


def sda2506(said):                                  # a byte for the kind, the new byte if there is one, address and control bit
    writes = sum(t.startswith("data: ") for t in texts(said, "data"))
    return [24] * writes + [16] * (len(texts(said, "cmdbit")) // 8 - 2 * writes)


REST_SIZES = {
    "ir_rc6": ir_rc6, "microwire": microwire, "qi": qi, "sda2506": sda2506, "z80": z80, "cec": cec, "ac97": ac97,
    "ir_rc5": lambda said: [32] * len(texts(said, "startbit1")),                # 12 bits, in a FIFO word of 32
    "swim": lambda said: [8 if texts(p, "cmd") == ["system reset"] else 40 + 8 * len(texts(p, "data-write")) for p in parts(said, "cmd")],
    "lpc": lambda said: [64 if "Memory" in t else 32 for t in texts(said, "cycle-type")],
    "flexray": lambda said: [64 + whole(16 * int(texts(p, "length")[0].split()[-1]), 32) for p in parts(said, "tss")],
    "dmx512": lambda said: [8 * (1 + len(texts(p, "channel"))) for p in parts(said, "break")],
    "mdio": lambda said: [32] * sum(t.startswith("PRE") for t in texts(said, "frame")),
    "dcf77": lambda said: [57] * len(texts(said, "minute-parity")),
    "avr_pdi": lambda said: [8 + sum(4 * len(t.split("0x")[1]) for t in texts(p, "data-prog")) for p in parts(said, "opcode")],
    "maple_bus": lambda said: [40 + 32 * int(texts(p, "size")[0].split()[-1], 16) for p in parts(said, "start")[::2]],          # the others answer
    "can": lambda said: [(56 if texts(p, "ext-id") else 40) + 8 * len(texts(p, "data")) for p in parts(said, "sof")],
    "dsi": lambda said: [8] * (len(texts(said, "raw")) // 2),
    "t55xx": lambda said: [whole(len(texts(p, "bit_value")), 8) for p in parts(said, "start_gap")],
    "em4100": lambda said: [64] * len(texts(said, "header")),
    "swd": lambda said: [{"read": 8, "write": 40}[c] for c, _ in said if c in ("read", "write")],
    "tdm_audio": lambda said: [128] * len(texts(said, "ch0")),
    "mcs48": lambda said: [16] * len(texts(said, "romdata")),
    "spdif": lambda said: [32] * len(texts(said, "preamble")),
    "seven_segment": lambda said: [8] * sum(t != " " for t in texts(said, "decoded-digit")),
    "usb_power_delivery": lambda said: [48 + 32 * len(texts(p, "data")) for p in parts(said, "preamble")[::2]],  # the others answer
    "ps2": lambda said: [8] * len(texts(said, "word")),
    "sdcard_sd": lambda said: [48] * texts(said, "field-transmission").count("Transmission: host"),
    "ook": lambda said: [88] * len(texts(said, "frame")),
    "am230x": lambda said: [40] * len(texts(said, "start")),
    "tlc5620": lambda said: [32] * len(texts(said, "value")),
    "rc_encode": lambda said: [32] * (len(texts(said, "bit-sync")) // 4),       # sent four times
    "st7735": lambda said: [16] * len(said),
    "graycode": lambda said: [1] * len(texts(said, "phase")),
    "i2s": lambda said: [32] * len(said),
    "miller": lambda said: [32] * len(texts(said, "bitstring")),
}
# programs that the host has a lane run once, before the start: they take no room in the memory
ONCE = {"lpc": ["lpc_reset"], "seven_segment": ["outputs"], "usb_power_delivery": ["pd_table", "pd_marks"]}
# programs that run first, until the host loads the next one over them: together they don't fit into the memory
FIRST = {"swd": ["swd_connect"]}
TWICE = {"swim": ["swim_send"]}                     # programs that two lanes run
# what the host sent besides the messages, in bits
BESIDES = {"z80": 48}                               # one more fetch, which sigrok does not report, and zeros that fill up the FIFO words
# what the host wrote to registers and to the program memory while the pins were recorded, in bits. ieee488: it starts the program. swd: it
# starts both lanes, stops one, loads 31 instructions over the 17 there, with four registers and a jump to the first, and starts both again
OTHER = {"ieee488": 32, "swd": 31 * 16 + 4 * 32 + 16 + 3 * 32}
# the computer had to be closed in the middle of the last session: from, to (UTC)
PAUSED = {"swd": ("2027-01-01 22:16:00", "2027-01-02 05:54:03")}


def minutes(name, attempts):
    """How long each session took, without a pause. Every attempt must lie in the last one."""
    with open(HERE / "sessions.csv", newline="") as f:
        times = [[*map(datetime.datetime.fromisoformat, r[1:])] for r in csv.reader(f) if r[0] == name]
    assert times and (name in REST or len(times) == 1), f"{name}: {len(times)} sessions"
    for a in attempts:
        assert times[-1][0] <= datetime.datetime.fromisoformat(a.get("ended") or a["started"]) <= times[-1][1], f"{name}: an attempt outside its session"
    took = [ends - begins for begins, ends in times]
    if name in PAUSED:
        start, end = map(datetime.datetime.fromisoformat, PAUSED[name])
        assert times[-1][0] < start < end < times[-1][1], f"{name}: a pause outside the last session"
        took[-1] -= end - start
    return " + ".join(str(round(t.total_seconds() / 60)) for t in took)


def recording(name, last):
    """The levels of all pins, one number for each clock cycle. It must be the recording that was judged."""
    with zipfile.ZipFile(HERE / name / "samples.sr") as z:
        blocks = sorted((n for n in z.namelist() if n.startswith("logic-")), key=lambda n: int(n.split("-")[-1]))
        levels = b"".join(map(z.read, blocks))
    assert hashlib.sha256(levels).hexdigest() == last["sha256"]["samples.bin"], f"{name}: samples.sr is not the recording of the last attempt"
    return array("I", levels)


def speed(name, plan, samples):
    """How fast the wires are, measured in the recording."""
    (wire, what, count, unit), most = REST[name][3].split(), REST[name][4]
    pin, edges = plan["wires"][wire], []
    level = samples[0] >> pin & 1
    for at, sample in enumerate(samples):
        if sample >> pin & 1 != level:
            level ^= 1
            edges.append((at, level))
    if what == "pulse":
        cycles = min(b - a for (a, _), (b, _) in zip(edges, edges[1:]))
    else:
        rises = [at for at, up in edges if up]
        cycles = Counter(b - a for a, b in zip(rises, rises[1:])).most_common(1)[0][0]
    rate = plan["clock_hz"] * float(count) / cycles
    if unit.endswith("s/s") or unit == "baud":
        text = f"{rate:,.0f} {unit}"
    else:
        size, letter = next((s, x) for s, x in ((1e6, "M"), (1e3, "k"), (1, "")) if rate >= s)
        text = f"{float(f'{rate / size:.3g}'):g} {letter}{unit}"
    text = f"**{text}, {most}**" if most.startswith(("not", "with")) else f"{text}, up to {most}" if most else text
    return re.sub(r"(\d) (?=[kM]?(Hz|bit|baud))", r"\1&nbsp;", text)       # a number and its unit stay on one line


def facts(name):
    """All that the tables say about a protocol."""
    folder = HERE / name
    what, unit, heard = (WHAT.get(name) or REST[name])[:3]
    log = [json.loads(line) for line in open(folder / "attempts.jsonl")]
    last = [o for o in log if "ended" in o][-1]
    host, plan = (json.loads((folder / f).read_text()) for f in ("host.json", "plan.json"))
    samples = recording(name, last)
    changed = [f for f, h in last["sha256"].items() if f != "samples.bin" and hashlib.sha256((folder / f).read_bytes()).hexdigest() != h]
    assert not changed, f"{name}: not the files of the last attempt: {changed}"
    bits = sizes(name, [tuple(line.split("\t", 1)) for line in (folder / "expected.txt").read_text().splitlines()])
    assert sum(bits) + BESIDES.get(name, 0) == host["tx_fifo_bits"] == last["host"]["tx_fifo_bits"], f"{name}: {sum(bits)} bits counted, {host} logged"
    assert OTHER.get(name, 0) == host["other_bits"] == last["host"]["other_bits"], f"{name}: {host['other_bits']} other bits while recording"
    each = f"{bits[0]:,} bit{'s' * (bits[0] > 1)}" if len(set(bits)) == 1 else f"{min(bits):,} to {max(bits):,} bits"
    programs = asm.assemble_file(folder / f"{name}.pio")
    once = [p for p in programs if p.name in ONCE.get(name, [])]
    lanes = len(programs) - len(once) - len(FIRST.get(name, [])) + len(TWICE.get(name, []))
    hz, (size, letter) = plan["clock_hz"], next((s, x) for s, x in ((10**6, "M"), (1000, "k"), (1, "")) if plan["clock_hz"] >= s)
    return {"name": f"[`{name}`]({name}/notes.md)", "what": what, "attempt": last["attempt"] if last["verdict"] == "PASS" else "**failed**",
            "minutes": minutes(name, log), "instructions": f"[{sum(len(p.words) for p in programs if p not in once)}]({name}/{name}.pio)"
            + (f" + {sum(len(p.words) for p in once)}" if once else "") + " in two loads" * (name in FIRST) + (f", {lanes} lanes" if lanes > 1 else ""),
            "clock": f"{hz / size:g} {letter}Hz", "host": f"{len(bits)} {unit} of {each}", "heard": heard,
            "speed": speed(name, plan, samples) if name in REST else ""}


def names():
    """The whole pool in the order of the draw. The first eight were drawn."""
    randomness = (HERE.parent / "randomness.txt").read_text().strip()
    return sorted((HERE.parent / "pool.txt").read_text().split(), key=lambda n: ticket(randomness, n))


def groups(count):
    """The protocols in groups of about the same work: a simulation takes as long as its recording is."""
    def work(name):
        with zipfile.ZipFile(HERE / name / "samples.sr") as z:
            return sum(i.file_size for i in z.infolist())
    out = [[0] for _ in range(count)]
    for name in sorted(names(), key=work, reverse=True):
        least = min(out, key=lambda g: g[0])
        least[0] += work(name)
        least.append(name)
    return [" ".join(g[1:]) for g in out if g[1:]]


# What falls out if one counts more strictly. README.md gives the reason for each one
STRICT = "em4305 stepper_motor z80 graycode"                        # sigrok can't report all that was sent
LEFT_OUT = "jtag qi lpc dmx512 can ps2 sdcard_sd ook st7735"        # something legal is missing, because sigrok can't read it
CORRECTED = "ir_rc6 ir_rc5 swim flexray sda2506 mdio avr_pdi t55xx spdif seven_segment"     # what the expected text says, not only its form


def counts(pool):
    """Three counts, and the names that fall out of them."""
    passed = [n for n in pool if json.loads((HERE / n / "attempts.jsonl").read_text().splitlines()[-1])["verdict"] == "PASS"]
    assert {*f"{STRICT} {LEFT_OUT} {CORRECTED}".split()} <= {*passed}

    def line(title, out):
        left = [n for n in passed if n not in out.split()]
        return f"| {title} | {sum(n in pool[:DRAWN] for n in left)} | **{sum(n in pool[DRAWN:] for n in left)}** |"

    def those(names):
        return "; ".join(", ".join(f"`{n}`" for n in names.split() if n in part) for part in (pool[:DRAWN], pool[DRAWN:]) if {*names.split()} & {*part})
    names = [f"Not in the strict count: {those(STRICT)}.", f"Not in the strictest either, because something legal is missing: {those(LEFT_OUT)}.",
             f"Nor these, because the expected text got another content: {those(CORRECTED)}."]
    return "\n".join(["| Count | The eight | The other 36 |", "|---|---|---|", line("The judge says PASS", ""),
                      line("Strict: sigrok can report all that was sent", STRICT),
                      line("Strictest: and nothing legal was left out because of sigrok, and the content of the expected text never had to be corrected",
                           f"{STRICT} {LEFT_OUT} {CORRECTED}"), "",
                      *(textwrap.fill(f"- {n}", 155, subsequent_indent="  ", break_on_hyphens=False) for n in names)])


# In these the last attempt that failed has the recording of the PASS: only the expected text was wrong
SAME = "ir_rc6 ir_rc5 swim mdio avr_pdi t55xx spdif seven_segment"
# Why the attempts of the other 36 failed: the protocol, and how many of its attempts
FAILED = [("The expected text was not what sigrok writes", "ir_rc5 2, avr_pdi, ac97, flexray, ir_rc6, mdio, sda2506, seven_segment, spdif, swim, t55xx, "
           "usb_power_delivery, z80"),
          ("sigrok misread a legal signal", "dmx512 2, can, lpc, ook, ps2, qi, sdcard_sd"),
          ("sigrok's decoder crashed", "st7735 4, lpc 2, qi, sdcard_sd"),
          ("sigrok got the wrong wire, the wrong polarity, or a recording that began at the wrong moment", "t55xx 3, spdif 2, em4100"),
          ("The program was wrong: it stopped the clock with the last bit, and a receiver needs one more", "i2s")]


def failed(rest):
    """The table of the attempts that failed. It must have as many for each protocol as attempts.jsonl has."""
    count, out = Counter(), ["| | Attempts | In |", "|---|---|---|"]
    for why, those in FAILED:
        each = {n: int(k or 1) for n, _, k in (x.partition(" ") for x in those.split(", "))}
        count.update(each)
        out.append(f"| {why} | {sum(each.values())} | {', '.join(f'`{n}`' + (f' ({k} times)' if k > 1 else '') for n, k in each.items())} |")
    for name in rest:
        ends = [x for x in map(json.loads, open(HERE / name / "attempts.jsonl")) if "ended" in x]
        assert count[name] == sum(x["verdict"] != "PASS" for x in ends), f"{name}: {count[name]} failed attempts in FAILED"
        same = len(ends) > 1 and ends[-2].get("sha256", {}).get("samples.bin") == ends[-1]["sha256"]["samples.bin"]
        assert same == (name in SAME.split()), f"{name}: the last two recordings"
    return "\n".join(out)


def table(head, line, names):
    return "\n".join([head, "|---" * (head.count("|") - 1) + "|", *(line.format(**facts(n)) for n in names)])


def tables():
    pool = names()
    eight, rest = pool[:DRAWN], pool[DRAWN:]
    assert {*eight} == {*WHAT} and {*rest} == {*REST} and {f.parent.name for f in HERE.glob("*/attempts.jsonl")} == {*pool}
    return [table("| Protocol | What it is | Passed at attempt | Minutes | Instructions | Clock | The host sends | Heard back |",
                  "| {name} | {what} | {attempt} | {minutes} | {instructions} | {clock} | {host} | {heard} |", eight),
            counts(pool),
            table("| Protocol | Try | Speed |", "| {name}<br>{what} | {attempt} | {speed} |", rest),
            table("| Protocol | Minutes | Instructions | Clock | The host sends | Heard back |",
                  "| {name} | {minutes} | {instructions} | {clock} | {host} | {heard} |", rest),
            failed(rest)]


def main():
    if "--groups" in sys.argv:
        return print(json.dumps(groups(int(sys.argv[sys.argv.index("--groups") + 1]))))
    all_of_them = tables()
    if "--check" not in sys.argv:
        return print("\n\n".join(all_of_them))
    page = (HERE / "README.md").read_text()
    if not all(table in page for table in all_of_them):
        sys.exit("README.md has other tables than the files give: python3 heldout/results/table.py")
    print(f"README.md has the tables that the files give, {len(names())} protocols")


if __name__ == "__main__":
    main()
