#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""The pool: every decoder of a pinned libsigrokdecode that takes logic signals, minus what the rules
below take out. The rules only use facts that anyone can look up; when a rule does not clearly apply,
the decoder stays in.

  python3 heldout/pool.py <libsigrokdecode-0.5.3.tar.gz | decoders folder>          check pool.csv and pool.txt
  python3 heldout/pool.py <libsigrokdecode-0.5.3.tar.gz | decoders folder> --write  make them

The release: https://sigrok.org/download/source/libsigrokdecode/libsigrokdecode-0.5.3.tar.gz
Ubuntu 26.04's package libsigrokdecode4 0.5.3-4build5 holds the same decoder files.
"""
import csv
import hashlib
import importlib
import io
import re
import sys
import tarfile
import tempfile
import types
import warnings
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TARBALL_SHA256 = "c50814aa6743cd8c4e88c84a0cdd8889d883c3be122289be90c63d7d67883fc0"
DECODERS_SHA256 = "4abec7e65a9399205384601191716e584ea7c52dea0a8facfec692e73eca9173"      # decoders_hash()
LANE_OUTPUTS = 15                      # pins 0-14, docs/isa.md section 4

CONTROLS = {"uart": "programs/uart_tx.pio", "spi": "programs/spi.pio", "i2c": "programs/i2c.pio"}
PICO = "test/corpus/pico-examples/pio/"
HAS_PROGRAM = {
    "ir_nec": PICO + "ir_nec/nec_transmit_library/nec_carrier_burst.pio",
    "onewire_link": PICO + "onewire/onewire_library/onewire_library.pio",
    "pwm": PICO + "pwm/pwm.pio",
    "rgb_led_ws281x": PICO + "ws2812/ws2812.pio",
}
# Two more have something close to them here, not clearly enough to be taken out: ook, because Manchester is one
# of the codings that it reads (manchester_encoding.pio, differential_manchester.pio), and st7735, because
# st7789_lcd.pio shifts out bytes for a sister chip.

# The annotation classes the judge compares: together they show every field of a message, and the marks
# that frame it, once. Left out: classes that repeat these bit by bit, or only explain them. Chosen for
# the whole pool before the draw, from the class lists, the decoders' source, and what sigrok's own tests
# expect. (In this release uart reports a stop bit as rx-parity-ok, and never uses rx-stop.)
COMPARE = {
    "uart": "rx-start rx-data rx-parity-ok", "spi": "miso-data mosi-data",
    "i2c": "start repeat-start stop ack nack address-read address-write data-read data-write",
    "ac97": "slot-out-raw slot-in-raw", "am230x": "start response byte checksum end", "aud": "dest",
    "avr_pdi": "opcode data-prog data-dev break",
    "can": "sof id ext-id ide reserved-bit rtr srr dlc data crc-sequence crc-delimiter ack-slot ack-delimiter eof",
    "cec": "st eom-0 eom-1 nack ack frames", "dali": "raw", "dcf77": "raw-bits minute-parity hour-parity date-parity",
    "dmx512": "break startcode channel data", "dsi": "raw", "em4100": "bit header version-customer data stopbit",
    "em4305": "bit_value first_field_stop write_mode_exit opcode lock data password address bitrate",
    "flexray": "tss fss reserved-bit ppi null-frame sync-frame startup-frame id length header-crc cycle "
               "data-byte frame-crc cid-delimiter bss bit cid dts cas",
    "graycode": "phase count", "i2s": "left right", "ieee488": "raw cmd laddr taddr saddr data eoi text",
    "ir_rc5": "startbit1 startbit2 togglebit-0 togglebit-1 address command",
    "ir_rc6": "bit sync startbit field togglebit address command",
    "jtag": "test-logic-reset run-test/idle select-dr-scan capture-dr shift-dr exit1-dr pause-dr exit2-dr update-dr "
            "select-ir-scan capture-ir shift-ir exit1-ir pause-ir exit2-ir update-ir bitstring-tdi bitstring-tdo",
    "lpc": "start cycle-type addr tar1 sync data tar2",
    "maple_bus": "start end start-with-crc occupancy reset size source dest command data checksum",
    "mcs48": "romdata", "mdio": "bit-val frame decode",
    "microwire": "start-bit si-bit so-bit status-check-ready status-check-busy", "miller": "bit bitstring",
    "ook": "frame 1111 1010 diffman nrz", "ps2": "bit word", "qi": "bytes-start bytes-info bytes-data packets-checksum-ok",
    "rc_encode": "bit-0 bit-1 bit-f bit-sync", "sda2506": "cmdbit databit cmd data",
    "sdcard_sd": "bits field-start field-transmission field-cmd field-arg field-crc field-end",
    "seven_segment": "decoded-digit", "spdif": "preamble aux samples validity subcode chan_stat parity",
    "st7735": "command data", "stepper_motor": "position", "swd": "reset enable read write ack data",
    "swim": "bit enterseq ack nack cmd bytes address data-write data-read",
    "t55xx": "bit_value start_gap write_mode_exit opcode lock data password address bitrate",
    "tdm_audio": "ch0 ch1 ch2 ch3 ch4 ch5 ch6 ch7", "tlc5620": "dac-select gain value data-latch ldac-fall",
    "usb_power_delivery": "preamble sop header data crc eop sym",
    "usb_signalling": "sym-se0 sop eop bit stuffbit keep-alive reset", "wiegand": "state",
    "z80": "addr memrd memwr iord iowr instr",
}
# An annotation in one of these classes fails the protocol: every class whose id contains warn, err or
# inval, and five that only ever carry an error.
ERROR_ID = re.compile("warn|err|inval")
ERROR_EXTRA = {"swd": ["parity"], "ook": ["info"], "rc_encode": ["bit-U"], "swim": ["cmd-unknown"], "usb_signalling": ["sym-se1"]}
# Some decoders report an error in a class that also carries good news. These texts in a compared class
# fail the protocol, whatever expected.txt says.
ERROR_TEXT = {
    "am230x": ["not OK"], "dcf77": ["INVALID!"], "em4305": ["failed", "error", "Invalid"], "flexray": ["(bad)"],
    "miller": ["ERROR"], "qi": ["error"], "spdif": ["Unknown"], "usb_power_delivery": ["Junk", "ERROR"],
}


def decoders_hash(folder):
    """SHA-256 over the name and content of every .py file of the decoders folder."""
    h = hashlib.sha256()
    for f in sorted(folder.rglob("*.py")):
        h.update(f.relative_to(folder).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def load(folder):
    """Each decoder's class, read without sigrok: a stub stands in for its `sigrokdecode` module."""
    class Stub(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return name
    stub = Stub("sigrokdecode")
    stub.Decoder = type("Decoder", (), {})
    sys.modules["sigrokdecode"] = stub
    sys.path.insert(0, str(folder))
    sys.dont_write_bytecode = True
    warnings.simplefilter("ignore")
    names = sorted(p.parent.name for p in folder.glob("*/pd.py"))
    return [importlib.import_module(n + ".pd").Decoder for n in names]


def rule(d, tests):
    """Why a decoder is not in the pool, or None."""
    if d.id in CONTROLS:
        return f"control: this chip already speaks it ({CONTROLS[d.id]})"
    if d.id in HAS_PROGRAM:
        return f"not held out: this repository already has a program that sends it ({HAS_PROGRAM[d.id]})"
    if "Util" in getattr(d, "tags", ()):
        return "a measuring tool, not a protocol: sigrok tags it Util"
    wires = len(getattr(d, "channels", ()))
    if wires > LANE_OUTPUTS:
        return f"needs {wires} wires, and the lanes drive {LANE_OUTPUTS}"
    if d.id not in tests:
        return "sigrok has no test for it, so nothing shows that the decoder works"
    return None


def main():
    source = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as tmp:
        if source.is_file():
            data = source.read_bytes()
            assert hashlib.sha256(data).hexdigest() == TARBALL_SHA256, "not the pinned release"
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                tar.extractall(tmp, filter="data")
            folder = next(Path(tmp).glob("*/decoders"))
        else:
            folder = source
        assert decoders_hash(folder) == DECODERS_SHA256, f"other decoder files: {decoders_hash(folder)}"
        every = load(folder.resolve())
    with open(HERE / "sigrok-tests.csv", newline="") as f:
        tests = {r["decoder"]: r for r in csv.DictReader(f)}
    for path in (*CONTROLS.values(), *HAS_PROGRAM.values()):
        assert ".program" in (ROOT / path).read_text(), path

    logic = [d for d in every if "logic" in d.inputs]
    rows, pool = [], []
    for d in logic:
        why = rule(d, tests)
        ids = [a[0] for a in d.annotations]
        compare = sorted(COMPARE.get(d.id, "").split(), key=ids.index)      # in the decoder's own order
        errors = [i for i in ids if ERROR_ID.search(i)] + ERROR_EXTRA.get(d.id, [])
        if why is None:
            pool.append(d.id)
        if why is None or d.id in CONTROLS:
            assert compare and set(compare) <= set(ids) and not set(compare) & set(errors), d.id
        t = tests.get(d.id)
        rows.append({"decoder": d.id, "name": d.longname, "in the pool": "yes" if why is None else "no",
                     "why not": why or "", "wires it needs": " ".join(c["id"] for c in getattr(d, "channels", ())),
                     "optional wires": " ".join(c["id"] for c in getattr(d, "optional_channels", ())),
                     "compared classes": " ".join(compare), "error classes": " ".join(errors) if compare else "",
                     "error texts": "|".join(ERROR_TEXT.get(d.id, [])),
                     "sigrok's tests": f"{t['passed']} of {t['run']} pass" if t else "none"})
    text = io.StringIO()
    out = csv.DictWriter(text, rows[0].keys(), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    files = {HERE / "pool.csv": text.getvalue(), HERE / "pool.txt": "\n".join(sorted(pool)) + "\n"}
    print(f"{len(every)} decoders; {len(logic)} take logic signals; {len(pool)} in the pool")
    for why, n in Counter(re.sub(r" \(.*|needs \d+ wires", lambda m: "" if m[0][0] == " " else "needs more wires", r["why not"])
                          for r in rows if r["why not"]).most_common():
        print(f"  {n} out: {why}")
    for path, content in files.items():
        if "--write" in sys.argv:
            path.write_text(content)
        elif path.read_text() != content:
            sys.exit(f"{path.name} is not what the rules give")
    print("written" if "--write" in sys.argv else "pool.csv and pool.txt are what the rules give")


if __name__ == "__main__":
    main()
